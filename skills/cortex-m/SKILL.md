---
name: cortex-m
description: 对 Cortex-M 工程编译、用 OpenOCD 烧录和调试，并把 COM 口日志分段读给 Agent。用户提到 STM32、GD32、烧录、串口、OpenOCD、调试或厂家 cfg/SVD 时使用。
---

# Cortex-M 闭环

## 先认工程

1. `board_scan` 看工作区里有哪些 Cortex-M 工程、芯片、构建方式，以及工程里有没有厂家 `.cfg` / `.svd`。
2. 不止一个时，`board_use` 选定目录。
3. `board_doctor` 看 gcc、OpenOCD、GDB、串口和厂家脚本缺什么。

支持的构建：`boardloop.json` 里的 gcc、CMake、Make、PlatformIO。只有 Keil 工程时可以读串口、调试已有 elf，编译需要先有 gcc / CMake / Make。

## 编译和烧录

- `board_build` 拿编译错误和 FLASH/RAM。
- `board_flash` 用 OpenOCD 烧 elf。工程写了 `debug.vendorCfg` 时，烧录用那份厂家脚本，而不是猜的 `target/*.cfg`。
- 仿真工程（`target` 为 `sim`）不会写进芯片。

## 串口是流，不是一份日志

结果回到对话里，用户在对话里核对。Agent 要看 COM，按这个循环：

1. `board_ports`
2. `board_serial_open`，带上端口和波特率
3. `board_serial_read`。返回里只有这一段新增的行，还有 `cursor`
4. 还要往下看，就再调用 `board_serial_read`。不传 `cursor` 会从上次交给你的位置继续
5. 够了就 `board_serial_close`

没有新行是正常结果，等一下再读。不要把“没有新行”当成失败去反复开关端口，也不要叫用户复制串口助手里的字。

## 调试和厂家那份文件

OpenOCD 要能 halt、下断点、看调用栈，靠的是目标脚本 `.cfg`：

- ST 的 F0/F1/F4/H7 等，OpenOCD 安装目录里通常已经有 `target/stm32f1x.cfg` 这种脚本，可以不另给文件。
- GD32、AT32、MM32、APM32、CW32 的 flash 往往和自带脚本对不上。厂家包里那份 `.cfg` 就是要填的文件。放到工程里或写绝对路径，调用 `board_debug_start` 时传 `vendorCfg`。
- 探针脚本是 `interface`：`stlink`、`cmsis-dap`、`jlink`。

另一份厂家文件是 `.svd`，只为了把外设寄存器显示成名字。没有它也能断点。加载之后，`board_debug` 的命令用 `svd` 列出外设，`svd GPIOA` 看这个外设的寄存器。

调试命令只接受断点、`step` / `next` / `continue`、`bt`、`info registers`、`print`、`x`、`monitor mdw`。`continue` 大约 2.5 秒后会被打断，好把停住的位置返回来。结束时 `board_debug_stop`。
