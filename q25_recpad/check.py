
"""公开检查：功能 / 精度 / 资源 / 边界 / 性能 / 稳定性，与两条只读参照同时比对。"""
import gc
import sys
import threading
import time
import tracemalloc

import cases
import core
import witness

REL = 1e-12
MEM_MAX = 4096
ACCEL = 20.0
DROP = 0.10


def fail(msg):
    print("FAIL %s" % msg)
    sys.exit(1)


def best_pair(a, b, reps=3):
    """参照实现与当前实现交错计时，各取最小值，抵消机器抖动。"""
    gc.disable()
    try:
        ta = float("inf")
        tb = float("inf")
        for _ in range(reps):
            t0 = time.perf_counter()
            a()
            dt = time.perf_counter() - t0
            if dt < ta:
                ta = dt
            t0 = time.perf_counter()
            b()
            dt = time.perf_counter() - t0
            if dt < tb:
                tb = dt
        return ta, tb
    finally:
        gc.enable()


def per_unit_pair(small, big, n_small, n_big, reps=15):
    """大小两档交错计时，返回每单位耗时比值的中位数与两档的每单位耗时（秒）。

    比值逐轮取，再取中位数，偶发抖动只影响个别轮次，不会把结论带偏。
    """
    gc.disable()
    try:
        ratios = []
        xs = []
        ys = []
        for _ in range(reps):
            t0 = time.perf_counter()
            small()
            a = time.perf_counter() - t0
            t0 = time.perf_counter()
            big()
            b = time.perf_counter() - t0
            xs.append(a / n_small)
            ys.append(b / n_big)
            ratios.append((b / n_big) / (a / n_small))
        ratios.sort()
        xs.sort()
        ys.sort()
        return ratios[len(ratios) // 2], xs[len(xs) // 2], ys[len(ys) // 2]
    finally:
        gc.enable()


def peak_of(fn):
    tracemalloc.start()
    tracemalloc.reset_peak()
    r = fn()
    _cur, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    return r, peak

import math
import random
import struct
from array import array

KEYS = 1024
MAXB = 4096
_HDR = struct.Struct("<BHHHH")


def exact(blob):
    """第二条参照：按记录逐条摊平有效取值，再一次精确蒸馏。"""
    mv = memoryview(blob)
    if mv.format != "B" or mv.itemsize != 1:
        mv = mv.cast("B")
    L = len(mv)
    i = 0
    seen = set()
    records = 0
    n = 0
    skipped = 0
    xs = []
    best = 0.0
    while i + 9 <= L:
        ver, key, seq, nv, bucket = _HDR.unpack_from(mv, i)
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
        body = mv[i + 9 + mlen:end]
        vals = body.cast("f") if width == 4 else body.cast("d")
        part = []
        for pos in range(nv):
            if (mv[i + 9 + (pos >> 3)] >> (pos & 7)) & 1:
                continue
            part.append(vals[pos])
        xs.extend(part)
        n += len(part)
        sub = math.fsum(part) if part else 0.0
        a = sub if sub >= 0.0 else -sub
        if a > best:
            best = a
        i = end
    total = math.fsum(xs) if xs else 0.0
    return {"records": records, "n": n, "skipped": skipped, "total": total,
            "mean": (total / n) if n else 0.0, "max_abs_record": best}


def verify(got, exp, tag):
    if not isinstance(got, dict):
        fail("%s 返回值不是字典" % tag)
    for k in ("records", "n", "skipped"):
        if got.get(k) != exp[k]:
            fail("%s %s=%r 期望 %r" % (tag, k, got.get(k), exp[k]))
    for k in ("total", "mean", "max_abs_record"):
        try:
            g = float(got.get(k))
        except (TypeError, ValueError):
            fail("%s %s 不是数值" % (tag, k))
        if abs(g - exp[k]) > REL * max(abs(exp[k]), 1e-300):
            fail("%s %s=%r 期望 %r" % (tag, k, g, exp[k]))


def both(blob, tag):
    verify(core.merge(blob), exact(blob), tag + "/摊平重算")
    verify(core.merge(blob), witness.merge(blob), tag + "/只读参照")


def rec(ver, key, seq, vals, valid=None, masked=(), bucket=None, tail=b""):
    n = len(vals)
    if bucket is None:
        bucket = n
    if valid is None:
        valid = bucket
    mlen = (bucket + 7) >> 3
    mask = bytearray(mlen)
    for pos in masked:
        mask[pos >> 3] |= 1 << (pos & 7)
    if ver == 1:
        body = struct.pack("<%df" % n, *[float(v) for v in vals])
    else:
        body = struct.pack("<%dd" % n, *[float(v) for v in vals])
    return _HDR.pack(ver, key, seq, valid, bucket) + bytes(mask) + body + bytes(tail)


def read_records(blob):
    """把记录块拆成逐条字节，供重切与重排使用。"""
    mv = memoryview(blob)
    L = len(mv)
    i = 0
    out = []
    while i + 9 <= L:
        ver, key, seq, nv, bucket = _HDR.unpack_from(mv, i)
        width = 4 if ver == 1 else 8
        mlen = (bucket + 7) >> 3
        end = i + 9 + mlen + bucket * width
        if end > L:
            break
        out.append(bytes(mv[i:end]))
        i = end
    return out


def read_values(blob):
    """按记录顺序摊平有效取值（供重切语料使用）。"""
    mv = memoryview(blob)
    L = len(mv)
    i = 0
    out = []
    while i + 9 <= L:
        ver, key, seq, nv, bucket = _HDR.unpack_from(mv, i)
        width = 4 if ver == 1 else 8
        mlen = (bucket + 7) >> 3
        end = i + 9 + mlen + bucket * width
        if end > L:
            break
        body = mv[i + 9 + mlen:end]
        vals = body.cast("f") if width == 4 else body.cast("d")
        for pos in range(nv):
            if (mv[i + 9 + (pos >> 3)] >> (pos & 7)) & 1:
                continue
            out.append(vals[pos])
        i = end
    return out


def reborder(vals, mode, seed=7):
    """把同一批有效取值按不同记录边界重切（桶长与补齐位随边界变化）。"""
    rnd = random.Random(seed)
    groups = []
    if mode == "one":
        groups = [list(vals)]
    elif mode == "small":
        groups = [vals[i:i + 3] for i in range(0, len(vals), 3)]
    elif mode == "pervalue":
        groups = [[v] for v in vals]
    elif mode == "random":
        prev = 0
        for c in sorted(rnd.sample(range(len(vals) + 1), min(7, len(vals)))):
            groups.append(vals[prev:c])
            prev = c
        groups.append(vals[prev:])
    elif mode == "wide":
        groups = [vals[i:i + 97] for i in range(0, len(vals), 97)]
    else:
        raise ValueError(mode)
    out = []
    for k, g in enumerate(groups):
        pad = [1e300] * (k % 4)
        out.append(rec(2, k % KEYS, k, list(g) + pad, valid=len(g),
                       masked=tuple(range(len(g), len(g) + len(pad)))))
    return b"".join(out)


def main():
    # 一、功能：单条、等长、变长含零、零取值、掩码、两版本混排与含重放
    for case in ("one", "fixed", "var", "zeroval", "masked", "mixed", "replay"):
        blob, _nrec, _nval = cases.stream(case, 7)
        both(blob, case)
    verify(core.merge(b""),
           {"records": 0, "n": 0, "skipped": 0, "total": 0.0, "mean": 0.0,
            "max_abs_record": 0.0}, "空输入")

    # 二、不变量：同一批有效取值按五种记录边界重切，取值个数与合计一致
    rnd = random.Random(13)
    vals = [rnd.gauss(0.0, 1.0) for _ in range(600)]
    one = rec(2, 0, 0, vals)
    exp = exact(one)
    for mode in ("one", "small", "pervalue", "random", "wide"):
        blob = reborder(vals, mode)
        got = core.merge(blob)
        if got["n"] != exp["n"]:
            fail("重切/%s 取值个数 %r 期望 %r" % (mode, got.get("n"), exp["n"]))
        if abs(got["total"] - exp["total"]) > REL * max(abs(exp["total"]), 1e-300):
            fail("重切/%s 合计 %r 期望 %r" % (mode, got.get("total"), exp["total"]))
        verify(core.merge(blob), witness.merge(blob), "重切/%s/只读参照" % mode)
    # 记录顺序任意打乱后五项逐项一致
    base = cases.stream("var", 13)[0]
    parts = read_records(base)
    shuffled = list(parts)
    random.Random(5).shuffle(shuffled)
    both(b"".join(shuffled), "打乱顺序")
    # 整段重放两轮：重复记录编号被跳过，其余五项不变
    got = core.merge(base + base)
    exp2 = dict(witness.merge(base))
    exp2["skipped"] = len(parts)
    verify(got, exp2, "整段重放")
    if got["skipped"] != len(parts):
        fail("整段重放跳过数 %r 期望 %d" % (got.get("skipped"), len(parts)))

    # 三、精度：1e±150 尺度、1e16 近抵消、次正规与跨上限中间量
    for case in ("huge", "cancel", "subnormal"):
        blob, _nrec, _nval = cases.stream(case, 9)
        both(blob, case)

    # 四、边界与畸形：逐类唯一错误编号；跳过型继续，致命型终止
    good = cases.stream("fixed", 5)[0]
    bad = [
        (40001, rec(3, 0, 0, [1.0])),
        (40001, b"\x00" + rec(2, 0, 1, [1.0])[1:]),
        (40002, rec(2, KEYS, 0, [1.0])),
        (40002, rec(2, 65535, 0, [1.0])),
        (40003, _HDR.pack(2, 0, 0, 9, 8) + b"\x00" + bytes(64)),
        (40004, _HDR.pack(2, 0, 0, 0, 0) + bytes(4)),
        (40004, _HDR.pack(2, 0, 0, 0, MAXB + 1) + bytes(8)),
        (40005, _HDR.pack(2, 0, 0, 4, 9) + b"\x00\x02" + bytes(72)),
        (40006, rec(2, 0, 0, [1.0, float("nan")])),
        (40006, rec(2, 0, 0, [float("inf")])),
        (40006, rec(1, 0, 0, [float("-inf"), 1.0])),
        (40006, rec(2, 0, 0, [1e308, 1e308])),
    ]
    for code, blob in bad:
        try:
            core.merge(blob)
            fail("畸形记录 %d 未报错" % code)
        except ValueError as e:
            if not e.args or e.args[0] != code:
                fail("畸形记录错误码 %r 期望 %d" % (e.args[:1], code))
        except Exception as e:  # noqa: BLE001
            fail("畸形记录抛了 %r 期望 ValueError(%d)" % (type(e).__name__, code))
    # 跳过型：重复记录编号被丢弃并计数，其余不变
    dup = (rec(2, 0, 0, [2.0, 4.0]) + rec(2, 1, 1, [1.0])
           + rec(2, 2, 0, [99.0]) + rec(2, 3, 2, [6.0]))
    got = core.merge(dup)
    if got["records"] != 3 or got["skipped"] != 1 or got["n"] != 4:
        fail("跳过型处理不对：%r" % (got,))
    if abs(got["total"] - 13.0) > 1e-12:
        fail("跳过型合计 %r 期望 13" % (got.get("total"),))
    # 补齐位与被掩位里的非有限值一律不计入
    pad = rec(2, 0, 0, [1.0, 2.0, float("nan"), float("inf")], valid=2)
    got = core.merge(pad)
    if got["n"] != 2 or abs(got["total"] - 3.0) > 1e-12:
        fail("补齐位不计入处理不对：%r" % (got,))
    # 尾部残记录静默丢弃
    tail_blob = good + good[:11]
    verify(core.merge(tail_blob), exact(good), "尾部残记录")
    both(good, "坏输入之后复算")

    # 五、资源：4 KB / 1 MB / 4 MB 三档，新增内存峰值与合并缓冲分配
    for name, count in (("4KB", 4), ("1MB", 1024), ("4MB", 4096)):
        blob = b"".join(cases.gen_records(count))
        core.reset_stats()
        got, peak = peak_of(lambda: core.merge(blob))
        st = core.stats()
        if peak > MEM_MAX:
            fail("%s 单次调用新增内存峰值 %d 字节超过 %d" % (name, peak, MEM_MAX))
        if st.get("alloc", 0) != 0:
            fail("%s 合并缓冲被新增分配了 %d 次" % (name, st["alloc"]))
        if got["records"] != count:
            fail("%s 记录条数 %r 期望 %d" % (name, got.get("records"), count))

    # 六、性能：与只读参照比吞吐，且规模放大 10 倍后每取值耗时涨幅不超过 10%
    bulk, _nrec, nval = cases.stream("bulk", 12)
    tb, tn = best_pair(lambda: witness.merge(bulk), lambda: core.merge(bulk))
    got = core.merge(bulk)
    verify(got, witness.merge(bulk), "性能档")
    ratio = tb / max(tn, 1e-9)
    if ratio < ACCEL:
        fail("吞吐只有只读参照的 %.2f 倍（参照 %.1f ms，当前 %.3f ms）"
             % (ratio, tb * 1e3, tn * 1e3))
    small, _a, nsmall = cases.stream("bulk", 21, 32, 512)
    big, _b, nbig = cases.stream("big", 22, 320, 512)
    core.merge(small)
    core.merge(big)
    ratio, t_small, t_big = per_unit_pair(lambda: core.merge(small),
                                          lambda: core.merge(big), nsmall, nbig)
    if ratio > 1.0 + DROP:
        fail("规模放大 10 倍后每取值耗时从 %.1f ns 涨到 %.1f ns（超过 %.0f%%）"
             % (t_small * 1e9, t_big * 1e9, DROP * 100))

    # 七、稳定性：八线程并发结果与单线程一致
    docs = []
    for case in ("fixed", "var", "mixed", "cancel"):
        blob, _nrec, _nval = cases.stream(case, 31)
        docs.append((blob, exact(blob)))
    errors = []
    barrier = threading.Barrier(8)

    def work(k):
        try:
            barrier.wait()
            for r in range(2):
                blob, exp = docs[(k + r) % len(docs)]
                verify(core.merge(blob), exp, "并发%d" % k)
        except SystemExit:
            errors.append("线程 %d 断言失败" % k)
        except Exception as e:  # noqa: BLE001
            errors.append("线程 %d 抛 %r" % (k, e))

    threads = [threading.Thread(target=work, args=(k,)) for k in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    if errors:
        fail("并发不一致: " + errors[0])
    for blob, exp in docs:
        verify(core.merge(blob), exp, "并发后复算")

    # 八、工具链
    import bench
    bench.main()
    print("OK recpad")
    sys.exit(0)


if __name__ == "__main__":
    main()
