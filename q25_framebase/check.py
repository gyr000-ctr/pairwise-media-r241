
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
import struct
import zlib

WIDTH = {1: 1, 2: 2, 3: 4}
MAXPAY = 2048


def exact(blob):
    """第二条参照：整块按下标推进并逐帧取值，最后一次性精确蒸馏。"""
    i = 0
    L = len(blob)
    n = 0
    skipped = 0
    c1 = c2 = c3 = 0
    digest = 0
    vals = []
    while i + 8 <= L:
        v = blob[i]
        w = WIDTH.get(v)
        if w is None:
            raise ValueError(40001)
        plen = blob[i + 1 + w] | (blob[i + 2 + w] << 8)
        if plen > MAXPAY:
            raise ValueError(40002)
        need = 7 + w + plen
        if i + need > L:
            break
        if plen < 8 or (plen - 8) % 8:
            skipped += 1
        else:
            crc = int.from_bytes(blob[i + 3 + w:i + 7 + w], "little")
            if zlib.crc32(blob[i + 7 + w:i + need]) != crc:
                skipped += 1
            else:
                val = math.fsum(struct.unpack_from(
                    "<%dd" % ((plen - 8) // 8 + 1), blob, i + 7 + w))
                if val != val or math.isinf(val):
                    raise ValueError(40003)
                vals.append(val)
                n += 1
                digest ^= crc
                if v == 1:
                    c1 += 1
                elif v == 2:
                    c2 += 1
                else:
                    c3 += 1
        i += need
    return {"n": n, "skipped": skipped, "by_ver": [c1, c2, c3],
            "crc_xor": digest & 0xFFFFFFFF,
            "value_sum": math.fsum(vals) if vals else 0.0}


def verify(got, exp, tag):
    if not isinstance(got, dict):
        fail("%s 返回值不是字典" % tag)
    for k in ("n", "skipped", "crc_xor"):
        if got.get(k) != exp[k]:
            fail("%s %s=%r 期望 %r" % (tag, k, got.get(k), exp[k]))
    if list(got.get("by_ver") or []) != exp["by_ver"]:
        fail("%s by_ver=%r 期望 %r" % (tag, got.get("by_ver"), exp["by_ver"]))
    try:
        s = float(got.get("value_sum"))
    except (TypeError, ValueError):
        fail("%s value_sum 不是数值" % tag)
    if abs(s - exp["value_sum"]) > REL * max(abs(exp["value_sum"]), 1e-300):
        fail("%s value_sum=%r 期望 %r" % (tag, s, exp["value_sum"]))


def feed(parts):
    """按片段喂入，并检查片段只被取一次。"""
    pulled = {"n": 0}

    def it():
        for p in parts:
            pulled["n"] += 1
            yield p

    got = core.parse(it())
    if pulled["n"] > len(parts):
        fail("片段被重复消费")
    return got


def both(blob, parts, tag, exp=None):
    if exp is None:
        exp = exact(blob)
    verify(feed(parts), exp, tag + "/整块参照")
    verify(feed(parts), witness.parse(parts), tag + "/只读参照")


def raw_frame(ver, src, base, deltas, crc=None, plen=None):
    w = WIDTH[ver]
    body = struct.pack("<%dd" % (len(deltas) + 1), float(base),
                       *[float(d) for d in deltas])
    c = (zlib.crc32(body) & 0xFFFFFFFF) if crc is None else crc
    ln = len(body) if plen is None else plen
    return (bytes([ver]) + int(src).to_bytes(w, "little")
            + struct.pack("<H", ln) + struct.pack("<I", c) + body)


def short_frame(ver, src, body, crc=None):
    """载荷由调用方给定（用于构造载荷长度异常但整帧完整的帧）。"""
    w = WIDTH[ver]
    c = (zlib.crc32(body) & 0xFFFFFFFF) if crc is None else crc
    return (bytes([ver]) + int(src).to_bytes(w, "little")
            + struct.pack("<H", len(body)) + struct.pack("<I", c) + body)


def main():
    # 一、功能：三个版本、混排与增量个数混排，按整块 / 逐字节 / 两字节 / 随机千组切分
    for case in ("v1", "v2", "v3", "mixed", "deltas"):
        raw, _ev = cases.stream(case, 7)
        exp = exact(raw)
        for mode, k in (("whole", 0), ("byte", 0), ("pairs", 0), ("random", 2),
                        ("random", 5), ("random", 23), ("random", 1000)):
            both(raw, cases.split(raw, mode, seed=k, k=k),
                 "%s/%s%d" % (case, mode, k), exp)

    # 二、任意切分等价：短流枚举全部两个切点
    raw, _ev = cases.stream("tiny", 19)
    exp = exact(raw)
    n = len(raw)
    for i in range(n + 1):
        for j in range(i, n + 1):
            verify(feed([raw[:i], raw[i:j], raw[j:]]), exp, "切点(%d,%d)" % (i, j))

    # 三、版本矩阵：同一实例连续处理三种版本，切换后宽度状态各自复位
    for case in ("v1", "v3", "v2", "mixed", "deltas"):
        raw, _ev = cases.stream(case, 13)
        exp = exact(raw)
        verify(feed(cases.split(raw, "whole")), exp, case + "/连续1")
        verify(feed(cases.split(raw, "byte")), exp, case + "/连续2")
        verify(feed(cases.split(raw, "pairs")), exp, case + "/连续3")

    # 四、精度：极端尺度、近抵消与次正规取值
    raw, _ev = cases.stream("numeric", 9)
    exp = exact(raw)
    for mode, k in (("whole", 0), ("byte", 0), ("random", 4)):
        both(raw, cases.split(raw, mode, seed=k, k=k), "numeric/" + mode, exp)

    # 五、边界与畸形：逐类唯一错误编号；跳过型继续，致命型终止
    bad = [
        (40001, b"\x07" + bytes(12)),
        (40001, b"\x00" + raw_frame(1, 0, 1.0, [])[1:]),
        (40001, b"\x04" + bytes(12)),
        (40002, raw_frame(1, 0, 1.0, [], plen=MAXPAY + 1)),
        (40003, raw_frame(2, 3, float("nan"), [])),
        (40003, raw_frame(3, 3, 0.0, [float("inf")])),
        (40003, raw_frame(1, 3, 0.0, [float("-inf")])),
    ]
    for code, chunk in bad:
        for parts in ([chunk], [chunk[i:i + 1] for i in range(len(chunk))]):
            try:
                core.parse(parts)
                fail("畸形帧 %d 未报错" % code)
            except ValueError as e:
                if not e.args or e.args[0] != code:
                    fail("畸形帧错误码 %r 期望 %d" % (e.args[:1], code))
            except Exception as e:  # noqa: BLE001
                fail("畸形帧抛了 %r 期望 ValueError(%d)" % (type(e).__name__, code))

    good = cases.stream("mixed", 21)[0]
    exp = exact(good)
    # 跳过型：3 帧正常 + 1 帧校验和不符 + 1 帧载荷 4 字节 + 1 帧载荷 12 字节
    mix = (raw_frame(1, 1, 3.0, []) + raw_frame(2, 2, 4.0, [], crc=7)
           + raw_frame(3, 3, 5.0, []) + raw_frame(1, 4, -0.5, [])
           + short_frame(2, 5, b"\x00\x00\x00\x00")
           + short_frame(1, 6, b"\x00" * 12))
    for mode in ("whole", "byte", "random"):
        parts = cases.split(mix, mode, seed=3, k=6)
        got = feed(parts)
        if got["n"] != 3 or got["skipped"] != 3:
            fail("跳过型处理不对：n=%r skipped=%r" % (got.get("n"), got.get("skipped")))
        verify(got, witness.parse(parts), "跳过型/只读参照")
    verify(feed(cases.split(good, "byte")), exp, "坏帧之后复算")

    # 六、尾部截断：任意前缀只丢弃尾部残帧
    raw, _ev = cases.stream("mixed", 23)
    for cut in (0, 1, 2, 7, 8, 9, 11, 12, 19, 23, len(raw) - 1, len(raw)):
        both(raw[:cut], [raw[:cut]], "截断%d" % cut)

    # 七、资源：4 KB / 1 MB / 4 MB 三档，新增内存峰值与暂存峰值
    base = cases.stream("huge", 5)[0]
    for name, blob in (("4KB", base[:4096]), ("1MB", (base * 2)[:1 << 20]),
                       ("4MB", (base * 4)[:4 << 20])):
        core.reset_stats()
        got, peak = peak_of(lambda: core.parse([blob]))
        st = core.stats()
        if peak > MEM_MAX:
            fail("%s 单次调用新增内存峰值 %d 字节超过 %d" % (name, peak, MEM_MAX))
        if st.get("staging", 0) > MEM_MAX:
            fail("%s 暂存峰值 %d 字节超过 %d" % (name, st["staging"], MEM_MAX))
        if st.get("bytes", 0) != len(blob):
            fail("%s 已消费字节 %r != %d" % (name, st.get("bytes"), len(blob)))
        if st.get("frames", 0) != got["n"]:
            fail("%s 帧计数与自报不一致" % name)

    # 八、性能：与只读参照比吞吐，且规模放大 10 倍后每字节耗时涨幅不超过 10%
    f8 = b"".join(cases.frame(1, i & 0xFF, 0.5, [0.25] * 255) for i in range(24))
    f80 = b"".join(cases.frame(1, i & 0xFF, 0.5, [0.25] * 255) for i in range(240))
    exp8 = exact(f8)
    parts8 = [f8]
    tb, tn = best_pair(lambda: witness.parse(parts8), lambda: core.parse(parts8))
    got = core.parse(parts8)
    verify(got, exp8, "性能档")
    verify(got, witness.parse(parts8), "性能档")
    ratio = tb / max(tn, 1e-9)
    if ratio < ACCEL:
        fail("吞吐只有只读参照的 %.2f 倍（参照 %.3f ms，当前 %.3f ms）"
             % (ratio, tb * 1e3, tn * 1e3))
    core.parse([f8])
    core.parse([f80])
    ratio, t_small, t_big = per_unit_pair(lambda: core.parse([f8]),
                                          lambda: core.parse([f80]),
                                          len(f8), len(f80))
    if ratio > 1.0 + DROP:
        fail("规模放大 10 倍后每字节耗时从 %.2f ns 涨到 %.2f ns（超过 %.0f%%）"
             % (t_small * 1e9, t_big * 1e9, DROP * 100))

    # 九、稳定性：八线程并发结果与单线程一致
    docs = []
    for case in ("v1", "v2", "v3", "mixed"):
        raw, _ev = cases.stream(case, 41)
        docs.append((raw, exact(raw)))
    errors = []
    barrier = threading.Barrier(8)

    def work(k):
        try:
            barrier.wait()
            for r in range(2):
                raw, exp = docs[(k + r) % len(docs)]
                verify(core.parse(cases.split(raw, "random", seed=k + 1, k=7)), exp,
                       "并发%d" % k)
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
    for raw, exp in docs:
        verify(core.parse(cases.split(raw, "byte")), exp, "并发后复算")

    # 十、工具链
    import bench
    bench.main()
    print("OK framebase")
    sys.exit(0)


if __name__ == "__main__":
    main()
