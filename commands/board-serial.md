---
name: board-serial
description: 打开 COM，把新增日志分段读给 Agent
---

# 看串口

1. 调用 `board_ports` 找出端口。
2. `board_serial_open` 打开用户说的端口，波特率默认 115200，用户另说了再用他说的。
3. 循环 `board_serial_read`，把新行读进对话。用户没说停、也还没看到能下结论的输出时，继续读。
4. 结束后 `board_serial_close`。

不要让用户把串口日志贴回来。
