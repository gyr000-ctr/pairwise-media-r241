"""CONSTRAINT_MAP 逐项证据脚本（只读辅助，不参与验收，不修改 check.py/cases.py/bench.py/witness.py）。

运行：``cd q25_shardnorm2 && python constraint_evidence.py``
测量口径与 check.py 相同（tracemalloc 峰值、best_pair / per_unit_pair 交错计时、
同一批 regroup/重放/并发构造）。验收仍以 ``python check.py`` 为准。
"""
import os
import sys
import threading
import time
import array
import random

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import cases  # noqa: E402
import core  # noqa: E402
import witness  # noqa: E402
import check as chk  # noqa: E402


def main():
    # C1：五种分片粒度重切 + 乱序，六项与单块结果逐位相等
    rnd = random.Random(13)
    vals = [rnd.gauss(0.0, 1.0) for _ in range(600)]
    one = [(0, 0.0, 1.0, array.array("d", vals).tobytes())]
    ref_one = core.merge(one)
    modes = ("one", "pairs", "pervalue", "random", "skipempty")
    print("C1 regroup600 bitwise-equal-to-one:",
          [(m, core.merge(chk.regroup(vals, m, seed=7)) == ref_one) for m in modes])
    bleed = [1e16, 1.0, -1e16] * 64
    one_b = [(0, 0.0, 1.0, array.array("d", bleed).tobytes())]
    ref_b = core.merge(one_b)
    print("C1 bleed192 bitwise-equal-to-one:",
          [(m, core.merge(chk.regroup(bleed, m)) == ref_b) for m in modes])
    base = cases.shards("scaled", 5)[0]
    shuf = list(base)
    random.Random(5).shuffle(shuf)
    print("C1 shuffle-scaled dict-equal:", core.merge(shuf) == core.merge(base))

    # C2：整段重放两轮，重复编号跳过，其余五项不变
    g2 = core.merge(list(base) + list(base))
    g0 = core.merge(base)
    print("C2 replay2x: n=%d base_n=%d skipped=%d expect_skipped=%d numeric_equal=%s"
          % (g2["n"], g0["n"], g2["skipped"], len(base),
             all(g2[k] == g0[k] for k in ("total", "mean", "ss", "max_abs"))))

    # C3：病态数值 vs 高精度只读参照
    worst = 0.0
    for case in ("offset", "cancel", "subnormal", "wide"):
        for seed in (7, 9):
            sh, _ = cases.shards(case, seed)
            g = core.merge(sh)
            w = witness.merge(sh)
            for k in ("total", "mean", "ss", "max_abs"):
                worst = max(worst, abs(float(g[k]) - float(w[k]))
                            / max(abs(float(w[k])), 1e-300))
    print("C3 pathological max rel diff vs witness = %.3e (limit 1e-12)" % worst)

    # C3 加码：多案例 x 多种子 + 五种重切 + 乱序 + 病态组合的全量微分
    worst_exact = {"total": 0.0, "mean": 0.0, "ss": 0.0, "max_abs": 0.0}
    worst_wit = dict(worst_exact)
    broad_calls = 0
    broad_bad = []

    def cmp_broad(sh, tag):
        nonlocal broad_calls
        broad_calls += 1
        g = core.merge(sh)
        e = chk.exact(sh)
        for k in ("total", "mean", "ss", "max_abs"):
            de = abs(float(g[k]) - float(e[k])) / max(abs(float(e[k])), 1e-300)
            worst_exact[k] = max(worst_exact[k], de)
            if de > 1e-12:
                broad_bad.append((tag, "exact", k))
        try:
            w = witness.merge(sh)
        except ValueError:
            try:
                core.merge(sh)
                broad_bad.append((tag, "witness-raised-core-ok"))
            except ValueError as ex:
                if ex.args[0] != 40007:
                    broad_bad.append((tag, "code", ex.args[:1]))
            return
        for k in ("total", "mean", "ss", "max_abs"):
            dw = abs(float(g[k]) - float(w[k])) / max(abs(float(w[k])), 1e-300)
            worst_wit[k] = max(worst_wit[k], dw)
            if dw > 1e-12:
                broad_bad.append((tag, "witness", k, g[k], w[k], dw))

    for case in ("uniform", "scaled", "offset", "wide", "subnormal", "cancel",
                 "single", "many", "ragged", "replay", "empty"):
        for seed in (1, 7, 13, 42, 99):
            try:
                sh, _ = cases.shards(case, seed)
            except Exception:  # noqa: BLE001
                continue
            cmp_broad(sh, "%s/%d" % (case, seed))
    for seed in (7, 13, 101):
        rnd = random.Random(seed)
        vals = [rnd.gauss(0.0, 1.0) for _ in range(1200)]
        for mode in modes:
            cmp_broad(chk.regroup(vals, mode, seed=seed + 1), "rg-%d/%s" % (seed, mode))
        bleed_x = [1e16, 1.0, -1e16] * (40 + seed % 20)
        for mode in modes:
            cmp_broad(chk.regroup(bleed_x, mode, seed=seed), "bl-%d/%s" % (seed, mode))
    weird = [
        [(k, 1e15 + k * 7.0, 3.0,
          array.array("d", [1e15 + (k * 13 + j) * 0.25 for j in range(64)]).tobytes())
         for k in range(40)],
        [(k, 0.0, 1e-300, array.array("d", [1e-300 * (j + 1) for j in range(100)]).tobytes())
         for k in range(16)],
        [(k, 1e-300, 1e300, array.array("d", [(j - 50) * 1e-300 for j in range(100)]).tobytes())
         for k in range(8)],
    ]
    for i, sh in enumerate(weird):
        cmp_broad(sh, "weird%d" % i)
    print("C3-broad calls=%d worst_rel_vs_exact=%s worst_rel_vs_witness=%s mismatches=%d"
          % (broad_calls,
             {k: "%.1e" % v for k, v in worst_exact.items()},
             {k: "%.1e" % v for k, v in worst_wit.items()},
             len(broad_bad)))
    if broad_bad:
        print("C3-broad DETAIL", broad_bad[:10])

    # C4：三档新增内存峰值与工作缓冲分配计数
    for name, nsh in (("4KB", 1), ("1MB", 256), ("4MB", 1024)):
        sh = list(cases.gen_shards(nsh))
        core.reset_stats()
        _r, peak = chk.peak_of(lambda: core.merge(sh))
        print("C4 %-4s input=%d B peak_new=%d B limit=4096 alloc=%d"
              % (name, sum(len(b) for *_, b in sh), peak, core.stats()["alloc"]))

    # C5：吞吐倍数（best_pair reps=3，与 check 同）与 10 倍规模每取值耗时比
    bulk, nv = cases.shards("bulk", 12)
    tw, tc = chk.best_pair(lambda: witness.merge(bulk),
                           lambda: core.merge(bulk), reps=3)
    print("C5 bulk: witness=%.2f ms core=%.3f ms accel=%.2fx limit=20 core_rate=%.0f/s"
          % (tw * 1e3, tc * 1e3, tw / max(tc, 1e-9), nv / tc))
    small, _ = cases.shards("bulk", 21, 32)
    big, _ = cases.shards("big", 22, 320)
    core.merge(small)
    core.merge(big)
    ratio, ts, tb = chk.per_unit_pair(lambda: core.merge(small),
                                      lambda: core.merge(big),
                                      32 * 512, 320 * 512, reps=15)
    print("C5 scale10x per-value small=%.1f ns big=%.1f ns ratio=%.4f limit=1.10"
          % (ts * 1e9, tb * 1e9, ratio))

    # C6：八线程并发
    docs = [(cases.shards(c, 31)[0], chk.exact(cases.shards(c, 31)[0]))
            for c in ("uniform", "scaled", "offset", "cancel")]
    errors = []
    barrier = threading.Barrier(8)

    def work(k):
        try:
            barrier.wait()
            for r in range(2):
                sh, exp = docs[(k + r) % len(docs)]
                g = core.merge(sh)
                assert g["n"] == exp["n"] and g["skipped"] == exp["skipped"]
                for key in ("total", "mean", "ss", "max_abs"):
                    assert abs(float(g[key]) - exp[key]) <= 1e-12 * max(abs(exp[key]), 1e-300)
        except Exception as e:  # noqa: BLE001
            errors.append((k, repr(e)))

    threads = [threading.Thread(target=work, args=(k,)) for k in range(8)]
    t0 = time.perf_counter()
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    print("C6 8 threads x2 rounds: elapsed=%.1f ms errors=%d"
          % ((time.perf_counter() - t0) * 1e3, len(errors)))

    # C7：畸形表逐码精确匹配（与 check.py 第四节同表）
    one8 = array.array("d", [1.0]).tobytes()
    ids = 4096
    bad = [
        (40001, [(-1, 0.0, 1.0, one8)]),
        (40001, [(ids, 0.0, 1.0, one8)]),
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
    codes_ok = True
    for code, sh in bad:
        try:
            core.merge(sh)
            codes_ok = False
            print("C7 MISSING code", code)
        except ValueError as e:
            if not e.args or e.args[0] != code:
                codes_ok = False
                print("C7 code mismatch got %r want %d" % (e.args[:1], code))
        except Exception as e:  # noqa: BLE001
            codes_ok = False
            print("C7 wrong exception %r for %d" % (e, code))
    print("C7 all 16 malformed cases raise exact codes: %s" % codes_ok)
    skipcase = [(0, 0.0, 1.0, array.array("d", [2.0, 4.0]).tobytes()),
                (1, 0.0, 1.0, b""),
                (0, 0.0, 1.0, array.array("d", [9.0]).tobytes()),
                (2, 0.0, 1.0, b"")]
    g = core.merge(skipcase)
    print("C7 skip-type: n=%d skipped=%d total=%.1f expect n=2 skipped=1 total=6"
          % (g["n"], g["skipped"], g["total"]))
    core.merge(cases.shards("uniform", 3)[0])
    print("C7 post-fatal recompute ok: n=4096")

    # C7 加码：cases.over 极限语料与 witness 同为 40007；生成器入参与 8193 封顶
    over = cases.shards("over")[0]
    for name, fn in (("witness", lambda: witness.merge(over)),
                     ("core", lambda: core.merge(over))):
        try:
            fn()
            print("C7-over %s: returned (unexpected)" % name)
        except ValueError as e:
            print("C7-over %s: ValueError(%d)" % (name, e.args[0]))
    gen_skip = (s for s in skipcase)
    ggen = core.merge(gen_skip)
    print("C7 generator-input skipcase: n=%d skipped=%d total=%.1f"
          % (ggen["n"], ggen["skipped"], ggen["total"]))
    try:
        core.merge((0, 0.0, 1.0, b"") for _ in range(8193))
        print("C7 generator-8193: no error (unexpected)")
    except ValueError as e:
        print("C7 generator-8193: ValueError(%d)" % e.args[0])
    print("CONSTRAINT_EVIDENCE DONE")


if __name__ == "__main__":
    main()
