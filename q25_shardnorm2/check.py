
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

import array
import math
import random

IDS = 4096


def exact(shards):
    """第二条参照：把归一化取值一次摊平，再整体精确蒸馏。"""
    seen = set()
    n = 0
    skipped = 0
    xs = []
    best = 0.0
    for sid, off, sc, blob in shards:
        if sid in seen:
            skipped += 1
            continue
        seen.add(sid)
        mv = memoryview(blob)
        if mv.format != "d" or mv.itemsize != 8:
            mv = mv.cast("d")
        n += len(mv)
        if off == 0.0 and sc == 1.0:
            for v in mv:
                xs.append(v)
                a = v if v >= 0.0 else -v
                if a > best:
                    best = a
        else:
            for v in mv:
                x = (v - off) / sc
                xs.append(x)
                a = x if x >= 0.0 else -x
                if a > best:
                    best = a
    total = math.fsum(xs)
    mean = (total / n) if n else 0.0
    ss = math.fsum([(x - mean) ** 2 for x in xs]) if xs else 0.0
    return {"n": n, "skipped": skipped, "total": total, "mean": mean,
            "ss": ss, "max_abs": best}


def verify(got, exp, tag):
    if not isinstance(got, dict):
        fail("%s 返回值不是字典" % tag)
    for k in ("n", "skipped"):
        if got.get(k) != exp[k]:
            fail("%s %s=%r 期望 %r" % (tag, k, got.get(k), exp[k]))
    for k in ("total", "mean", "ss", "max_abs"):
        try:
            g = float(got.get(k))
        except (TypeError, ValueError):
            fail("%s %s 不是数值" % (tag, k))
        if abs(g - exp[k]) > REL * max(abs(exp[k]), 1e-300):
            fail("%s %s=%r 期望 %r" % (tag, k, g, exp[k]))


def both(sh, tag):
    verify(core.merge(sh), exact(sh), tag + "/摊平重算")
    verify(core.merge(sh), witness.merge(sh), tag + "/只读参照")


def regroup(vals, mode, seed=7):
    """把同一批取值按不同分片边界重新切分。"""
    rnd = random.Random(seed)
    groups = []
    if mode == "one":
        groups = [list(vals)]
    elif mode == "pairs":
        groups = [vals[i:i + 2] for i in range(0, len(vals), 2)]
    elif mode == "pervalue":
        groups = [[v] for v in vals]
    elif mode == "random":
        prev = 0
        for c in sorted(rnd.sample(range(len(vals) + 1), min(9, len(vals)))):
            groups.append(vals[prev:c])
            prev = c
        groups.append(vals[prev:])
    elif mode == "skipempty":
        groups = []
        for v in vals:
            if len(groups) % 2 == 0:
                groups.append([])
            groups.append([v])
    else:
        raise ValueError(mode)
    return [(i, 0.0, 1.0, array.array("d", g).tobytes())
            for i, g in enumerate(groups)]


def main():
    # 一、功能：等规模、悬殊尺度、偏移归一化、宽尺度、次正规、近抵消与参差形态
    for case in ("uniform", "scaled", "offset", "wide", "subnormal", "cancel",
                 "single", "many", "ragged", "replay"):
        sh, _nv = cases.shards(case, 7)
        both(sh, case)
    verify(core.merge([]),
           {"n": 0, "skipped": 0, "total": 0.0, "mean": 0.0, "ss": 0.0,
            "max_abs": 0.0}, "空输入")

    # 二、不变量：同一批取值按五种分片粒度重切，各项逐项一致
    rnd = random.Random(13)
    vals = [rnd.gauss(0.0, 1.0) for _ in range(600)]
    one = [(0, 0.0, 1.0, array.array("d", vals).tobytes())]
    exp = exact(one)
    ref = witness.merge(one)
    for mode in ("one", "pairs", "pervalue", "random", "skipempty"):
        parts = regroup(vals, mode)
        verify(core.merge(parts), exp, "重切/%s" % mode)
        verify(core.merge(parts), ref, "重切/%s/只读参照" % mode)
    # 跨分片抵消：同一批取值按五种粒度重切后合计都必须精确等于 1.0
    bleed = [1e16, 1.0, -1e16] * 64
    one_b = [(0, 0.0, 1.0, array.array("d", bleed).tobytes())]
    exp_b = exact(one_b)
    for mode in ("one", "pairs", "pervalue", "random", "skipempty"):
        verify(core.merge(regroup(bleed, mode)), exp_b, "跨分片抵消/%s" % mode)
    # 分片顺序任意打乱后仍然一致
    base = cases.shards("scaled", 5)[0]
    exp0 = exact(base)
    shuffled = list(base)
    random.Random(5).shuffle(shuffled)
    both(shuffled, "打乱顺序")
    verify(core.merge(shuffled), exp0, "打乱顺序/摊平重算")
    # 整段重放两轮：重复编号被跳过，其余五项不变
    replay = list(base) + list(base)
    got = core.merge(replay)
    exp2 = dict(exp0)
    exp2["skipped"] = len(base)
    verify(got, exp2, "整段重放")
    if got["skipped"] != len(base):
        fail("整段重放跳过数 %r 期望 %d" % (got.get("skipped"), len(base)))

    # 三、精度：偏移归一化、1e16 近抵消、次正规与跨上限中间量
    for case in ("offset", "cancel", "subnormal", "wide"):
        sh, _nv = cases.shards(case, 9)
        both(sh, case)

    # 四、边界与畸形：逐类唯一错误编号；跳过型继续，致命型终止
    good = cases.shards("uniform", 3)[0]
    one8 = array.array("d", [1.0]).tobytes()
    bad = [
        (40001, [(-1, 0.0, 1.0, one8)]),
        (40001, [(IDS, 0.0, 1.0, one8)]),
        (40002, [(0, 0.0, 1.0, b"")] * 8193),
        (40003, [(0, 0.0, 0.0, one8)]),
        (40003, [(0, 0.0, -1.0, one8)]),
        (40003, [(0, 0.0, float("nan"), one8)]),
        (40003, [(0, 0.0, float("inf"), one8)]),
        (40003, [(0, float("nan"), 1.0, one8)]),
        (40003, [(0, float("inf"), 1.0, one8)]),
        (40004, [(0, 0.0, 1.0, one8 + b"\x00" * 7)]),
        (40006, [(0, 0.0, 1.0, array.array("d", [1.0, float("nan")]).tobytes())]),
        (40006, [(0, 0.0, 1.0, array.array("d", [float("inf")]).tobytes())]),
        (40006, [(0, 0.0, 1.0, array.array("d", [float("-inf")]).tobytes())]),
        (40007, [(0, 0.0, 1.0, array.array("d", [1e308, 1e308]).tobytes())]),
        (40007, [(0, 0.0, 0.5, array.array("d", [1e308, 1e308]).tobytes())]),
        (40007, [(0, -1e308, 1.0, array.array("d", [1e308]).tobytes())]),
    ]
    for code, sh in bad:
        try:
            core.merge(sh)
            fail("畸形分片 %d 未报错" % code)
        except ValueError as e:
            if not e.args or e.args[0] != code:
                fail("畸形分片错误码 %r 期望 %d" % (e.args[:1], code))
        except Exception as e:  # noqa: BLE001
            fail("畸形分片抛了 %r 期望 ValueError(%d)" % (type(e).__name__, code))
    # 跳过型：空字节串与重复编号都不算错
    skipcase = [(0, 0.0, 1.0, array.array("d", [2.0, 4.0]).tobytes()),
                (1, 0.0, 1.0, b""),
                (0, 0.0, 1.0, array.array("d", [9.0]).tobytes()),
                (2, 0.0, 1.0, b"")]
    got = core.merge(skipcase)
    if got["n"] != 2 or got["skipped"] != 1 or abs(got["total"] - 6.0) > 1e-12:
        fail("跳过型处理不对：%r" % (got,))
    both(good, "坏输入之后复算")

    # 五、资源：4 KB / 1 MB / 4 MB 三档，新增内存峰值与工作缓冲分配
    for name, nshards in (("4KB", 1), ("1MB", 256), ("4MB", 1024)):
        sh = list(cases.gen_shards(nshards))
        core.reset_stats()
        _r, peak = peak_of(lambda: core.merge(sh))
        st = core.stats()
        if peak > MEM_MAX:
            fail("%s 单次调用新增内存峰值 %d 字节超过 %d" % (name, peak, MEM_MAX))
        if st.get("alloc", 0) != 0:
            fail("%s 工作缓冲被新增分配了 %d 次" % (name, st["alloc"]))

    # 六、性能：与只读参照比吞吐，且规模放大 10 倍后每取值耗时涨幅不超过 10%
    bulk, _nv = cases.shards("bulk", 12)
    tb, tn = best_pair(lambda: witness.merge(bulk), lambda: core.merge(bulk))
    got = core.merge(bulk)
    verify(got, witness.merge(bulk), "性能档")
    ratio = tb / max(tn, 1e-9)
    if ratio < ACCEL:
        fail("吞吐只有只读参照的 %.2f 倍（参照 %.1f ms，当前 %.3f ms）"
             % (ratio, tb * 1e3, tn * 1e3))
    small, _a = cases.shards("bulk", 21, 32)
    big, _b = cases.shards("big", 22, 320)
    core.merge(small)
    core.merge(big)
    ratio, t_small, t_big = per_unit_pair(lambda: core.merge(small),
                                          lambda: core.merge(big),
                                          32 * 512, 320 * 512)
    if ratio > 1.0 + DROP:
        fail("规模放大 10 倍后每取值耗时从 %.1f ns 涨到 %.1f ns（超过 %.0f%%）"
             % (t_small * 1e9, t_big * 1e9, DROP * 100))

    # 七、稳定性：八线程并发结果与单线程一致
    docs = []
    for case in ("uniform", "scaled", "offset", "cancel"):
        sh, _nv = cases.shards(case, 31)
        docs.append((sh, exact(sh)))
    errors = []
    barrier = threading.Barrier(8)

    def work(k):
        try:
            barrier.wait()
            for r in range(2):
                sh, exp = docs[(k + r) % len(docs)]
                verify(core.merge(sh), exp, "并发%d" % k)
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
    for sh, exp in docs:
        verify(core.merge(sh), exp, "并发后复算")

    # 八、工具链
    import bench
    bench.main()
    print("OK shardnorm2")
    sys.exit(0)


if __name__ == "__main__":
    main()
