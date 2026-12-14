"""Text the agent reads after a compile, flash, or serial capture."""

from __future__ import annotations


_STATUS = {
    "idle": "还没跑",
    "running": "进行中",
    "ok": "通过",
    "failed": "失败",
    "cancelled": "已取消",
    "inconclusive": "未验证",
    "sim": "仿真",
    "skipped": "跳过",
}


def format_report(state: dict) -> str:
    project = state.get("project") or {}
    run = state.get("run") or {}
    status = run.get("status") or "idle"
    scope = _SCOPE.get(run.get("action") or "", _SCOPE["loop"])
    lines = [
        f"结论: {_STATUS.get(status, status)}",
        f"工程: {project.get('name') or '-'}    芯片: {project.get('chip') or '-'}    目标: {project.get('target') or '-'}",
    ]
    if state.get("configError"):
        lines.append(f"配置: {state['configError']}")
    for step in state.get("steps") or []:
        if step.get("id") not in scope["steps"] or step.get("status") == "idle":
            continue
        clock = f"{step['ms']} ms" if step.get("ms") is not None else "-"
        lines.append(
            f"- {step.get('label')}: {_STATUS.get(step.get('status'), step.get('status'))}"
            f"（{clock}） {step.get('evidence') or ''}".rstrip()
        )
    memory = state.get("memory") or {}
    mem_line = _memory_line(memory) if scope["memory"] else ""
    if mem_line:
        lines.append(mem_line)
    serial = state.get("serial") or {}
    if scope["serial"] and serial.get("verdict") and serial.get("verdict") != "idle":
        where = "仿真串口" if serial.get("simulated") else "串口"
        lines.append(f"{where}: {_STATUS.get(serial.get('verdict'), serial.get('verdict'))}  {serial.get('detail') or ''}".rstrip())
    errors = state.get("errors") or []
    if errors:
        lines.append("错误:")
        for item in errors[:30]:
            loc = f"{item.get('file')}:{item.get('line')}" if item.get("file") else "链接"
            lines.append(f"  {loc}: {item.get('message')}")
        if len(errors) > 30:
            lines.append(f"  …还有 {len(errors) - 30} 条")
    warnings = state.get("warnings") or []
    if warnings:
        lines.append(f"警告: {len(warnings)} 条，第一条 {warnings[0].get('file')}:{warnings[0].get('line')}: {warnings[0].get('message')}")
    tail = _tail(state, run.get("action"))
    if tail:
        lines.append("日志尾部:")
        lines.extend(tail)
    if project.get("target") == "sim":
        lines.append("说明: 仿真没有把固件烧进芯片，串口文本来自主机上同一份心跳代码。")
    return "\n".join(lines).rstrip() + "\n"


def exit_code(state: dict) -> int:
    status = (state.get("run") or {}).get("status")
    if status == "ok" or status == "sim":
        return 0
    if status == "inconclusive":
        return 2
    if status == "cancelled":
        return 130
    return 1


def _memory_line(memory: dict) -> str:
    parts = []
    for key, label in (("flash", "FLASH"), ("ram", "RAM")):
        region = memory.get(key)
        if not region:
            continue
        used = region.get("used")
        size = region.get("size")
        pct = region.get("pct")
        if used is not None and size:
            parts.append(f"{label} {used} B / {size} B ({pct}%)")
        elif pct is not None:
            parts.append(f"{label} {pct}%")
        elif used is not None:
            parts.append(f"{label} {used} B")
    return "占用: " + "    ".join(parts) if parts else ""


_SCOPE = {
    "doctor": {"steps": {"doctor"}, "memory": False, "serial": False},
    "build": {"steps": {"build"}, "memory": True, "serial": False},
    "flash": {"steps": {"flash"}, "memory": False, "serial": False},
    "serial": {"steps": {"serial"}, "memory": False, "serial": True},
    "loop": {"steps": {"doctor", "build", "flash", "serial"}, "memory": True, "serial": True},
}


def _tail(state: dict, action: str | None) -> list[str]:
    logs = state.get("logs") or {}
    order = {
        "build": ("build",),
        "flash": ("flash",),
        "serial": ("serial",),
        "doctor": ("doctor",),
    }.get(action or "", ("build", "flash", "serial", "doctor"))
    chunks = []
    for name in order:
        text = (logs.get(name) or "").strip()
        if text:
            chunks.append(text)
    if not chunks:
        return []
    merged = "\n".join(chunks).splitlines()
    return merged[-40:]
