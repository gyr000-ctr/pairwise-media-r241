
"""台阶直方图增量流构造（按种子生成；验收侧另有未公开的畸形与重放构造）。

一条增量是 (批编号, 台阶索引, 权重)：批编号只增不减；台阶索引取 0..1023；
权重取 0..65535 的整数，0 表示该条被跳过。台阶取值 = 基数 × 台阶索引。
"""
import random

STEPS = 1024
BATCHES = 4096
PUBLIC = ("uniform", "bimodal", "heavy", "single", "steps", "sparse",
          "boundary", "bulk", "big", "empty")


def events(case="uniform", seed=7, count=None):
    """返回增量列表。"""
    rnd = random.Random(seed)
    if case == "empty":
        return []
    if case == "single":
        return [(b, 512, 3) for b in range(40)]
    if case == "steps":
        return [(0, i, 1) for i in range(STEPS)]
    if case == "bimodal":
        out = []
        for b in range(16):
            for _ in range(64):
                i = rnd.randint(180, 220) if rnd.random() < 0.5 else rnd.randint(780, 820)
                out.append((b, i, rnd.randint(1, 4)))
        return out
    if case == "heavy":
        out = []
        for b in range(8):
            for _ in range(32):
                out.append((b, rnd.randint(0, STEPS - 1),
                            rnd.choice((1, 2, 65535, 60000, 3))))
        return out
    if case == "boundary":
        out = []
        for b in range(4):
            out.append((b, 100, 250))
            out.append((b, 200, 250))
            out.append((b, 300, 250))
            out.append((b, 400, 250))
        return out
    if case == "sparse":
        out = []
        for b in range(512):
            out.append((b, rnd.randint(0, STEPS - 1), rnd.randint(1, 3)))
        return out
    if case == "uniform":
        out = []
        for b in range(16):
            for _ in range(64):
                out.append((b, rnd.randint(0, STEPS - 1), rnd.randint(1, 8)))
        return out
    if case in ("bulk", "big"):
        size = count or (1024 if case == "bulk" else 10240)
        out = []
        for k in range(size):
            out.append((k // 64, rnd.randint(0, STEPS - 1), rnd.randint(1, 8)))
        return out
    raise ValueError(case)


def gen_events(count, seed=5):
    """一次性产出（大档位用，避免一次铺满内存）。"""
    rnd = random.Random(seed)
    for k in range(count):
        yield (k // 64, rnd.randint(0, STEPS - 1), rnd.randint(1, 8))
