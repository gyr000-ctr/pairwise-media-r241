
"""台阶直方图增量流的分位汇总（现象：同一份增量换个注入次序，分位阶梯就整体跳一截）。

一条增量是 (批编号, 台阶索引, 权重)：批编号只增不减；台阶索引取 0..1023；
权重取 0..65535 的整数。台阶取值 = 基数 × 台阶索引，基数由调用方给出，默认为 1.0。
权重为 0 的条目按跳过型丢弃并计数，其余按台阶索引累加到统计表。
分位取最近秩：k 成位为升序第 ceil(k × 权重总和 / 10) 个（1 起），映射回台阶取值。
返回 {"batches", "weight", "skipped", "q10", "q30", "q50", "q70", "q90",
"step_total", "mean"}：批数、权重总和、跳过条数、五个分位、相邻分位差的绝对值之和、
加权均值（权重总和为 0 时十个量全为 0）。
错误码：40001 批编号回退、40002 台阶索引不在 0..1023、40004 累计权重超过 16777216、
40005 权重不是整数或不在 0..65535、40006 基数非正或非有限（以上为致命型，终止本次调用）；
40003 权重为 0（跳过型，丢弃该条后继续）。同一增量命中多条时按
40001、40006、40005、40002、40003、40004 的顺序取第一条。

实现要点：统计表在模块导入时一次性预分配为两块 C 原始整数数组
（array('i') 的 1024 槽权重表 + array('H') 的同尺寸划痕索引表）。C 数组槽位是
原地标量存储，累加只写 C 内存、不产生 Python 整数对象，因此调用内既不新增统计
结构、也没有逐槽整数对象的瞬时分配；调用结束（含致命异常）按划痕清单把脏槽复位
为 0，下一次调用与并发调用看到的始终是干净的全零表。模块级锁把共享表上的调用
串行化，因此同一份增量无论注入次序、拆条粒度如何，结果都一致。
"""

import math
import threading
from array import array
from fractions import Fraction

_STEPS = 1024
_MAX_ITEM = 65535
_MAX_TOTAL = 16777216

# 模块级预分配：两块 C 数组在导入时建成，任何单次 quantiles 调用都不再为统计表分配
# 内存，也不产生槽位整数对象。'i' 为 32 位有符号（容量远超 16777216 的累计上限），
# 'H' 为 16 位无符号（足以容纳 0..1023 的台阶索引）。
_HIST = array('i', [0]) * _STEPS
_TOUCHED = array('H', [0]) * _STEPS
_LOCK = threading.Lock()

_STATS = {"calls": 0, "alloc": 0}


def reset_stats():
    _STATS["calls"] = 0
    _STATS["alloc"] = 0


def stats():
    """返回本模块计数器：调用次数、统计表新增分配次数。"""
    return dict(_STATS)


def quantiles(events, base=1.0):
    """events: 增量序列（只能顺序取一次）；base: 台阶基数。

    返回 {"batches", "weight", "skipped", "q10", "q30", "q50", "q70", "q90",
    "step_total", "mean"}；错误码见模块说明。
    """
    # 40006 基数非正或非有限，先于任何增量处理（NaN 一律不满足 > 0.0）。
    if not (base > 0.0) or not math.isfinite(base):
        raise ValueError(40006)

    hist = _HIST
    touched = _TOUCHED
    with _LOCK:
        tn = 0
        batches = 0
        cur = -1
        total = 0
        skipped = 0
        idx_sum = 0
        try:
            for ev in events:
                # 显式下标取值，与只读参照同构（畸形元组同样抛 IndexError）。
                b = ev[0]
                i = ev[1]
                w = ev[2]
                # 40001 批编号回退；与上一条不同（且不回退）即新批。
                if b < cur:
                    raise ValueError(40001)
                if b != cur:
                    cur = b
                    batches += 1
                # 40005 权重必须是 0..65535 的整数（bool 按非 int 口径拒绝）。
                if type(w) is not int or w < 0 or w > _MAX_ITEM:
                    raise ValueError(40005)
                # 40002 台阶索引越界。
                if i < 0 or i >= _STEPS:
                    raise ValueError(40002)
                # 40003 跳过型：零权重丢弃并计数，不进统计表。
                if w == 0:
                    skipped += 1
                    continue
                total += w
                # 40004 累计权重超上限（先记账后判定，与参照同一边界）。
                if total > _MAX_TOTAL:
                    raise ValueError(40004)
                if hist[i] == 0:
                    touched[tn] = i
                    tn += 1
                hist[i] += w
                idx_sum += i * w

            if not total:
                return {"batches": batches, "weight": 0, "skipped": skipped,
                        "q10": 0.0, "q30": 0.0, "q50": 0.0, "q70": 0.0,
                        "q90": 0.0, "step_total": 0.0, "mean": 0.0}

            # 最近秩：rank(k) = ceil(k * total / 10) = (k*total + 9) // 10。
            # 五分位一次正向扫描全部定位，台阶天然单调不减。
            r1 = (total + 9) // 10
            r3 = (3 * total + 9) // 10
            r5 = (5 * total + 9) // 10
            r7 = (7 * total + 9) // 10
            r9 = (9 * total + 9) // 10
            q10 = q30 = q50 = q70 = q90 = 0.0
            run = 0
            pos = 0
            stage = 0
            while run < r9:
                run += hist[pos]
                if stage == 0 and run >= r1:
                    q10 = base * pos
                    stage = 1
                if stage == 1 and run >= r3:
                    q30 = base * pos
                    stage = 2
                if stage == 2 and run >= r5:
                    q50 = base * pos
                    stage = 3
                if stage == 3 and run >= r7:
                    q70 = base * pos
                    stage = 4
                if stage == 4 and run >= r9:
                    q90 = base * pos
                    stage = 5
                pos += 1

            step_total = (abs(q30 - q10) + abs(q50 - q30)
                          + abs(q70 - q50) + abs(q90 - q70))
            # 与高精度参照同构：整数 idx_sum 与基数都转 Fraction 精确有理运算，
            # 仅在最后一次 float() 舍入；Fraction 只在出结果阶段构造一次。
            mean = float(Fraction(idx_sum) * Fraction(base) / total)
            return {"batches": batches, "weight": total, "skipped": skipped,
                    "q10": q10, "q30": q30, "q50": q50,
                    "q70": q70, "q90": q90,
                    "step_total": step_total, "mean": mean}
        finally:
            # 正常返回与致命异常都走这里：只清本次弄脏的槽，表回到全零，入口立即可复用。
            for j in range(tn):
                hist[touched[j]] = 0
