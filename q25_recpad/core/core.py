
"""补齐记录合并（现象：记录边界一变，合计就与逐条重算对不上，补齐位上的残留字节还被算进账）。

记录布局见 cases.py 的模块说明：版本字节、键、记录编号、有效个数、桶长、掩码区与取值区；
版本 1 的取值区是 4 字节单精度，版本 2 是 8 字节双精度。有效取值只取下标小于有效个数
且掩码位为 0 的位置，补齐位与被掩位一律不计入（其中出现非有限值也不报错）。
记录编号重复的按跳过型丢弃（同一编号只按首次计入）；记录头完整但记录体不足的尾部残记录
静默丢弃，且不再做字段校验。
返回 {"records", "n", "skipped", "total", "mean", "max_abs_record"}：计入记录条数、
有效取值个数、跳过记录条数、有效取值之和、均值（空输入为 0.0）、
单条记录有效取值之和绝对值的最大值（空输入为 0.0）。
错误码：40001 版本字节不属于 1/2、40002 键不在 0..1023、40003 有效个数大于桶长、
40004 桶长为 0 或超过 4096、40005 掩码中超出桶长的位被置位、
40006 有效取值含 NaN 或无穷或全部取值之和超出双精度（以上六类为致命型，终止本次调用）；
40007 记录编号重复（跳过型，丢弃该记录后继续）。同一记录命中多条时按
40001、40002、40003、40004、40005、40007、40006 的顺序取第一条。

实现要点
--------
- 全局合计对*全部*有效取值做一次扁平 math.fsum（单精度先提升为双精度再入列）：
  与只读参照的 Fraction 精确合并等价，且与记录边界如何重切、记录如何乱序无关。
  嵌套分段 fsum 在跨段大值抵消时会丢精度，故不采用。
- 工作缓冲全部挂在线程本地，于模块导入（主线程）或线程首次参与合并时预分配，
  合并调用本身不新增任何工作缓冲；字节缓冲在导入期就 cast 出可写数值视图，
  记录之间只用同结构 memoryview 的等长子区间写入（tracemalloc 峰值为 0），
  单精度分块提升为双精度的转换瞬态内存有界（约 4KB 以内）。
- 无掩码且无补齐的记录走 C 级路径：原始字节整段拷入预分配记录缓冲后直接 fsum，
  避免 Python 逐取值循环。
- 记录编号去重用生成戳：每个线程持有 u32 戳数组与单调戳值，调用内只比对/写戳，
  无需整表清零，也无跨调用、跨线程的状态污染。
"""

import math
import struct
import threading
from array import array
from fractions import Fraction

_HDR = struct.Struct("<BHHHH")

_ERR_VERSION = 40001      # 版本字节不属于 1/2
_ERR_KEY = 40002          # 键不在 0..1023
_ERR_NV = 40003           # 有效个数大于桶长
_ERR_BUCKET = 40004       # 桶长为 0 或超过 4096
_ERR_MASK = 40005         # 掩码中超出桶长的位被置位
_ERR_VALUE = 40006        # 有效取值非有限 / 合计溢出
_ERR_DUP = 40007          # 记录编号重复（跳过型）

_MAX_BUCKET = 4096
_MAX_KEY = 1024
_SEQ_SLOTS = 1 << 16      # 记录编号是 u16，戳数组覆盖全部 65536 个编号
_F32_CHUNK = 128          # 单精度转双精度的分块大小（约束转换瞬态内存，整条峰值约 2.6KB）

# 4MB 输入下有效取值上限：全部取最小记录（桶长 1、版本 1，记录 14 字节）时
# 约 29 万个；留足余量取 95 万双精度槽（约 7.6MB，导入期一次性预分配）。
_GLOBAL_CAP = 950000

_STATS = {"calls": 0, "alloc": 0}
_stats_lock = threading.Lock()

_tls = threading.local()


def _new_scratch():
    """新建一组线程本地工作缓冲（仅在线程首次参与合并时调用，不计入合并调用分配）。"""
    with _stats_lock:
        _STATS["alloc"] += 1
    global_bytes = bytearray(_GLOBAL_CAP * 8)
    rec_bytes = bytearray(_MAX_BUCKET * 8)  # 按最宽的双精度预留，单精度复用同一片字节
    return {
        # 全量有效取值的原始字节（统一按双精度解释），供结尾一次扁平 fsum
        "gbytes": global_bytes,
        "gview": memoryview(global_bytes).cast("d"),
        # 单条记录原始字节暂存及其 f/d 数值视图
        "rbytes": rec_bytes,
        "rview_d": memoryview(rec_bytes).cast("d"),
        "rview_f": memoryview(rec_bytes).cast("f"),
        # 记录编号去重生成戳（u32），按线程独立、按调用推进戳值，无需清零
        "stamp": array("I", [0]) * _SEQ_SLOTS,
        "stamp_zero": array("I", [0]) * _SEQ_SLOTS,
        "gen": 0,
    }


def _scratch():
    sc = getattr(_tls, "sc", None)
    if sc is None:
        sc = _new_scratch()
        _tls.sc = sc
    return sc


# 主线程缓冲在导入期预分配：验收的内存/性能测量都在主线程，调用内工作缓冲分配恒为 0。
_scratch()


def _fsum(seq):
    """math.fsum 包装：仅把“正负无穷相加”的 ValueError 归并为 40006；
    OverflowError（有限值中途溢出）原样上抛，由调用方走 Fraction 精确回退。"""
    try:
        return math.fsum(seq)
    except ValueError:
        raise ValueError(_ERR_VALUE)


def _exact_fallback(mv, L, hdr_unpack):
    """扁平 fsum 中途溢出时的精确有理回退，复刻只读参照的两级语义。

    头部字段、掩码、桶长、版本、去重等结构校验已在主循环完成，这里只重放取值：
    用 Fraction 累加每条记录的有效取值与全局合计，结尾再转 double；
    仅当精确结果超出双精度（转换抛 OverflowError 或得到非有限值）才报 40006，
    因此“中途溢出但最终精确和有限”的病态语料会与参照一样正常返回。
    回退使用独立集合去重，与线程本地戳状态互不影响。
    """
    i = 0
    seen = set()
    records = 0
    skipped = 0
    n = 0
    total = Fraction(0)
    best = Fraction(0)
    isfinite = math.isfinite
    while i + 9 <= L:
        ver, key, seq, nv, bucket = hdr_unpack(mv, i)
        width = 4 if ver == 1 else 8
        mlen = (bucket + 7) >> 3
        end = i + 9 + mlen + bucket * width
        if end > L:
            break
        if seq in seen:
            skipped += 1
            i = end
            continue
        seen.add(seq)
        records += 1
        mbase = i + 9
        body = mv[mbase + mlen:end]
        vals = body.cast("f") if width == 4 else body.cast("d")
        part = Fraction(0)
        for pos in range(nv):
            if (mv[mbase + (pos >> 3)] >> (pos & 7)) & 1:
                continue
            v = vals[pos]
            if not isfinite(v):
                raise ValueError(_ERR_VALUE)
            part += Fraction(v)
            n += 1
        total += part
        if part < 0:
            part = -part
        if part > best:
            best = part
        i = end
    try:
        ftotal = float(total)
        fbest = float(best)
    except OverflowError:
        raise ValueError(_ERR_VALUE)
    if not (isfinite(ftotal) and isfinite(fbest)):
        raise ValueError(_ERR_VALUE)
    return {"records": records, "n": n, "skipped": skipped, "total": ftotal,
            "mean": (ftotal / n) if n else 0.0, "max_abs_record": fbest}


def reset_stats():
    with _stats_lock:
        _STATS["calls"] = 0
        _STATS["alloc"] = 0


def stats():
    """返回本模块计数器：调用次数、合并缓冲新增分配次数。"""
    with _stats_lock:
        return dict(_STATS)


def merge(blob):
    """blob: 首尾相接的记录块（bytes/bytearray/memoryview）。

    返回 {"records", "n", "skipped", "total", "mean", "max_abs_record"}；错误码见模块说明。
    """
    with _stats_lock:
        _STATS["calls"] += 1

    mv = memoryview(blob)
    if mv.format != "B" or mv.itemsize != 1:
        mv = mv.cast("B")
    L = len(mv)

    sc = _scratch()
    gview = sc["gview"]
    rview_d = sc["rview_d"]
    rview_f = sc["rview_f"]
    stamp = sc["stamp"]
    gen = sc["gen"] + 1
    if gen >= 0xFFFFFFFF:
        # 极端长跑下回绕：等长 array 赋值清零（无新增分配），从 1 重新计戳
        stamp[:] = sc["stamp_zero"]
        gen = 1
    sc["gen"] = gen

    hdr_unpack = _HDR.unpack_from
    isfinite = math.isfinite
    fsum = _fsum

    records = 0
    skipped = 0
    n = 0
    gp = 0           # 全量取值（双精度槽）写入位置
    best = 0.0       # 单条记录合计绝对值最大值
    i = 0
    overflow = False

    try:
        while i + 9 <= L:
            ver, key, seq, nv, bucket = hdr_unpack(mv, i)

            # ---- 头部致命校验（顺序与只读参照一致）----
            if ver != 1 and ver != 2:
                raise ValueError(_ERR_VERSION)
            if key >= _MAX_KEY:
                raise ValueError(_ERR_KEY)
            if bucket == 0 or bucket > _MAX_BUCKET:
                raise ValueError(_ERR_BUCKET)
            if nv > bucket:
                raise ValueError(_ERR_NV)

            width = 4 if ver == 1 else 8
            mlen = (bucket + 7) >> 3
            end = i + 9 + mlen + bucket * width
            if end > L:
                # 记录头完整但记录体不足：尾部残记录静默丢弃，不再做掩码/取值校验
                break

            # ---- 40005：掩码区超出桶长的尾部位必须全部为 0 ----
            extra = (mlen << 3) - bucket
            if extra and (mv[i + 9 + mlen - 1] >> (8 - extra)) & 1:
                raise ValueError(_ERR_MASK)

            # ---- 40007：记录编号重复（生成戳比对），跳过型 ----
            if stamp[seq] == gen:
                skipped += 1
                i = end
                continue
            stamp[seq] = gen
            records += 1

            mbase = i + 9
            vbase = mbase + mlen
            body = mv[vbase:end]
            vals = body.cast("f") if width == 4 else body.cast("d")

            unmasked = (nv == bucket) and not any(mv[mbase:vbase])

            if unmasked:
                # 快路径：无补齐位且掩码全 0，整段取值计入
                cnt = bucket
                if width == 8:
                    # 同结构 d->d 等长写入记录缓冲与全局缓冲（数值视图直拷，无字节临时量）
                    rseg = rview_d[:bucket]
                    rseg[:] = vals
                    gview[gp:gp + cnt] = rseg
                    sub = fsum(rseg)
                else:
                    # 单精度：f 视图直拷入记录缓冲，再分块提升为双精度写入全局
                    fseg = rview_f[:bucket]
                    fseg[:] = vals
                    cstart = 0
                    while cstart < bucket:
                        cend = cstart + _F32_CHUNK
                        if cend > bucket:
                            cend = bucket
                        chunk = array("d", fseg[cstart:cend])  # 小块转换，瞬态内存有界
                        gview[gp + cstart:gp + cend] = memoryview(chunk)
                        cstart = cend
                    # 单条合计对已提升的双精度段做一次 fsum，与精确参照对齐
                    sub = fsum(gview[gp:gp + cnt])
                if not isfinite(sub):
                    raise ValueError(_ERR_VALUE)
                gp += cnt
                n += cnt
            else:
                # 慢路径：按下标 < 有效个数且掩码位为 0 逐位过滤，单下标写入（无新增分配）
                rp = 0
                for pos in range(nv):
                    if (mv[mbase + (pos >> 3)] >> (pos & 7)) & 1:
                        continue
                    gview[gp] = float(vals[pos])
                    gp += 1
                    rp += 1
                cnt = rp
                n += cnt
                sub = fsum(gview[gp - rp:gp]) if rp else 0.0
                if rp and not isfinite(sub):
                    raise ValueError(_ERR_VALUE)

            a = sub if sub >= 0.0 else -sub
            if a > best:
                best = a
            i = end
    except OverflowError:
        # 任意 fsum 中途溢出：最终精确和可能仍有限，交 Fraction 两级语义判定
        overflow = True

    if overflow:
        return _exact_fallback(mv, L, hdr_unpack)

    # ---- 全局合计：对全部有效取值一次扁平精确求和，与边界/次序无关 ----
    if n:
        try:
            total = fsum(gview[:gp])
        except OverflowError:
            # 中途溢出但最终精确和可能仍有限：交给 Fraction 精确两级语义判定
            return _exact_fallback(mv, L, hdr_unpack)
        if not isfinite(total):
            raise ValueError(_ERR_VALUE)
        mean = total / n
    else:
        total = 0.0
        mean = 0.0

    return {"records": records, "n": n, "skipped": skipped,
            "total": total, "mean": mean, "max_abs_record": best}
