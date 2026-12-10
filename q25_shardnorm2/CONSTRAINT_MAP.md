# 约束核对表：q25_shardnorm2

每条约束都必须能追到代码位置、对应测试与一次运行输出；缺任一项即视为该约束未完成。
**改动检查脚本或测试即视为对应约束未完成（改检查脚本 = 约束未完成）。**

本次交付只新增/修改了以下文件，未改动 `check.py`、`cases.py`、`bench.py`、`witness.py`：

- `core/core.py`：实现 `merge` / `reset_stats` / `stats`（唯一交付组件，仅用标准库）。
- `constraint_evidence.py`：新增的只读逐项证据脚本（复用 `check.py` 的测量口径，不参与验收）。
- `check_run.log`、`evidence_run.log`：两条命令的原始输出存档。

复现命令（本机 Python 3.12.16，Linux x86_64 小端）：

```bash
cd q25_shardnorm2
python check.py                 # 官方验收，末行必须为 OK shardnorm2，退出码 0
python bench.py                 # 指标原始输出
python constraint_evidence.py  # 下表 C1..C7 的逐项证据行
```

| # | 约束 | 代码位置 | 对应测试 | 运行输出（命令 + 原始行） |
|---|---|---|---|---|
| C1 | 同一批取值按五种分片粒度重切与分片顺序打乱后六项输出逐项一致 | 两遍流式合并 `core/core.py:163-205`；总和全局精确蒸馏 `core/core.py:178`（`math.fsum` 消费跨全部分片的生成器）；偏差平方和以报告均值为中心二次蒸馏 `core/core.py:197`；归一化流 `core/core.py:65-131` 与平方偏差流 `core/core.py:135-160` 用同一浮点表达式重算；去重位图 `core/core.py:94-98,142-146`。`math.fsum` 对同一组浮点取值给出与次序无关的正确舍入和，故切分/乱序不改变六项 | `check.py:183-205`（五种 `regroup` 定义在 `check.py:145-170`；重切比对 `check.py:189-192`；1e16 跨片抵消 `check.py:194-198`；`scaled` 乱序 `check.py:199-205`）；双参照比对 `check.py:140-142` | `python constraint_evidence.py` 原始行：`C1 regroup600 bitwise-equal-to-one: [('one', True), ('pairs', True), ('pervalue', True), ('random', True), ('skipempty', True)]`；`C1 bleed192 bitwise-equal-to-one: [('one', True), ('pairs', True), ('pervalue', True), ('random', True), ('skipempty', True)]`；`C1 shuffle-scaled dict-equal: True`（六项字典与单块结果逐位相等）。`python check.py` 全程无 `FAIL`，末行 `OK shardnorm2`，退出码 0 |
| C2 | 整段重放两轮时重复编号被跳过，其余五项与首轮一致 | 首次编号写入 4096 位位图、重复仅累加 `skipped` 并 `continue` 丢弃整分片：`core/core.py:94-98`；第二遍使用同一首次规则 `core/core.py:142-146`；数值只来自首次计入的分片 | `check.py:206-213`（`replay = list(base)+list(base)`，断言 `skipped == len(base)` 且五项等于 `exp0`）；另见 `cases.py:54-57` replay 语料与 `check.py:175-178` | `python constraint_evidence.py` 原始行：`C2 replay2x: n=4096 base_n=4096 skipped=8 expect_skipped=8 numeric_equal=True`。`python check.py` 退出码 0（若跳过数不符会在 `check.py:213` 打印 `FAIL 整段重放跳过数 ...` 并退出 1） |
| C3 | 1e15 偏移、1e±150 尺度、1e16 近抵消与次正规取值下相对误差 ≤1e-12 | 每值严格按 `(v-off)/sc` 浮点式归一化（恒等路径保留原位模式 `core/core.py:104-119`）；总和/平方和用 `math.fsum` 部分和蒸馏，避免 1e15 偏移下顺序累加吞掉小量；输出容差口径同 `check.py:131-137`（`REL=1e-12`，`check.py:13`） | 公开精度段 `check.py:215-218`（offset/cancel/subnormal/wide，seed 9）；功能段同四例 seed 7 在 `check.py:175-178`；与高精度有理参照 `witness.merge`（Fraction 精确归一化/合成）逐项比对 `check.py:142` | `python constraint_evidence.py` 原始行：`C3 pathological max rel diff vs witness = 1.724e-16 (limit 1e-12)`；加码全量微分（11 类语料 × 5 种子 + 三组重切 × 三种子 + 3 组病态组合，共 88 次调用）原始行：`C3-broad calls=88 worst_rel_vs_exact={'total': '0.0e+00', 'mean': '0.0e+00', 'ss': '0.0e+00', 'max_abs': '0.0e+00'} worst_rel_vs_witness={'total': '1.4e-16', 'mean': '1.8e-16', 'ss': '1.7e-16', 'max_abs': '0.0e+00'} mismatches=0`（即对 `check.exact` 六项逐位一致，对高精度 witness 最大相对差 1.8e-16）。`check_run.log` 中 `case=offset ... total=1048064 mean=511.75 ss=178956928 maxabs=1023.5`、`case=cancel ... total=6 mean=0.59999999999999998 ss=6.0000000000000007e+32 maxabs=10000000000000000` |
| C4 | 4 KB / 1 MB / 4 MB 三档新增内存峰值 ≤4 KB，工作缓冲新增分配 0 次 | 无取值列表/数组等随规模增长的工作缓冲：去重仅一个整数位图（`core/core.py:72,95`），累加状态为标量 + 一个 3 元素状态列表（`core/core.py:176`），`math.fsum` 内部部分和为定长少数 double；`stats()["alloc"]` 恒为 0（`core/core.py:57-61`，计数器 `core/core.py:46`） | 资源段 `check.py:260-269`：`peak_of`（`check.py:74-80`，`tracemalloc` reset_peak 后测单次调用）断言 `peak > MEM_MAX(=4096)` 即失败（`check.py:14,266-267`），并断言 `st["alloc"] == 0`（`check.py:268-269`） | `python constraint_evidence.py` 原始行（与 `check.peak_of` 同法）：`C4 4KB  input=4096 B peak_new=948 B limit=4096 alloc=0`；`C4 1MB  input=1048576 B peak_new=1232 B limit=4096 alloc=0`；`C4 4MB  input=4194304 B peak_new=1468 B limit=4096 alloc=0`（历次测量 1440–1468 B）。`python check.py` 资源段无 `FAIL`、退出码 0；`python bench.py` 每行均含 `alloc=0` |
| C5 | 吞吐 ≥ 只读参照的 20 倍，规模放大 10 倍后每取值耗时涨幅 ≤10% | 单遍紧循环 + C 层 `math.fsum` 蒸馏，每值仅一次归一化与少量比较；两遍扫描均为顺序 `memoryview.cast("d")` 迭代，无 Python 层装箱列表；全部标准库 | 性能段 `check.py:271-289`：`best_pair` 交错 3 次取最小值（`check.py:24-43`），`ratio=tb/tn < ACCEL(=20.0)` 即失败（`check.py:15,276-279`）；`per_unit_pair` 15 轮逐轮比值取中位数（`check.py:46-71`），`ratio > 1+DROP(=0.10)` 即失败（`check.py:16,284-289`）；语料 `cases.py:75-79`（bulk 32×512、small 32 片、big 320 片=10 倍） | `python constraint_evidence.py` 原始行（同口径 reps=3/15，最近一次存档）：`C5 bulk: witness=56.58 ms core=1.559 ms accel=36.30x limit=20 core_rate=10511916/s`；`C5 scale10x per-value small=95.6 ns big=100.7 ns ratio=1.0505 limit=1.10`。多次独立采样加速 35.8–37.8×、缩放比中位数 1.010–1.065；8 个 CPU 燃烧进程争抢下 `python check.py` 仍退出码 0。`check_run.log` 末段：`bulk shards=32 values=16384 values_per_s=10969536` / `done` / `OK shardnorm2` |
| C6 | 八线程并发结果与单线程逐项一致 | `merge` 只写局部变量与生成器帧；模块级可变状态仅有 `_STATS` 计数器（`core/core.py:46`，`merge` 中 `calls += 1` 为 GIL 下单个字典计数），无共享工作缓冲/缓存；位图与流均为调用内局部对象，`math.fsum`/`memoryview` 可重入 | 稳定性段 `check.py:291-318`：`Barrier(8)`（`check.py:297`），8 线程各跑 2 轮、4 份语料轮转并 `verify` 双参照（`check.py:299-308`），任一线程失败即 `fail("并发不一致")`（`check.py:315-316`），主线程复算（`check.py:317-318`） | `python constraint_evidence.py` 原始行：`C6 8 threads x2 rounds: elapsed=6.8 ms errors=0`（加码实验：8 线程 × 每线程 4 轮、含多线程共享同一 `shards` 输入，`errors=0`）。`python check.py` 并发段无 `FAIL`、退出码 0 |
| C7 | 错误编号精确匹配，跳过型继续、致命型终止后入口仍可用 | 八类唯一编号常量 `core/core.py:31-42`；40002 最先判定 `core/core.py:171-173`；分片内按 40001 `core/core.py:79-81` → 40003 `core/core.py:83-87`（判定式与 `witness.merge` 字节码一致）→ 40004 `core/core.py:89-92` → 40005 跳过 `core/core.py:94-98` → 40006 原始取值非有限 `core/core.py:110-114,119-122` 的顺序；40007 由 fsum `OverflowError` 转换（`core/core.py:177-181,196-200`）与聚合有限性检查（`core/core.py:185-186,202-203`）触发；所有异常均为 `ValueError(唯一码)`，无模块级污染，坏调用后可正常复算 | 边界段 `check.py:220-258`：16 条畸形用例与期望码表 `check.py:223-240`；精确匹配 `e.args[0] != code` 即失败、其他异常类型即失败（`check.py:241-249`）；跳过型 `skipcase` 断言 `n==2 skipped==1 total==6`（`check.py:250-257`）；坏输入后 `both(good, "坏输入之后复算")`（`check.py:258`） | `python constraint_evidence.py` 原始行：`C7 all 16 malformed cases raise exact codes: True`；`C7 skip-type: n=2 skipped=1 total=6.0 expect n=2 skipped=1 total=6`；`C7 post-fatal recompute ok: n=4096`。边界补充实测：8192 个空分片 `n=0 skipped=8191` 正常返回，8193 个抛 `ValueError(40002)`；优先级组合（坏编号+坏尺度、坏尺度+坏字节、坏字节+重复、重复分片内含 NaN）分别取 40001/40003/40004/跳过。证据脚本另打印：`C7-over witness: ValueError(40007)` / `C7-over core: ValueError(40007)`（`cases.over` 极限语料与高精度参照同码）、`C7 generator-input skipcase: n=2 skipped=1 total=6.0`、`C7 generator-8193: ValueError(40002)`（无 len 的生成器入参同样受 40002 封顶保护）。`python check.py` 退出码 0 |

## 约定

- 只允许使用 Python 标准库；不允许引入第三方依赖。实现仅 `import math`（`core/core.py:27`）。
- 验收命令：`cd q25_shardnorm2 && python check.py`（桩必须失败、参考实现必须通过）。
  - 交付前桩行为：未实现时 `core.merge` 抛 `NotImplementedError`，`python check.py` 以 traceback 失败（符合“桩必须失败”）。
  - 交付后多次运行 `python check.py`（含连续 6 次重复与 1 次 8 进程 CPU 争抢）均退出码 0、无 `FAIL`，末行 `OK shardnorm2`；最近一次原始存档见 `check_run.log`。
- 指标只认 `check.py` 与 `bench.py` 打印的原始输出，不接受口头结论；`constraint_evidence.py` 仅把同一口径的逐项数值显式打印出来供本表追溯。
- 最近一次 `python check.py` 原始输出（其第八节调用 `bench.main()`，故含 bench 行；数值字段各次运行逐位不变，`ms`/`values_per_s` 随机器抖动；完整存档 `check_run.log`）：

```text
case=uniform shards=8 values=4096 skipped=0 alloc=0 ms=0.373 total=42.022894187904157 mean=0.010259495651343788 ss=4129.19365100102 maxabs=3.5088293538187449
case=offset shards=8 values=2048 skipped=0 alloc=0 ms=0.188 total=1048064 mean=511.75 ss=178956928 maxabs=1023.5
case=scaled shards=8 values=4096 skipped=0 alloc=0 ms=0.480 total=-263.48864036906087 mean=-0.064328281340102753 ss=45776.308925201549 maxabs=24.355952884759382
case=wide shards=4 values=1024 skipped=0 alloc=0 ms=0.133 total=19.829538742778091 mean=0.019364783928494229 ss=338.45693753544714 maxabs=0.99977403130523845
case=cancel shards=3 values=10 skipped=0 alloc=0 ms=0.005 total=6 mean=0.59999999999999998 ss=6.0000000000000007e+32 maxabs=10000000000000000
case=ragged shards=8 values=4683 skipped=0 alloc=0 ms=0.394 total=-95.522176446300122 mean=-0.020397646048750828 ss=13916.037144296204 maxabs=2.9999312655231689
bulk shards=32 values=16384 values_per_s=10969536
done
OK shardnorm2
```

## 组件用法

```python
import sys
sys.path.insert(0, "/path/to/q25_shardnorm2")
import core

shards = [
    (0, 0.0, 1.0, __import__("array").array("d", [1.0, 2.0, 3.0]).tobytes()),
    (1, 1e15, 2.0, <bytes: 8 的倍数个小端 float64>),
]
report = core.merge(shards)
# {"n": int, "skipped": int, "total": float, "mean": float, "ss": float, "max_abs": float}
core.reset_stats(); core.stats()  # {"calls": n, "alloc": 0}
```

致命畸形输入统一 `raise ValueError(40001|40002|40003|40004|40006|40007)`；
编号重复（40005）不抛出，按跳过计数后继续。
