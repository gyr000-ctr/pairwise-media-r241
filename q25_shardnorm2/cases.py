
"""分片构造（按种子生成；验收侧另有未公开的畸形与重放构造）。

一个分片是 (编号, 偏移, 尺度, 取值字节串)：取值字节串每 8 字节为一个本机小端双精度，
允许零字节；编号取 0..4095；尺度为正有限双精度，偏移为有限双精度。
分片内每个取值先减去偏移再除以尺度，得到归一化取值。
"""
import array
import os
import random

IDS = 4096
MAXSH = 8192
PUBLIC = ("uniform", "offset", "scaled", "wide", "subnormal", "cancel",
          "single", "many", "ragged", "replay", "over", "bulk", "big", "empty")

if os.sys.byteorder != "little":
    raise RuntimeError("本机不是小端")


def shard(sid, values, offset=0.0, scale=1.0):
    return (sid, float(offset), float(scale), array.array("d", values).tobytes())


def shards(case="uniform", seed=7, count=None):
    """返回 (分片列表, 取值个数)。"""
    rnd = random.Random(seed)
    if case == "empty":
        return [], 0
    if case == "single":
        return [shard(7, [3.5])], 1
    if case == "cancel":
        return [shard(0, [1e16, 1.0, -1e16]),
                shard(1, [3.0, 1e16, -1e16, 1e-16]),
                shard(2, [1e16, -1e16, 2.0])], 10
    if case == "offset":
        out = []
        for k in range(8):
            out.append(shard(k, [1e15 + (k * 256 + j) * 0.5 for j in range(256)],
                             offset=1e15, scale=1.0))
        return out, 8 * 256
    if case == "subnormal":
        return [shard(0, [5e-324 * k for k in (1, 3, 7)], scale=5e-324),
                shard(1, [-5e-324 * k for k in (1, 2, 5, 9)], scale=5e-324)], 7
    if case == "wide":
        out = []
        for k in range(4):
            out.append(shard(k, [rnd.uniform(-1.0, 1.0) * 1e150 for _ in range(256)],
                             scale=1e150))
        return out, 4 * 256
    if case == "over":
        return [shard(0, [1e308, 1e308, -1e308, 7.5]),
                shard(1, [1e308, -1e308])], 6
    if case == "replay":
        base = [shard(k, [rnd.uniform(-2.0, 2.0) for _ in range(9)])
                for k in range(12)]
        return list(base) + list(base), 24 * 9
    if case == "scaled":
        scales = (1.0, 0.5, 2.0, 0.25, 4.0, 0.125, 1.5, 0.75)
        out = [shard(k, [rnd.gauss(0.0, 1.0) for _ in range(512)], scale=scales[k])
               for k in range(8)]
        return out, 8 * 512
    if case == "uniform":
        out = [shard(k, [rnd.gauss(0.0, 1.0) for _ in range(512)]) for k in range(8)]
        return out, 8 * 512
    if case == "many":
        size = 512
        out = [shard(k, [rnd.gauss(0.0, 1.0) for _ in range(8)]) for k in range(size)]
        return out, size * 8
    if case == "ragged":
        sizes = (0, 1, 7, 64, 0, 513, 2, 4096)
        out = [shard(k, [rnd.uniform(-3.0, 3.0) for _ in range(size)])
               for k, size in enumerate(sizes)]
        return out, sum(sizes)
    if case in ("bulk", "big"):
        size = count or (32 if case == "bulk" else 320)
        out = [shard(k % IDS, [rnd.gauss(0.0, 1.0) for _ in range(512)])
               for k in range(size)]
        return out, size * 512
    raise ValueError(case)


def gen_shards(nshards, seed=5):
    """一次性产出（大档位用，避免一次铺满内存）。"""
    rnd = random.Random(seed)
    for k in range(nshards):
        yield shard(k % IDS, [rnd.gauss(0.0, 1.0) for _ in range(512)])
