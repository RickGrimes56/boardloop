---
name: board-debug
description: 用 OpenOCD 连上 Cortex-M，halt 后看寄存器和调用栈
---

# 调试

1. 如果芯片不是 ST 的常见系列，先问厂家 OpenOCD 目标脚本 `.cfg` 的路径，或者从 `board_scan` 的结果里拿。有 `.svd` 就一起带上。
2. `board_debug_start`。需要时传 `vendorCfg`、`svd`、`interface`。
3. 用 `board_debug` 看 `info registers` 和 `bt`。用户要设断点或单步时再发对应命令。
4. `board_debug_stop` 结束。

没有 openocd 或 arm-none-eabi-gdb 时说明缺哪一个，不要反复启动。
