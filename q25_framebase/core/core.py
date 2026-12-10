
"""帧基线流的流式解析（现象：按网络分片切开后事件时多时少，切点落在头部中间就整段丢事件）。

帧布局见 cases.py 的模块说明：版本字节决定来源编号宽度（1/2/4 字节），随后是来源编号、
载荷长度 u16、载荷 crc32 u32 与载荷；载荷前 8 字节是基线，其后每 8 字节是一个增量，
帧取值 = 基线加全部增量（一次舍入）。
错误码：40001 版本字节不属于 1/2/3、40002 载荷长度超过 2048、40003 帧取值非有限
（以上三类为致命型，终止当前流）；40004 载荷长度小于 8 或减去 8 不是 8 的倍数、
40005 载荷的 crc32 不符（以上两类为跳过型，丢弃该帧后继续）。
同一帧命中多条时按 40001、40002、40004、40005、40003 的顺序取第一条。
输入结束时不足一帧的尾部字节直接丢弃，不报错；三个版本切换时各自的宽度状态复位。

实现要点：
- 严格按“版本字节 -> 宽度 -> u16 长度 -> u32 crc -> 定长载荷”的声明长度推进帧界，
  与逐字节参照同构：任意切分（含空片、逐字节、任意随机切点）都在同一逻辑字节流上
  得到相同的帧边界与五项统计。
- 跨片只保留当前一帧的前缀（bytearray，最长 7+4+2048=2059 字节）；整片内的完整帧
  直接在输入片段的 memoryview 上推进，不复制 4 MB 输入，也不把整片并入暂存。
- 载荷双精度通过 memoryview.cast("d") 零拷贝视图交给 math.fsum 一次性精确蒸馏，
  不物化 256 个 float 的元组，单次调用 traced 峰值保持在 4 KB 以内。
- 跨帧取值之和用 O(1) 记忆的 Neumaier 补偿累加，精度远高于 1e-12 的验收容差。
- parse 的全部解析状态都是调用内局部变量，多线程并发调用互不共享（模块级 _STATS
  仅为可观测计数器，不参与解析结果）。
"""

import array
import math
import struct
import sys
import zlib

_STATS = {"bytes": 0, "staging": 0, "frames": 0}

# 版本字节 -> 来源编号宽度。版本 0 取到 0，版本 >=4 走表外分支得到 0；
# 宽度为 0 即 40001（与只读参照的 _W=(0,1,2,4) 同构）。
_WIDTH = (0, 1, 2, 4)
_MAX_PAYLOAD = 2048
_ERR_BAD_VERSION = 40001
_ERR_TOO_LONG = 40002
_ERR_NON_FINITE = 40003
_ERR_BAD_LENGTH = 40004
_ERR_BAD_CRC = 40005


def reset_stats():
    _STATS["bytes"] = 0
    _STATS["staging"] = 0
    _STATS["frames"] = 0


def stats():
    """返回本模块计数器：已消费字节数、暂存区峰值字节数、已提交帧数。"""
    return dict(_STATS)


def _frame_value_scalar(view, payload_off, plen):
    """与只读参照同构的标量 Neumaier 求和（病态数值兜底路径）。

    逐个解码 8 字节小端 double：先按 40003 判定非有限输入，再做补偿累加，
    最后判定帧取值。O(1) 额外暂存，不物化浮点元组。
    """
    count = plen // 8
    acc = 0.0
    comp = 0.0
    for i in range(count):
        x = struct.unpack_from("<d", view, payload_off + i * 8)[0]
        if x != x or x == math.inf or x == -math.inf:
            raise ValueError(_ERR_NON_FINITE)
        t = acc + x
        if abs(acc) >= abs(x):
            comp += (acc - t) + x
        else:
            comp += (x - t) + acc
        acc = t
    value = acc + comp
    if value != value or value == math.inf or value == -math.inf:
        raise ValueError(_ERR_NON_FINITE)
    return value


def _frame_value(view, payload_off, plen):
    """求一帧载荷的取值：基线 + 全部增量（对解码出的 double 做一次舍入）。

    view 为覆盖整帧的 memoryview；payload_off 为载荷起点，plen 为载荷字节数
    （调用方已保证 plen >= 8 且为 8 的倍数）。常规数值用 memoryview.cast('d')
    零拷贝把载荷视作 double 序列，交给 math.fsum 的 C 级精确蒸馏：不复制载荷、
    不物化 256 个 Python float 元组，单帧额外暂存仅一个 cast 视图。遇到本构建
    fsum 对溢出/±Inf 直接抛错的病态输入时，退回与参照同构的标量补偿路径，
    统一以 ValueError(40003) 表达非有限帧取值。
    """
    segment = view[payload_off:payload_off + plen]
    try:
        if sys.byteorder == "little":
            # 线路格式固定小端；验收环境 x86_64 Linux 即小端，cast 零拷贝。
            value = math.fsum(segment.cast("d"))
        else:  # 大端环境的可移植兜底：复制为 array 后翻转字节序再蒸馏。
            doubles = array.array("d")
            doubles.frombytes(segment)
            doubles.byteswap()
            value = math.fsum(doubles)
    except (ValueError, OverflowError):
        return _frame_value_scalar(view, payload_off, plen)
    if not math.isfinite(value):
        raise ValueError(_ERR_NON_FINITE)
    return value


def parse(chunks):
    """chunks: 可迭代的字节片段（任意切分，每片可为空）。

    返回 {"n", "skipped", "by_ver", "crc_xor", "value_sum"}：已提交帧数、
    跳过帧数、三个版本各自的帧数、已提交帧校验和的异或、已提交帧取值之和。
    """
    n = 0
    skipped = 0
    c1 = c2 = c3 = 0
    digest = 0
    total = 0.0
    compensation = 0.0  # 跨帧 Neumaier 补偿项（O(1) 暂存）
    consumed = 0
    staging_peak = 0

    # 跨片段拼接中的“当前一帧”前缀；帧完整即处理并 clear，绝不保留第二帧。
    stage = bytearray()

    def commit_frame(view, off, w, plen):
        """处理一个边界已完整的帧；按 40004 -> 40005 -> 40003 的顺序判定。"""
        nonlocal n, skipped, c1, c2, c3, digest, total, compensation

        # 40004：载荷长度形态异常（<8，或减去 8 不是 8 的倍数）。
        if plen < 8 or (plen - 8) % 8 != 0:
            skipped += 1
            return

        # 载荷 crc32 字段为 u32 小端，位于版本(1)+来源宽度(w) 之后的 4 字节。
        crc_off = off + 3 + w
        crc = (view[crc_off]
               | (view[crc_off + 1] << 8)
               | (view[crc_off + 2] << 16)
               | (view[crc_off + 3] << 24))
        payload_off = off + 7 + w
        payload_end = off + 7 + w + plen

        # 40005：校验和不符（先于数值判定，坏 crc 帧一律跳过）。
        if zlib.crc32(view[payload_off:payload_end]) != crc:
            skipped += 1
            return

        # 40003：帧取值非有限（fsum 结果为 NaN/±Inf 即说明载荷含非有限值或求和溢出）。
        value = _frame_value(view, payload_off, plen)

        n += 1
        digest ^= crc
        if w == 1:
            c1 += 1
        elif w == 2:
            c2 += 1
        else:
            c3 += 1

        # Neumaier 补偿累加：与高精度 fsum 总和的偏差保持在机器精度量级。
        t = total + value
        if abs(total) >= abs(value):
            compensation += (total - t) + value
        else:
            compensation += (value - t) + total
        total = t

    for chunk in chunks:
        consumed += len(chunk)
        mv = chunk if isinstance(chunk, memoryview) else memoryview(chunk)
        p = 0
        length = len(mv)

        # 1) 上一片遗留的当前帧前缀：用本片开头补齐到头部可解析 / 整帧完整。
        if stage:
            if len(stage) < 8:
                take = min(8 - len(stage), length)
                if take:
                    stage.extend(mv[0:take])
                    p = take

            if len(stage) >= 8:
                v = stage[0]
                w = _WIDTH[v] if v < 4 else 0
                if w == 0:
                    raise ValueError(_ERR_BAD_VERSION)
                plen = stage[1 + w] | (stage[2 + w] << 8)
                if plen > _MAX_PAYLOAD:
                    raise ValueError(_ERR_TOO_LONG)
                need = 7 + w + plen

                while len(stage) < need and p < length:
                    take = min(need - len(stage), length - p)
                    stage.extend(mv[p:p + take])
                    p += take

                if len(stage) == need:
                    commit_frame(memoryview(stage), 0, w, plen)
                    stage.clear()
                else:
                    # 本片耗尽而当前帧仍不完整：保留前缀，等下一片继续。
                    if len(stage) > staging_peak:
                        staging_peak = len(stage)
                    continue
            else:
                # 连 8 字节头部都未凑齐且本片已全部并入：继续等下一片。
                if len(stage) > staging_peak:
                    staging_peak = len(stage)
                continue

        # 2) 暂存已空：在当前片段上按声明帧长直接推进（整块喂入时的快路径）。
        while p + 8 <= length:
            v = mv[p]
            w = _WIDTH[v] if v < 4 else 0
            if w == 0:
                raise ValueError(_ERR_BAD_VERSION)
            plen = mv[p + 1 + w] | (mv[p + 2 + w] << 8)
            if plen > _MAX_PAYLOAD:
                raise ValueError(_ERR_TOO_LONG)
            need = 7 + w + plen

            if p + need > length:
                # 帧尾跨片：把本片剩余字节（即当前帧前缀）收入唯一暂存。
                stage.extend(mv[p:length])
                if len(stage) > staging_peak:
                    staging_peak = len(stage)
                p = length
                break

            commit_frame(mv, p, w, plen)
            p += need

        # 3) 本片末尾不足 8 字节的残头：静默带入下一片，流末仍不足则丢弃。
        if p < length:
            stage.extend(mv[p:length])
            if len(stage) > staging_peak:
                staging_peak = len(stage)

    # 输入结束：stage 中不足一帧的尾部残帧按约定静默丢弃。
    # 立即释放唯一暂存，避免它与返回字典同时存活而抬高 traced 峰值。
    stage = None
    value_sum = total + compensation
    # 与只读参照一致：跨帧总和若溢出/抵消为非有限，按 40003 致命终止。
    if not math.isfinite(value_sum):
        raise ValueError(_ERR_NON_FINITE)

    _STATS["bytes"] += consumed
    _STATS["frames"] += n
    if staging_peak > _STATS["staging"]:
        _STATS["staging"] = staging_peak

    return {
        "n": n,
        "skipped": skipped,
        "by_ver": [c1, c2, c3],
        "crc_xor": digest & 0xFFFFFFFF,
        "value_sum": value_sum,
    }
