# 约束核对表：q25_recpad

每条约束都必须能追到代码位置、对应测试与一次运行输出；缺任一项即视为该约束未完成。
**改动检查脚本或测试即视为对应约束未完成（改检查脚本 = 约束未完成）。**

| # | 约束 | 代码位置 | 对应测试 | 运行输出（命令 + 原始行） |
|---|---|---|---|---|
| C1 | 五种记录边界重切后取值个数与合计一致，记录顺序打乱后六项逐项一致 | `core/core.py:308-318`（扁平 fsum 全局合计，与边界/次序无关）；快/慢路径 `core/core.py:255-296` | `check.py` 二、不变量（reborder 五模式 + shuffle）；独立 fuzz phase2/phase3 | `python check.py` → `OK recpad`；fuzz `phase2 shuffle done, fails= 0`、`phase3 ... done, fails= 0` |
| C2 | 整段重放两轮时重复记录编号被跳过，其余五项与首轮一致 | 生成戳去重 `core/core.py:241-246`；戳缓冲与回绕 `core/core.py:78-81,195-200` | `check.py` 二、整段重放；fuzz phase1 `replay`、跨调用隔离 | `check.py` 内 `replay` 行 `skipped=5`；整段重放 `skipped == len(parts)` 通过；`OK recpad` |
| C3 | 补齐位与被掩位里的非有限值不计入；病态数值与高精度参照差 ≤1e-12 | 有效判定 `core/core.py:253,285-290`；扁平 fsum `core/core.py:311`；Fraction 精确回退 `core/core.py:106-162` | `check.py` 三、精度（huge/cancel/subnormal）+ 补齐非有限；fuzz phase3/phase6 | `check.py`：`cancel ... total=8.5`、`subnormal ... 7.41e-323`；fuzz `phase6 padding done, fails= 0` |
| C4 | 4 KB / 1 MB / 4 MB 三档新增内存峰值 ≤4 KB，合并缓冲新增分配 0 次 | 线程本地预分配 `core/core.py:64-94`；零分配视图直拷 `core/core.py:255-281`；f32 分块 128 `core/core.py:52,273` | `check.py` 五、资源；fuzz phase8（含掩码/f32/最坏桶长 4096） | `MEM 4KB peak=1404 alloc=0`、`MEM 1MB peak=1500 alloc=0`、`MEM 4MB peak=1500 alloc=0`；最坏 `f32 b=4096 peak=3692`、`f64 b=4096 peak=1436`，均 ≤4096 |
| C5 | 吞吐 ≥ 只读参照的 20 倍，规模放大 10 倍每取值耗时上升 ≤10% | C 级 fsum 快路径 `core/core.py:255-277` | `check.py` 六、性能（best_pair + per_unit_pair）；`bench.py` | `SPEEDUP 27.6x witness=17.188ms core=0.622ms`；`SCALE 10x median per-value ratio=1.0197 (limit 1.10)`；`bench.py` `values_per_s≈2.8e7` |
| C6 | 两版本单双精度混排与逐条重算一致；八线程并发结果一致 | 版本分支 `core/core.py:228,258-277`；线程本地缓冲 `core/core.py:61-94` | `check.py` 一、mixed + 七、八线程；fuzz phase7（16 线程）+ 随机混排对拍 | `check.py` `mixed` 用例通过、`OK recpad`；fuzz `16-thread concurrency errors: []`、`8 large random mixed corpora match witness exactly` |
| C7 | 错误编号精确匹配，跳过型继续、致命型终止后入口仍可用 | 致命校验顺序 `core/core.py:219-238`；40006 `_fsum` `core/core.py:97-104` 与回退 `core/core.py:106-162`；40007 跳过 `core/core.py:241-244` | `check.py` 四、边界与畸形（12 例 + 优先级 + 坏输入后复算）；fuzz phase4/phase5 | 七类错误码 40001-40007 全部精确匹配；`check.py` `坏输入之后复算` 通过；fuzz `phase4/phase5 ... fails= 0` |

## 约定

- 只允许使用 Python 标准库；不允许引入第三方依赖。
- 验收命令：`cd q25_recpad && python check.py`（桩必须失败、参考实现必须通过）。
- 指标只认 `check.py` 与 `bench.py` 打印的原始输出，不接受口头结论。
