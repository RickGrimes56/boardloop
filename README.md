# Boardloop

给 Cursor 用的固件闭环。Agent 自己编译、烧录、读串口，编译错误和串口判据直接回到对话里，不用再把日志贴回去。

驾驶舱和 Agent 看的是同一份结果：阶梯、日志、FLASH/RAM 占用、串口波形。

## 在 Cursor 里用

仓库已经带了 `.cursor/mcp.json`。用 Cursor 打开这个目录，在 Customize → MCPs 里打开 **boardloop**。Windows 上如果没有 `python3` 命令，把 `command` 改成 `python`。

然后直接说：「编译 heartbeat，看 RAM/FLASH，再看串口有没有 `[alive]`。」Agent 会调用 `board_loop`，不会叫你把报错贴回来。

对自己的 STM32 工程，把 `BOARDLOOP_ROOT` 指到那个目录，并在工程根放一份 `boardloop.json`。Makefile / CMake 工程如果能搜到 `arm-none-eabi`，也可以不写构建段，先跑体检看它发现了什么。

实机示例：

```json
{
  "name": "my-board",
  "chip": "STM32F103C8",
  "cpu": "cortex-m3",
  "target": "hardware",
  "build": { "kind": "make", "dir": "Debug" },
  "flash": { "interface": "stlink", "target": "stm32f1x" },
  "serial": {
    "port": "COM10",
    "baud": 115200,
    "expect": "\\[alive\\]",
    "timeoutSec": 8
  }
}
```

`flash.interface` / `flash.target` 对应 OpenOCD 的 `interface/*.cfg` 和 `target/*.cfg`，例如 `stlink`、`cmsis-dap`、`jlink` 和 `stm32f1x`、`stm32f4x`。没有 OpenOCD 时会试 `st-flash`。

已经在用 elab-flow 的话，可以让它代跑，不重写工具链：

```json
{
  "name": "f411",
  "chip": "STM32F411CE",
  "backend": "elab",
  "target": "hardware",
  "elab": { "bin": "D:/elab-flow/elab.cmd", "project": "f411" }
}
```

## 驾驶舱

```bash
npm install
npm run dev
```

浏览器打开本机的驾驶舱页面。示例工程 `firmware/heartbeat` 的 `target` 是 `sim`：

- 编译是真的，用 `arm-none-eabi-gcc` 链出 STM32F103C8 的 elf，并读 FLASH/RAM。
- 烧录明确标成仿真，不会写进芯片。
- 串口跑的是同一份 `heartbeat.c`，在主机上打印 `[alive]` 和 `wave` 行。

接到板子后把 `target` 改成 `hardware`，写上 `serial.port`。Windows 读串口需要 `pip install pyserial`。

## 本机要有什么

- Python 3.10+（标准库就够，不必装第三方包）
- 编译：`arm-none-eabi-gcc`（STM32CubeCLT 或 GNU Arm Embedded Toolchain）
- 烧录：OpenOCD 或 `st-flash`
- 仿真串口：主机上的 `cc` 或 `gcc`

缺哪一项，体检和失败步骤会写出来，Agent 不该反复重试烧录。

## 测试

```bash
python3 -m unittest discover -s tests -v
```
