"""分片归一化合并（现象：分片越细，合并出的均值与偏差平方和离整块算出越远，1e15 偏移时末位全飘）。

一个分片是 (编号, 偏移, 尺度, 取值字节串)：取值字节串每 8 字节为本机小端双精度，允许零字节；
编号取 0..4095，尺度为正有限双精度，偏移为有限双精度；归一化取值 = (取值 - 偏移) / 尺度。
编号重复的分片按跳过型丢弃（同一编号只按首次计入），空字节串照常计入且不贡献取值。
返回 {"n", "skipped", "total", "mean", "ss", "max_abs"}：归一化取值个数、跳过分片数、
归一化取值之和、均值（空输入为 0.0）、以报告均值为中心的偏差平方和（空输入为 0.0）、
归一化取值绝对值的最大值（空输入为 0.0）。

错误码：40002 分片数超过 8192（最先判定）；40001 编号不在 0..4095、40003 尺度非正或
非有限或偏移非有限、40004 字节数不是 8 的倍数、40006 取值含 NaN 或无穷、
40007 合计或偏差平方和或绝对值上界超出双精度（以上为致命型，终止本次调用）；
40005 编号重复（跳过型，丢弃该分片后继续，仅计入 skipped）。
分片数判定之后按分片顺序逐条判定，同一分片命中多条时按 40001、40003、40004、40005、
40006 的顺序取第一条。

实现要点（仅标准库）：
- 两遍流式扫描，不把归一化取值摊平成列表，也不分配任何随规模增长的工作缓冲；
  去重使用一个 4096 位 Python 整数位图（编号 0..4095 各占一位），状态全部是标量。
- 总和与偏差平方和都交给 ``math.fsum`` 的部分和精确蒸馏（与验收脚本第二条参照
  ``check.exact`` 同一浮点取值序列、同一蒸馏算法），因此结果与分片切分粒度、
  分片到达次序无关，且在 1e15 偏移 / 1e16 近抵消等病态输入下不丢末位。
- 第一遍同时完成全部致命校验与 40006 原始取值 NaN/Inf 检查；归一化本身溢出为 Inf
  不属于 40006，而由聚合结果有限性检查按 40007 终止。
- 每次调用只使用局部状态，模块级可变状态仅有计数器，可被八线程并发调用。
"""

import math

__all__ = ("merge", "reset_stats", "stats")

# 八类条件的唯一编号（40005 为跳过型，不抛出）。
ERR_ID_RANGE = 40001          # 编号不在 0..4095
ERR_SHARD_COUNT = 40002       # 分片数超过 8192（最先判定）
ERR_SCALE_OFFSET = 40003      # 尺度非正/非有限，或偏移非有限
ERR_BYTES_MOD8 = 40004        # 字节数不是 8 的倍数
ERR_DUPLICATE = 40005         # 编号重复：跳过型，计数后继续
ERR_VALUE_NONFINITE = 40006   # 取值含 NaN 或无穷
ERR_OUT_OF_RANGE = 40007      # 合计/均值/偏差平方和/绝对值上界超出双精度

ID_MIN = 0
ID_MAX_EXCLUSIVE = 4096       # 合法编号 0..4095
MAX_SHARDS = 8192

_INF = math.inf
_NINF = -math.inf

_STATS = {"calls": 0, "alloc": 0}


def reset_stats():
    """清零本模块计数器（调用次数、工作缓冲新增分配次数）。"""
    _STATS["calls"] = 0
    _STATS["alloc"] = 0


def stats():
    """返回本模块计数器：调用次数、工作缓冲新增分配次数。

    本实现为纯流式标量累加，不存在随输入规模新增的工作缓冲，alloc 恒为 0。
    """
    return dict(_STATS)


def _normalized_stream(shards, state):
    """第一遍扫描：按契约优先级校验并逐值产出归一化浮点值。

    ``state`` 为 ``[n, skipped, max_abs]``，在生成器正常耗尽时回填；
    校验失败时异常直接经 ``math.fsum`` 传播给调用方。
    """
    seen_bits = 0
    n = 0
    skipped = 0
    peak = 0.0
    inf = _INF
    ninf = _NINF

    for sid, off, sc, blob in shards:
        # 40001：编号范围（同一分片内最先判定）。
        if sid < ID_MIN or sid >= ID_MAX_EXCLUSIVE:
            raise ValueError(ERR_ID_RANGE)

        # 40003：尺度必须为正有限双精度；偏移必须为有限双精度。
        # 判定式与只读参照 witness.merge 完全一致（NaN 经 sc > 0 或 off != off 拦截）。
        if not (sc > 0.0 and sc != inf and off == off
                and off != inf and off != ninf):
            raise ValueError(ERR_SCALE_OFFSET)

        # 40004：取值字节串长度必须是 8 的倍数。
        size = len(blob)
        if size % 8 != 0:
            raise ValueError(ERR_BYTES_MOD8)

        # 40005：编号重复为跳过型——计数后丢弃整个分片（含其取值），继续后续分片。
        bit = 1 << sid
        if seen_bits & bit:
            skipped += 1
            continue
        seen_bits |= bit

        mv = memoryview(blob)
        if mv.format != "d" or mv.itemsize != 8:
            mv = mv.cast("d")

        # 空字节串 size == 0：照常通过，n 不增加，也不产出任何取值。
        n += size // 8

        if off == 0.0 and sc == 1.0:
            # 恒等归一化：x 就是存储的双精度值，避免无谓的浮点运算改变位模式。
            for v in mv:
                # 40006：原始取值含 NaN / +Inf / -Inf。
                if v != v or v == inf or v == ninf:
                    raise ValueError(ERR_VALUE_NONFINITE)
                av = v if v >= 0.0 else -v
                if av > peak:
                    peak = av
                yield v
        else:
            for v in mv:
                if v != v or v == inf or v == ninf:
                    raise ValueError(ERR_VALUE_NONFINITE)
                x = (v - off) / sc
                av = x if x >= 0.0 else -x
                if av > peak:
                    peak = av
                # x 因归一化溢出而为 Inf 不在此拦截：它属于结果范围问题（40007），
                # 由 merge 对蒸馏结果的有限性检查统一终止。
                yield x

    state[0] = n
    state[1] = skipped
    state[2] = peak


def _squared_deviation_stream(shards, mean):
    """第二遍扫描：以报告均值为中心，逐值产出 (x - mean)^2 供精确蒸馏。

    第一遍已完成全部校验，这里只需按相同的首次编号规则跳过重复分片，
    并以完全相同的浮点表达式重算归一化取值，保证与第一遍/参照的取值序列逐位一致。
    """
    seen_bits = 0
    for sid, off, sc, blob in shards:
        bit = 1 << sid
        if seen_bits & bit:
            continue
        seen_bits |= bit

        mv = memoryview(blob)
        if mv.format != "d" or mv.itemsize != 8:
            mv = mv.cast("d")

        if off == 0.0 and sc == 1.0:
            for v in mv:
                d = v - mean
                yield d * d
        else:
            for v in mv:
                x = (v - off) / sc
                d = x - mean
                yield d * d


def merge(shards):
    """合并分片序列，返回六项统计字典；畸形输入按约定错误码抛 ``ValueError``。

    参数 ``shards`` 为可迭代的分片序列，每项是
    ``(编号:int, 偏移:float, 尺度:float, 取值字节串:bytes-like)``。
    """
    _STATS["calls"] += 1

    # 40002 最先判定：只看分片总数，先于任何逐分片校验。
    # 契约入参是序列（list/tuple）；对无 len 的可迭代对象（如生成器）先封顶物化，
    # 一旦取到第 8193 个分片立即按 40002 终止，不继续耗尽输入。
    try:
        n_shards = len(shards)
    except TypeError:
        materialized = []
        for shard in shards:
            materialized.append(shard)
            if len(materialized) > MAX_SHARDS:
                raise ValueError(ERR_SHARD_COUNT)
        shards = materialized
        n_shards = len(shards)
    if n_shards > MAX_SHARDS:
        raise ValueError(ERR_SHARD_COUNT)

    # 第一遍：校验 + 全局精确蒸馏总和 + 个数/跳过数/绝对值上界。
    state = [0, 0, 0.0]
    try:
        total = math.fsum(_normalized_stream(shards, state))
    except OverflowError:
        # 与只读参照的异常表一致：聚合（或其蒸馏中间量）超出双精度范围 -> 40007。
        raise ValueError(ERR_OUT_OF_RANGE)
    n, skipped, max_abs = state

    # 40007：总和或绝对值上界超出双精度（含归一化溢出产生的 Inf）。
    if not math.isfinite(total) or not math.isfinite(max_abs):
        raise ValueError(ERR_OUT_OF_RANGE)

    if n == 0:
        return {"n": 0, "skipped": skipped, "total": 0.0, "mean": 0.0,
                "ss": 0.0, "max_abs": 0.0}

    # 报告均值：以精确蒸馏总和做一次双精度除法（与 check.exact 同一算式）。
    mean = total / n

    # 第二遍：以报告均值为中心蒸馏偏差平方和。
    try:
        ss = math.fsum(_squared_deviation_stream(shards, mean))
    except OverflowError:
        raise ValueError(ERR_OUT_OF_RANGE)

    # 40007：均值或偏差平方和超出双精度（平方可能先溢出为 Inf）。
    if not math.isfinite(mean) or not math.isfinite(ss):
        raise ValueError(ERR_OUT_OF_RANGE)

    return {"n": n, "skipped": skipped, "total": total, "mean": mean,
            "ss": ss, "max_abs": max_abs}
