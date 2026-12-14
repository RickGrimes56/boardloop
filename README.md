# Boardloop

给 Cursor 用的 Cortex-M 插件。Agent 自己编译、用 OpenOCD 烧录和调试，COM 口日志按段送回对话，不用再把日志贴回去。

驾驶舱给人自己核对：阶梯、日志、FLASH/RAM 占用、串口波形。串口的主入口是 Agent 的分段读取。

## 装成插件

市场搜索里没有 boardloop，它还没提交到公开市场。装到本机之后，出现在已安装的 MCP 里，不在「浏览市场」的搜索结果里。

把这个仓库放到：

- Windows：`%USERPROFILE%\.cursor\plugins\local\boardloop`
- macOS / Linux：`~/.cursor/plugins/local/boardloop`

目录名就叫 `boardloop`，里面要能看到 `.cursor-plugin/plugin.json`。建目录联接或直接拷过去都行。完全退出 Cursor 再打开。Customize → MCPs 里会出现带 `boardloop` 的服务器，把开关打开。Windows 上这个插件用 `python` 启动。如果起不来，把插件目录里 `mcp.json` 的 `command` 改成 `py`，`args` 改成 `["-3", "${CURSOR_PLUGIN_ROOT}/boardloop/mcp_entry.py"]`。

然后打开你的 Cortex-M 工程，直接说：「扫一下工程，编译，用 OpenOCD 烧录，再盯着 COM 口。」串口新增的行会分段回到对话里。你自己要核对时再看驾驶舱。

厂家那份文件是 OpenOCD 的目标脚本，扩展名 `.cfg`。GD32、AT32、MM32 这一类通常要厂家给的那份，ST 多数可以先用 OpenOCD 自带的 `target/stm32f1x.cfg` 这类脚本。外设寄存器的名字另要厂家的 `.svd`，没有它也能下断点。

```json
{
  "name": "my-board",
  "chip": "GD32F303CC",
  "cpu": "cortex-m4",
  "target": "hardware",
  "build": { "kind": "make", "dir": "." },
  "flash": { "interface": "stlink", "target": "stm32f1x" },
  "debug": {
    "interface": "stlink",
    "vendorCfg": "openocd/gd32f30x.cfg",
    "svd": "GD32F30x.svd"
  },
  "serial": { "port": "COM10", "baud": 115200, "expect": "\\[alive\\]", "timeoutSec": 8 }
}
```

`debug.vendorCfg` 和 `debug.svd` 可以是工程里的相对路径，也可以是厂家包里的绝对路径。

## 在这个示例仓库里用

仓库已经带了 `.cursor/mcp.json`，指到 `firmware/heartbeat`。用 Cursor 打开这个目录，在 Customize → MCPs 里打开 **boardloop**。Windows 上如果没有 `python3` 命令，把 `command` 改成 `python`。

然后直接说：「编译 heartbeat，看 RAM/FLASH，再看串口有没有 `[alive]`。」Agent 会调用工具，不会叫你把报错贴回来。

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

## 公开页面

谁都能打开的驾驶舱只做演示。菜单和闭环留在这一次浏览里，不写文件，不调用编译器，不打开串口，也不烧录。

真正的编译、OpenOCD 烧录、调试和 COM 口日志在每个开发者自己的 Cursor 里，由插件在本机完成。

## 本机驾驶舱

```bash
npm install
npm run dev
```

浏览器里看到的是同一套演示。要看真实编译结果，用插件或 `python3 -m boardloop` 跑 `firmware/heartbeat`。示例工程的 `target` 是 `sim`：编译用 `arm-none-eabi-gcc`，烧录不会写进芯片，串口在主机上打印 `[alive]`。接到板子后把 `target` 改成 `hardware`，写上 `serial.port`。Windows 读串口需要 `pip install pyserial`。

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
