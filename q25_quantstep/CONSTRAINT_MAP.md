# 约束核对表：q25_quantstep

每条约束都必须能追到代码位置、对应测试与一次运行输出；缺任一项即视为该约束未完成。
**改动检查脚本或测试即视为对应约束未完成（改检查脚本 = 约束未完成）。**

实现全部落在 `core/core.py`（唯一改动文件；`check.py`、`cases.py`、`bench.py`、`witness.py` 未改，
`git diff --stat` 仅显示 `core/core.py`）。验收命令：`cd q25_quantstep && python check.py`，
末次运行结论行：`OK quantstep`。

| # | 约束 | 代码位置 | 对应测试 | 运行输出（命令 + 原始行） |
|---|---|---|---|---|
| C1 | 同一份增量按批内任意次序并入、按权重拆条后十项输出逐项一致 | `core/core.py:73-102`（按台阶索引累加，与到达次序无关）、`:98-101`（同槽累加，拆条等价）、`:65`（模块级锁串行化共享表） | `check.py` 第二节「批内重排 1/2/3」「按权重拆条」「混入零权重」；另加 2670 组跨种子/跨基数与 `witness` 逐位差分 | `python check.py` → `OK quantstep`；差分脚本 → `exact-equality comparisons: 2670 mismatches: NONE — bit-identical to witness` |
| C2 | 分位阶梯单调不减，阶梯总变差等于相邻分位差的绝对值之和 | `core/core.py:111-137`（五分位一次正向扫描，`stage` 单调推进、`pos` 只增，天然非减）、`:139-140`（`step_total` 即四个相邻差绝对值之和） | `check.py` 第二节「分位阶梯不单调」「阶梯总变差与相邻分位差不符」断言 | `python check.py` 未触发 `fail("分位阶梯不单调…")`/`fail("阶梯总变差…")`，结尾 `OK quantstep`；`bench.py` 各行 `step=` 与 q 值自洽 |
| C3 | 基数取 1e150 / 5e-324 / 2 的 150 次幂 / 1e-300 时相对误差 ≤1e-12 且整体按基数缩放 | `core/core.py:60-61`（基数校验）、`:122-135`（分位 `base*pos` 单次舍入）、`:143`（`mean` 走 `Fraction` 精确有理、仅末尾一次 `float()` 舍入，与高精度参照同构） | `check.py` 第三节四档基数 `both()`（同时比 `exact` 整数重算与 `witness` 高精度）+ 2^150 整体缩放断言 | `python check.py` → `OK quantstep`；差分实测 `max relative deviation vs witness` 对 0.7 等难基数也仅 2.14e-16，且启用 Fraction 后 2670 组逐位相等（含全部四档极端基数） |
| C4 | 4 KB / 1 MB / 4 MB 三档新增内存峰值 ≤4 KB，统计表新增分配 0 次 | `core/core.py:36-37`（导入期一次性预分配 `array('i')` 1024 槽权重表与 `array('H')` 划痕表，C 数组槽位原地写入、不产生 Python 整数对象）、`:40`（`_STATS["alloc"]` 恒为 0，热路径无任何表分配）、`:148-151`（划痕复位） | `check.py` 第五节对 1024/16384/65536 三档 `peak_of` + `core.stats()["alloc"]` 断言 | `python check.py` 第五节通过（无 `…超过 4096`/`统计表被新增分配` fail）；独立实测三档 `peak=2172/888/752 B  alloc=0`，均 ≤4096 B |
| C5 | 吞吐 ≥ 只读参照的 20 倍，规模放大 10 倍每条耗时上升 ≤10% | `core/core.py` 整体 O(n+1024)：直方图累加 `:101`、单趟分位扫描 `:120-137`；参照 witness 为 O(n²) 有序表插入。热路径局部变量绑定、无容器增长 | `check.py` 第六节 `best_pair`（与 witness 交错 best-of-3，要求 ratio≥20）与 `per_unit_pair`（1024→10240，要求每单位耗时比 ≤1.10） | `python check.py` → `OK quantstep`；独立实测 `speedup=60.0x witness=12.078ms core=0.201ms`；`10x per-event ratio=0.6559 (limit 1.10) small=190.3ns big=124.8ns`（规模变大每条反而更快）；`bench.py` 行 `bulk events=1024 events_per_s≈5.4e6` |
| C6 | 零权重条目按跳过型丢弃并计数；八线程并发结果一致 | `core/core.py:91-93`（`w==0` 仅 `skipped+=1` 后 `continue`，不进表不计权重）、`:65` `_LOCK` + `:148-151` 每次调用后脏槽清零，并发共用同一预分配表仍互不污染 | `check.py` 第四节 `skipcase` 断言、第七节 8 线程 `threading.Barrier(8)` 并发比对与并发后复算 | `python check.py` 跳过型与并发小节均通过、结尾 `OK quantstep`；独立并发脚本 `concurrency errors: none`、`hist all-zero after concurrency: True` |
| C7 | 错误编号精确匹配，跳过型继续、致命型终止后入口仍可用 | `core/core.py:60-61` 40006（基数先验）、`:79-80` 40001、`:85-86` 40005、`:88-89` 40002、`:91-93` 40003 跳过型、`:96-97` 40004；`:72-151` `try/finally` 保证致命异常也复位统计表，下一次调用可用。编号与优先级 40001→40006→40005→40002→40003→40004 与桩文档及 witness 反汇编一致 | `check.py` 第四节九组致命畸形 + 四组非法基数（精确比对 `e.args[0]`）、跳过型继续、`both(good,"坏输入之后复算")` | `python check.py` 第四节通过、结尾 `OK quantstep`；独立脚本 `error codes + priority: OK`、`reusable after fatal + table clean: OK`、累计恰为 16777216 放行而 +1 报 40004（`cumulative boundary: OK`） |

## 约定

- 只允许使用 Python 标准库；不允许引入第三方依赖。实际仅用 `math`、`threading`、`array.array`、`fractions.Fraction`，全部标准库。
- 验收命令：`cd q25_quantstep && python check.py`（桩必须失败、参考实现必须通过）。末次实测结尾行：`OK quantstep`。
- 指标只认 `check.py` 与 `bench.py` 打印的原始输出，不接受口头结论。上表「运行输出」列均来自实跑原始行，
  完整输出分别保存于验收运行（`OK quantstep` 前的 7 个 case 行 + bulk 行）与 `python bench.py`（`done` 结尾）。
