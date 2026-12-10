
"""帧基线流构造（按种子生成；验收侧另有未公开的畸形与截断构造）。

帧布局：版本字节 v 属于 {1,2,3}；随后是来源编号，宽度按版本取 1/2/4 字节小端；
随后载荷长度 u16 小端；随后载荷的 crc32（u32 小端）；最后是载荷。
载荷前 8 字节是基线双精度取值，其后每 8 字节是一个增量；帧取值 = 基线加全部增量。
"""
import random
import struct
import zlib

WIDTH = {1: 1, 2: 2, 3: 4}
MAXPAY = 2048
PUBLIC = ("v1", "v2", "v3", "mixed", "deltas", "numeric", "tiny",
          "bulk", "huge", "empty")


def frame(ver, src=0, base=0.0, deltas=(), crc=None, plen=None):
    """按布局拼一帧；crc / plen 给定时覆盖真实值（用于畸形构造）。"""
    w = WIDTH[ver]
    body = struct.pack("<%dd" % (len(deltas) + 1), float(base),
                       *[float(d) for d in deltas])
    c = (zlib.crc32(body) & 0xFFFFFFFF) if crc is None else crc
    ln = len(body) if plen is None else plen
    return (bytes([ver]) + int(src).to_bytes(w, "little")
            + struct.pack("<H", ln) + struct.pack("<I", c) + body)


def stream(case="mixed", seed=7):
    """返回 (字节串, 帧取值列表)。"""
    rnd = random.Random(seed)
    if case == "empty":
        return b"", []
    parts = []
    vals = []

    def add(ver, src, base, deltas):
        parts.append(frame(ver, src, base, deltas))
        vals.append(float(base))

    if case == "tiny":
        add(1, 1, 1.5, [])
        add(2, 2, 2.25, [0.5, -0.25])
        add(3, 3, -4.0, [1.0])
    elif case == "numeric":
        spec = ((1, 1e150, [5e149, -1e150]),
                (2, -1e150, [1.0]),
                (3, 5e-324, [5e-324, -5e-324]),
                (1, 1e16, [-1e16, 1.0, 2.0]),
                (2, 1e-300, [1e-300, 1e-300]),
                (3, 0.0, [1e308, -1e308]),
                (1, -3.5, [1.0, 2.5, -1.0]))
        for i, (ver, base, ds) in enumerate(spec):
            add(ver, i, base, ds)
    elif case in ("v1", "v2", "v3"):
        ver = {"v1": 1, "v2": 2, "v3": 3}[case]
        for i in range(36):
            base = rnd.gauss(0.0, 1.0)
            n = i % 9
            ds = [rnd.gauss(0.0, 0.25) for _ in range(n)]
            add(ver, i & 0xFF, base, ds)
    elif case == "mixed":
        for i in range(36):
            ver = (1, 2, 3, 2)[i % 4]
            base = rnd.uniform(-2.0, 2.0)
            n = (i * 5) % 12
            ds = [rnd.uniform(-0.5, 0.5) for _ in range(n)]
            add(ver, (i * 7 + 3) & 0xFF, base, ds)
    elif case == "deltas":
        for i in range(28):
            ver = (1, 2, 3)[i % 3]
            base = rnd.gauss(0.0, 1.0)
            n = (0, 1, 2, 7, 64, 255)[i % 6]
            ds = [rnd.gauss(0.0, 0.5) for _ in range(n)]
            add(ver, i & 0xFF, base, ds)
    elif case in ("bulk", "huge"):
        count = 128 if case == "bulk" else 1024
        base = 0.25
        ds = [0.5] * 255
        blob = struct.pack("<%dd" % 256, base, *ds)
        c = zlib.crc32(blob) & 0xFFFFFFFF
        one = b"\x01" + b"\x00" + struct.pack("<H", 2048) + struct.pack("<I", c) + blob
        parts.append(one * count)
        vals = [base] * count
    else:
        raise ValueError(case)
    return b"".join(parts), vals


def split(data, mode="whole", seed=7, k=2):
    """把字节串切成片段列表：whole / byte / pairs / random。"""
    n = len(data)
    if mode == "whole":
        return [data]
    if mode == "byte":
        return [data[i:i + 1] for i in range(n)] or [b""]
    if mode == "pairs":
        return [data[i:i + 2] for i in range(0, n, 2)] or [b""]
    if mode == "random":
        rnd = random.Random(seed)
        cuts = sorted(rnd.sample(range(1, n), min(k, max(n - 1, 0)))) if n > 1 else []
        out = []
        prev = 0
        for c in cuts:
            out.append(data[prev:c])
            prev = c
        out.append(data[prev:])
        return out
    raise ValueError(mode)
