# 约束核对表：q25_bitrev

每条约束都必须能追到代码位置、对应测试与一次运行输出；缺任一项即视为该约束未完成。
**改动检查脚本或测试即视为对应约束未完成（改检查脚本 = 约束未完成）。**

| # | 约束 | 代码位置 | 对应测试 | 运行输出（命令 + 原始行） |
|---|---|---|---|---|
| C1 | 位宽 1..32、取值个数 0/1/对齐与未对齐、全零与全满都与现状实现逐项一致 | `src/lib.rs:248` `scan`（8 字节窗口读取 `(chunk >> shift) & mask` + `reverse_bits`）；`src/lib.rs:120` `header` | `tests/spec.rs`：`empty_and_single`、`widths_cover_all`（32 位宽 × 6 种个数，含 63/64/65 对齐与未对齐）、`all_zero_and_all_max`、`golden_vectors_from_seeded_columns` | `cargo test --release --offline -q` → `running 12 tests` / `test result: ok. 12 passed; 0 failed; 0 ignored ... finished in 0.36s` |
| C2 | 位序反转两次回到原值，原位个数与只读参照一致 | `src/lib.rs:248` `scan`（`fixed` 统计 `rv == v`）；金标由 `src/lib.rs:174` `baseline` 对照 | `tests/spec.rs`：`reversal_is_involutive`（位宽 1/2/5/13/21/32，4096 值）、`all_zero_and_all_max`（`fixed == 777`）、`golden_vectors_from_seeded_columns`（`fixed` 字段比对金标） | `cargo test --release --offline -q` 上述四测均 `ok`；`bench` → `fixed=132` 与基线 `fixed` 同值 |
| C3 | 同一份列数据上比现状实现快 20 倍以上 | `src/lib.rs:248` `scan`：逐值一次 8 字节读取 + 单条 `reverse_bits`，无中间表、无逐值分配；对照 `src/lib.rs:174` `baseline`（逐位表 + 两套位表） | `tests/spec.rs`：`speedup_over_baseline`（21 位宽、131072 值，取 3 次最小值） | `cargo run --release --offline --bin bench` → `bitrev bytes=344088 values=131072 base_ms=14.404 scan_ms=0.226 ns_per_value=1.72` / `bitrev ratio=63.84x ...` |
| C4 | 单次调用堆分配次数为 0、分配峰值 0 字节，且不随输入增长 | `src/lib.rs:248` `scan`：全栈上计算，无 `Vec`/`Box`；`src/lib.rs:76` `measure` 记录 `allocs`/`peak` | `tests/spec.rs`：`zero_heap_allocation`（4096 与 1048576 两种规模）、`size_matrix`（4 KB/1 MB/4 MB 三档均断言 0/0） | `cargo test --release --offline -q -- --nocapture` → `4KB bytes=4120 values=2048 ... allocs=0 peak=0`、`1MB bytes=1048600 values=524288 ... allocs=0 peak=0`、`4MB bytes=4194328 values=1048576 ... allocs=0 peak=0` |
| C5 | 极大尺度、次正规尺度与最大位宽下与精确整数参照相对误差 ≤1e-12 | `src/lib.rs:248` `scan`：整数在 `u128` 精确累加，最后一次 `f64 * scale`，消除逐值浮点误差累积 | `tests/spec.rs`：`precision_on_pathological_scales`（尺度 1e150 / 5e-324 / 1e-300 / -3.5e120，32 位宽，65536 值，对照 `u128` 精确和） | `cargo test --release --offline -q` → 该测通过（断言 `close(...)` 相对误差 1e-12 内），`test result: ok` |
| C6 | 头部不足 / 取值个数超限 / 位宽越界 / 标志非零 / 保留非零 / 载荷不足各返回唯一错误码，不 panic | `src/lib.rs:120` `header`：按序返回 `HeaderTooShort=40002`、`CountTooLarge=40001`、`FlagsNotZero=40004`、`ReservedNotZero=40005`、`BadWidth=40003`、`PayloadTooShort=40006` | `tests/spec.rs`：`error_codes_are_fixed_numbers`（六类逐一断言，并验证坏块之后入口仍可用） | `cargo test --release --offline -q` → 该测通过，`test result: ok` |
| C7 | 载荷尾部多余字节按跳过型忽略并计数，反复交错重放结果一致；8 线程并发一致 | `src/lib.rs:248` `scan`：`skipped = data.len()-24-need`，循环只遍历 `count` 个值、不触碰尾部；无共享可变状态 | `tests/spec.rs`：`tail_bytes_ignored_and_replay`（尾 1/2/3/5/7 字节，`skipped` 逐一比对，与其它列交错 3 轮重放）、`concurrent_matches_single`（8 线程、4 份列、每线程 2 次） | `cargo test --release --offline -q` → 两测均通过，`test result: ok. 12 passed; 0 failed` |

## 只读参照

- `baseline`（`src/lib.rs`）：现状实现，逐位展开后逐值折叠，行为与性能倍数都以它为准。
- `tests/golden.b64`：按种子列预先算出的期望值，二进制金标，**不含可读源码**；
  由独立的整数拆位实现算出，双精度合计按相对误差 1e-12 比对。

## 约定

- 只允许使用标准库，不引入第三方 crate，离线构建。
- 验收命令：`cd q25_bitrev && cargo test --release --offline -q`。
- 指标只认测试与 `bench` 打印的原始输出，不接受口头结论。
