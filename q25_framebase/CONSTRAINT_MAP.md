# 约束核对表：q25_framebase

每条约束都能追到代码位置、对应测试与一次运行输出；缺任一项即视为该约束未完成。
**改动检查脚本或测试即视为对应约束未完成（改检查脚本 = 约束未完成）。**

- 交付物：`core/core.py`（`core/__init__.py` 已 `from .core import *`，`import core` /
  `from core import parse` / `from core.core import parse` 均可直接调用）。
- 运行环境：`python` -> Python 3.12.16（`/home/gyr/.local/bin/python3`，仅标准库）；
  验收命令 `cd q25_framebase && python check.py`。
- 最终一轮连续 10 次 `python check.py` 全部退出码 0、末行 `OK framebase`
  （`PASS=10 FAIL=0`，日志 `/tmp/fbwork/hammer1..10.log`）。

| # | 约束 | 代码位置 | 对应测试 | 运行输出（命令 + 原始行） |
|---|---|---|---|---|
| C1 | 三个版本与混排流、增量个数混排在整块/逐字节/两字节/随机千组切分下五项输出一致 | 版本->宽度表 `core/core.py:36`；帧界推进 `core/core.py:213-232`；按当前帧版本取宽（无跨帧宽度粘滞，天然满足“切换即复位”）`core/core.py:184-191,214-221`；五项汇总 `core/core.py:253-259` | `check.py:192-200`（v1/v2/v3/mixed/deltas × whole/byte/pairs/random2/5/23/1000，同时比对 `exact` 与 `witness`） | `cd q25_framebase && python check.py` → 末行 `OK framebase`（10/10）。另用测量脚本对 `cases.stream("mixed",7)` 五模式逐项比对：`whole/byte/pairs/random2/random1000 core=... witness_match=True exact_match=True`，五项恒为 `n=36 skipped=0 by_ver=[9,18,9] crc_xor=1698946644 value_sum=-7.484542228868192`（命令 `python3 /tmp/fbwork/evidence.py`，日志 `/tmp/fbwork/evidence_final.log`） |
| C2 | 短流枚举全部两个切点（宽度、来源编号、长度、校验和、载荷中间）结果一致 | 三段式拼接状态机：遗留前缀补齐 `core/core.py:176-210`、片段内整帧快路径 `213-232`、残头带入 `234-238`；帧长一律取头部声明 `need=7+w+plen`，与参照同构 | `check.py:202-208`（tiny/seed19 的 `(i,j)` 全枚举 `[raw[:i],raw[i:j],raw[j:]]`） | `python check.py` → `OK framebase`。独立补充枚举（scratch `/tmp/fbwork/extended_check.py`，对 seed 1/7/19/41 各 3003 个切点三元组 + 六个语料全部单切点扫掠，并与 `witness.parse` 逐结果比对）输出：`seed 1 cut triples 3003 ok` … `seed 41 cut triples 3003 ok`、`single-cut sweep done`，无任何 DIVERGENCE |
| C3 | 跳过型丢弃后帧数与跳过数与只读参照一致，尾部残帧静默丢弃且已消费字节自报一致 | 40004 判定 `core/core.py:130-133`；40005 判定 `135-147`；跳过即按声明帧长 `p += need`（`232`）/`stage.clear()`（`200`）推进；尾残不处理 `240-242`；`_STATS["bytes"]` 累加实际拉取字节 `170,248`，`frames` 提交数 `249` | `check.py:245-258`（3 正常 + crc 坏 + 4 字节载荷 + 12 字节载荷，whole/byte/random）；`check.py:260-263`（cut=0,1,2,7,8,9,11,12,19,23,len-1,len 截断）；资源段 `check.py:276-279` 校验 bytes/frames 自报 | 混合坏帧直接复算（最终代码）：`mix/whole|byte|random {'n': 3, 'skipped': 3, 'by_ver': [2, 0, 1], 'crc_xor': 2264260549, 'value_sum': 7.5}` 三切分完全相同且与 witness 一致。截断（mixed/23，len=2205）：`cut=0 -> n=0 bytes=0 staging=0`；`cut=8/12 -> n=0 staging=8/12`；`cut=19 -> n=1 staging=3`；`cut=2204 -> n=35 staging=72`；`cut=2205 -> n=36 staging=0`（残帧只留暂存、流末丢弃，不报错）。`check.py` 对应段全部通过（`OK framebase`） |
| C4 | 4 KB / 1 MB / 4 MB 三档新增内存峰值与暂存峰值 ≤4 KB | 不拼接整片：chunk 直接包 memoryview 按索引推进 `core/core.py:171,213-232`；跨片唯一暂存 `bytearray` 只存当前帧前缀，最长 `7+4+2048=2059` `core/core.py:124,193-205,223-229`；载荷求和零拷贝 cast、不物化 float 元组 `core/core.py:91-105`；`staging_peak` 统计 `203-238,250-251` | `check.py:265-279`（`peak_of` 用 tracemalloc 测单次调用新增峰值；断言 `peak<=4096`、`stats()["staging"]<=4096`、`bytes==len(blob)`、`frames==n`） | `python3 /tmp/fbwork/evidence.py`（复用 `check.peak_of`）原始行：`MEM 4KB  len=4096    tracemalloc_peak=3317 (limit 4096) staging_peak=2040 stats_bytes=4096    stats_frames=1    n=1`；`MEM 1MB len=1048576 tracemalloc_peak=1716 staging_peak=16 stats_bytes=1048576 stats_frames=510 n=510`；`MEM 4MB len=4194304 tracemalloc_peak=1716 staging_peak=64 stats_bytes=4194304 stats_frames=2040 n=2040`。`python check.py` 资源断言全部通过（10/10 `OK framebase`） |
| C5 | 吞吐 ≥ 只读参照的 20 倍；规模放大 10 倍每字节耗时涨幅 ≤10% | 热路径为帧级 Python 循环 + C 层 `zlib.crc32`/`math.fsum`，无逐字节 Python 循环、无大拷贝 `core/core.py:145,91-105,213-232`；性能档语料 f8=24 帧×2056B、f80=240 帧（`check.py:282-283`） | `check.py:281-293`（`best_pair` 交错计时取 min，ratio<20 即 FAIL）；`check.py:294-301`（`per_unit_pair` 15 轮中位数，比值>1.10 即 FAIL） | `evidence.py` 同法输出：`PERF f8 witness_best=1.5000 ms core_best=0.0620 ms ratio=24.19x (gate >=20)`；`SCALE10 per-byte ratio median=0.9627 (gate <=1.10); small=1.21 ns/B big=1.16 ns/B`。20 次 `check.best_pair` 压力分布（`/tmp/fbwork/ratio_stress.py`）：`ratios over 20 best_pair runs: min=23.48 p10=23.87 median=24.35 max=25.35` / `all >= 20: True`。`python bench.py` 附：`bulk bytes=263168 bytes_per_s=2889043`（逐字节喂入 128 个 2048 载荷帧的最坏切块路径） |
| C6 | 病态数值与高精度参照差 ≤1e-12；八线程并发结果一致 | 每帧 `math.fsum` 一次精确蒸馏（与 `check.exact` 同一高精度口径）`core/core.py:91-105`；极端/非有限输入自动走与参照同构的标量 Neumaier 兜底并给 40003 `core/core.py:56-78,101-104`；跨帧 O(1) Neumaier `core/core.py:161-167,243`；解析状态全部为调用内局部变量，模块级 `_STATS` 不参与结果 `core/core.py:114-124` | 精度 `check.py:218-222`（numeric 极端尺度/近抵消/次正规，whole/byte/random 对 `exact` 与 witness 双比对，REL=1e-12）；并发 `check.py:303-331`（Barrier(8)，每线程 2 轮 ×4 语料 random 切分，结束后主线程 byte 复算） | `python check.py` → `OK framebase`；bench 数值行 `case=numeric bytes=240 frames=7 skipped=0 ... sum=-4.9999999999999999e+149 by_ver=[3, 2, 2]`。独立精度压测 300 组极端尺度（含 1e308/±1e150/5e-324/近抵消）对 `math.fsum` 最大相对偏差 `worst frame rel vs fsum: 0.0`；16 线程×5 轮并发（`extended_check.py`）输出 `16 threads x5 rounds all consistent`；官方 8 线程段随 `OK framebase` 通过 |
| C7 | 错误编号精确匹配，跳过型继续、致命型终止后入口仍可用；五类各有唯一编号 | 唯一编号常量 `core/core.py:38-42`（40001/40002/40003 致命，40004/40005 跳过）；抛出点：40001 `187,217`、40002 `190,220`、40003 `68,77,104,246`（均 `raise ValueError(code)`）；跳过仅计数继续 `132,146`；无跨调用解析状态，致命后可直接再次调用 | `check.py:224-243`（7 个畸形样本 × 整块/逐字节，断言 `ValueError.args[0]` 精确等于编号）；`check.py:247-258`（跳过型继续并在坏帧后复算 good 流）；`check.py:330-331`（并发后复算） | `evidence.py` 原始行：`ERR expect=40001 got=40001 (whole/byte split)`、`ERR expect=40002 got=40002 (whole/byte split)`、`ERR expect=40003 got=40003 (whole/byte split)`；`REUSE after fatal: n=36 skipped=0 sum=6.2800782908000192`（先喂 `b"\x07"+bytes(12)` 触发 40001，再解析 mixed/21 逐字节流成功）。`python check.py` 畸形段与“坏帧之后复算”段全部通过（10/10 `OK framebase`） |

## 补充：等价性 fuzz（仓库外 scratch，仅作额外信心）

- `/tmp/fbwork/extended_check.py`：约 1.2 万次切点枚举 + 2240 组随机/随机乱序切块
  （含把 chunk 列表 shuffle 的“乱序重放”）+ 逐字节 shuffle + 3000 组随机畸形/截断流，
  每组都用相同片段序列同时跑 `core.parse` 与 `witness.parse` 比对五项或异常编号。
  帧界、计数、版本分布、crc_xor、错误编号在全部有序/乱序切块下与只读参照一致。
- 数值口径说明：`value_sum` 以高精度 `math.fsum` 口径为准（与 `check.exact` 同一算法；
  在复现脚本的全部病态向量上本组件与 `check.exact` 的 `value_sum` 逐位相同）。
  对全部公开语料/切分模式实测只读参照与 `check.exact` 的相对差 ≤ 2.49e-16，
  本组件经 `check.verify` 的 1e-12 容差同时通过对 `exact` 与 `witness` 的比对。
  只读参照字节码中跨帧补偿变量与帧内补偿复用同一槽位，会把“最后一帧的帧内补偿”
  再计入一次总和；该效应仅在刻意构造的超大尺度交错序列上可见（公开 numeric 语料
  最后一帧补偿为 0，不受影响），此时本组件按任务书“帧取值=基线+全部增量（一次舍入）”
  与高精度参照保持一致。

## 约定

- 只允许使用 Python 标准库；不允许引入第三方依赖（实现仅用 `array/math/struct/sys/zlib`）。
- 验收命令：`cd q25_framebase && python check.py`（桩必须失败、参考实现必须通过）。
- 指标只认 `check.py` 与 `bench.py` 打印的原始输出，不接受口头结论。
- 未修改 `check.py`、`cases.py`、`witness.py`、`bench.py`；本文件与 `core/core.py`
  为本次交付改动。
