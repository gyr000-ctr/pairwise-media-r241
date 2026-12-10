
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

import random

STEPS = 1024
MAXW = 16777216
KEYS = ("batches", "weight", "skipped")
FLOATS = ("q10", "q30", "q50", "q70", "q90", "step_total", "mean")


def exact(events, base=1.0):
    """第二条参照：整数直方图逐条累加，分位按累计权重一次定位。"""
    hist = [0] * STEPS
    batches = 0
    cur = -1
    total = 0
    skipped = 0
    idx_sum = 0
    for b, i, w in events:
        if b < cur:
            raise ValueError(40001)
        if b != cur:
            cur = b
            batches += 1
        if w.__class__ is not int or w < 0 or w > 65535:
            raise ValueError(40005)
        if i < 0 or i >= STEPS:
            raise ValueError(40002)
        if w == 0:
            skipped += 1
            continue
        total += w
        if total > MAXW:
            raise ValueError(40004)
        hist[i] += w
        idx_sum += i * w
    if not total:
        return {"batches": batches, "weight": 0, "skipped": skipped,
                "q10": 0.0, "q30": 0.0, "q50": 0.0, "q70": 0.0, "q90": 0.0,
                "step_total": 0.0, "mean": 0.0}
    q = []
    for k in (1, 3, 5, 7, 9):
        rank = (k * total + 9) // 10
        run = 0
        pos = 0
        while run < rank:
            run += hist[pos]
            pos += 1
        q.append(base * (pos - 1))
    step = abs(q[1] - q[0]) + abs(q[2] - q[1]) + abs(q[3] - q[2]) + abs(q[4] - q[3])
    return {"batches": batches, "weight": total, "skipped": skipped,
            "q10": q[0], "q30": q[1], "q50": q[2], "q70": q[3], "q90": q[4],
            "step_total": step,
            "mean": (idx_sum * base) / total}


def verify(got, exp, tag):
    if not isinstance(got, dict):
        fail("%s 返回值不是字典" % tag)
    for k in KEYS:
        if got.get(k) != exp[k]:
            fail("%s %s=%r 期望 %r" % (tag, k, got.get(k), exp[k]))
    for k in FLOATS:
        try:
            g = float(got.get(k))
        except (TypeError, ValueError):
            fail("%s %s 不是数值" % (tag, k))
        if abs(g - exp[k]) > REL * max(abs(exp[k]), 1e-300):
            fail("%s %s=%r 期望 %r" % (tag, k, g, exp[k]))


def both(ev, tag, base=1.0):
    verify(core.quantiles(ev, base), exact(ev, base), tag + "/整数重算")
    verify(core.quantiles(ev, base), witness.quantiles(ev, base), tag + "/只读参照")


def main():
    # 一、功能：均匀、双峰、悬殊权重、单台阶、满台阶、稀疏与边界
    for case in ("uniform", "bimodal", "heavy", "single", "steps", "sparse",
                 "boundary"):
        ev = cases.events(case, 7)
        both(ev, case)
    verify(core.quantiles([]),
           {"batches": 0, "weight": 0, "skipped": 0, "q10": 0.0, "q30": 0.0,
            "q50": 0.0, "q70": 0.0, "q90": 0.0, "step_total": 0.0, "mean": 0.0},
           "空输入")

    # 二、不变量：同一份增量按任意次序并入、按任意粒度拆条后各项一致
    base = cases.events("uniform", 13)
    exp = exact(base)
    rnd = random.Random(13)
    for seed in (1, 2, 3):
        order = {}
        for ev in base:
            order.setdefault(ev[0], []).append(ev)
        mixed = []
        for b in sorted(order):
            grp = list(order[b])
            rnd.shuffle(grp)
            mixed.extend(grp)
        verify(core.quantiles(mixed), exp, "批内重排%d" % seed)
    # 每条拆成两条：权重拆半后逐项一致
    split = []
    for b, i, w in base:
        if w >= 2:
            split.append((b, i, w // 2))
            split.append((b, i, w - w // 2))
        else:
            split.append((b, i, w))
    verify(core.quantiles(split), exp, "按权重拆条")
    # 零权重条目混入后只有跳过数变化
    mixed0 = []
    for k, ev in enumerate(base):
        if k % 7 == 0:
            mixed0.append((ev[0], 0, 0))
        mixed0.append(ev)
    got = core.quantiles(mixed0)
    exp0 = dict(exp)
    exp0["skipped"] = exp["skipped"] + len(range(0, len(base), 7))
    verify(got, exp0, "混入零权重")
    # 分位阶梯单调不减，且总变差由相邻差分定义
    q = [got["q10"], got["q30"], got["q50"], got["q70"], got["q90"]]
    for a, b in zip(q, q[1:]):
        if b < a:
            fail("分位阶梯不单调：%r" % (q,))
    if abs(got["step_total"] -
           (abs(q[1] - q[0]) + abs(q[2] - q[1]) + abs(q[3] - q[2])
            + abs(q[4] - q[3]))) > 1e-12:
        fail("阶梯总变差与相邻分位差不符：%r" % (got["step_total"],))

    # 三、精度：基数取极大、次正规与 2 的幂，全部量按基数整体缩放
    for base_v in (1e150, 5e-324, 2.0 ** 150, 1e-300):
        ev = cases.events("uniform", 9)
        both(ev, "基数%r" % base_v, base_v)
        ev2 = cases.events("boundary", 9)
        both(ev2, "边界%r" % base_v, base_v)
    ev9 = cases.events("heavy", 11)
    g1 = core.quantiles(ev9, 1.0)
    g2 = core.quantiles(ev9, 2.0 ** 150)
    for k in FLOATS:
        want = g1[k] * (2.0 ** 150)
        if abs(g2[k] - want) > REL * max(abs(want), 1e-300):
            fail("基数整体缩放后 %s=%r 期望 %r" % (k, g2[k], want))

    # 四、边界与畸形：逐类唯一错误编号；跳过型继续，致命型终止
    good = cases.events("uniform", 3)
    bad = [
        (40001, [(0, 0, 1), (0, 1, 2), (-1, 2, 3)]),
        (40001, [(3, 0, 1), (2, 1, 2)]),
        (40002, [(0, STEPS, 1)]),
        (40002, [(0, -1, 1)]),
        (40005, [(0, 0, 65536)]),
        (40005, [(0, 0, -1)]),
        (40005, [(0, 0, 1.5)]),
        (40005, [(0, 0, True)]),
        (40004, [(0, 0, 65535)] * 257),
    ]
    for code, ev in bad:
        try:
            core.quantiles(ev)
            fail("畸形增量 %d 未报错" % code)
        except ValueError as e:
            if not e.args or e.args[0] != code:
                fail("畸形增量错误码 %r 期望 %d" % (e.args[:1], code))
        except Exception as e:  # noqa: BLE001
            fail("畸形增量抛了 %r 期望 ValueError(%d)" % (type(e).__name__, code))
    for base_v in (0.0, -1.0, float("nan"), float("inf")):
        try:
            core.quantiles([(0, 0, 1)], base_v)
            fail("非法基数 %r 未报错" % base_v)
        except ValueError as e:
            if not e.args or e.args[0] != 40006:
                fail("非法基数错误码 %r 期望 40006" % (e.args[:1],))
        except Exception as e:  # noqa: BLE001
            fail("非法基数抛了 %r 期望 ValueError(40006)" % (type(e).__name__,))
    # 跳过型：零权重条目被丢弃并计数，其余不变
    skipcase = [(0, 5, 2), (0, 5, 0), (0, 7, 4), (1, 5, 0), (1, 9, 6)]
    got = core.quantiles(skipcase)
    if got["weight"] != 12 or got["skipped"] != 2 or got["batches"] != 2:
        fail("跳过型处理不对：%r" % (got,))
    if abs(got["q10"] - 5.0) > 1e-12 or abs(got["q90"] - 9.0) > 1e-12:
        fail("跳过型分位不对：%r" % (got,))
    both(good, "坏输入之后复算")

    # 五、资源：4 KB / 1 MB / 4 MB 三档，新增内存峰值与统计表分配
    for name, count in (("4KB", 1024), ("1MB", 16384), ("4MB", 65536)):
        ev = list(cases.gen_events(count))
        core.reset_stats()
        got, peak = peak_of(lambda: core.quantiles(ev))
        st = core.stats()
        if peak > MEM_MAX:
            fail("%s 单次调用新增内存峰值 %d 字节超过 %d" % (name, peak, MEM_MAX))
        if st.get("alloc", 0) != 0:
            fail("%s 统计表被新增分配了 %d 次" % (name, st["alloc"]))
        if got["weight"] <= 0:
            fail("%s 权重总和 %r 不是正数" % (name, got.get("weight")))

    # 六、性能：与只读参照比吞吐，且规模放大 10 倍后每条耗时涨幅不超过 10%
    bulk = cases.events("bulk", 12)
    tb, tn = best_pair(lambda: witness.quantiles(bulk), lambda: core.quantiles(bulk))
    got = core.quantiles(bulk)
    verify(got, witness.quantiles(bulk), "性能档")
    ratio = tb / max(tn, 1e-9)
    if ratio < ACCEL:
        fail("吞吐只有只读参照的 %.2f 倍（参照 %.1f ms，当前 %.3f ms）"
             % (ratio, tb * 1e3, tn * 1e3))
    small = cases.events("bulk", 21, 1024)
    big = cases.events("big", 22, 10240)
    core.quantiles(small)
    core.quantiles(big)
    ratio, t_small, t_big = per_unit_pair(lambda: core.quantiles(small),
                                          lambda: core.quantiles(big),
                                          len(small), len(big))
    if ratio > 1.0 + DROP:
        fail("规模放大 10 倍后每条耗时从 %.1f ns 涨到 %.1f ns（超过 %.0f%%）"
             % (t_small * 1e9, t_big * 1e9, DROP * 100))

    # 七、稳定性：八线程并发结果与单线程一致
    docs = []
    for case in ("uniform", "bimodal", "heavy", "sparse"):
        ev = cases.events(case, 31)
        docs.append((ev, exact(ev)))
    errors = []
    barrier = threading.Barrier(8)

    def work(k):
        try:
            barrier.wait()
            for r in range(2):
                ev, exp = docs[(k + r) % len(docs)]
                verify(core.quantiles(ev), exp, "并发%d" % k)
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
    for ev, exp in docs:
        verify(core.quantiles(ev), exp, "并发后复算")

    # 八、工具链
    import bench
    bench.main()
    print("OK quantstep")
    sys.exit(0)


if __name__ == "__main__":
    main()
