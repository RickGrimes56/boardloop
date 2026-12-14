"""stdio MCP server. Cursor calls these tools instead of asking for pasted logs."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

from boardloop import __version__
from boardloop.report import format_report

_TOOLS = [
    ("board_status", "查看当前工程、工具链、上一次编译占用、串口判据和是否有任务在跑。不启动新任务。", {}),
    ("board_doctor", "检查 arm-none-eabi-gcc、OpenOCD、st-flash 和串口。改代码前先看缺什么。", {}),
    ("board_build", "编译当前固件，返回编译错误、警告，以及 FLASH/RAM 占用。不要让用户把编译日志贴回来。", {}),
    ("board_flash", "把已编译的 elf 烧进芯片。target=sim 时明确不会烧录。没有探针就不要反复重试。", {}),
    ("board_serial", "读取串口，直到命中 boardloop.json 里的判据或超时。仿真目标会运行主机上的同一份心跳代码。", {}),
    ("board_loop", "按顺序做体检、编译、烧录、串口判据。任一步失败就停。返回的错误列表就是要修的地方。", {}),
    (
        "board_log",
        "读取某一步的完整日志。channel 取 doctor、build、flash、serial。",
        {
            "type": "object",
            "properties": {
                "channel": {"type": "string", "enum": ["doctor", "build", "flash", "serial"]},
            },
            "required": ["channel"],
        },
    ),
    ("board_cancel", "取消正在跑的编译、烧录或串口任务。", {}),
]


def serve_stdio() -> None:
    stdin = sys.stdin.buffer
    while True:
        message = _read_message(stdin)
        if message is None:
            return
        response = _handle(message)
        if response is not None:
            _write_message(response)


def _handle(message: dict) -> dict | None:
    method = message.get("method")
    msg_id = message.get("id")
    if method == "notifications/initialized" or msg_id is None:
        return None
    if method == "initialize":
        return _result(msg_id, {
            "protocolVersion": "2024-11-05",
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "boardloop", "version": __version__},
        })
    if method == "ping":
        return _result(msg_id, {})
    if method == "tools/list":
        return _result(msg_id, {"tools": [_schema(item) for item in _TOOLS]})
    if method == "tools/call":
        params = message.get("params") or {}
        text, is_error = _call(str(params.get("name") or ""), params.get("arguments") or {})
        return _result(msg_id, {
            "content": [{"type": "text", "text": text}],
            "isError": is_error,
        })
    return {
        "jsonrpc": "2.0",
        "id": msg_id,
        "error": {"code": -32601, "message": f"未知方法: {method}"},
    }


def _call(name: str, arguments: dict) -> tuple[str, bool]:
    known = {item[0] for item in _TOOLS}
    if name not in known:
        return f"没有工具 {name}", True
    try:
        root = _project_root()
        port = ensure_daemon(root)
    except Exception as exc:
        return f"boardloop 没有起来: {exc}", True
    try:
        if name == "board_status":
            return format_report(_get(port, "/api/state")), False
        if name == "board_log":
            channel = str(arguments.get("channel") or "build")
            state = _get(port, "/api/state")
            text = ((state.get("logs") or {}).get(channel) or "").strip()
            if not text:
                return f"{channel} 还没有日志。", False
            if len(text) > 24000:
                text = "…前面已截断…\n" + text[-24000:]
            return text + "\n", False
        if name == "board_cancel":
            _post(port, "/api/cancel", {})
            return "已请求取消。\n", False
        action = {
            "board_doctor": "doctor",
            "board_build": "build",
            "board_flash": "flash",
            "board_serial": "serial",
            "board_loop": "loop",
        }[name]
        status, payload = _post(port, "/api/run", {"action": action, "actor": "agent"})
        if status == 409:
            return payload.get("error") or "已有任务在跑。", False
        if status != 202:
            return payload.get("error") or f"启动失败（HTTP {status}）", True
        state = _wait(port, payload["runId"])
        return format_report(state), False
    except Exception as exc:
        return f"调用失败: {exc}", True


def ensure_daemon(root: Path) -> int:
    port = int(os.environ.get("BOARDLOOP_PORT", "8741"))
    health = _health(port)
    if health and Path(health["root"]) == root.resolve():
        return port
    if health:
        raise RuntimeError(
            f"端口 {port} 上的 boardloop 正在服务于 {health['root']}，与当前工程 {root} 不一致。"
        )
    log_dir = Path.home() / ".boardloop"
    log_dir.mkdir(parents=True, exist_ok=True)
    repo = Path(__file__).resolve().parents[1]
    env = os.environ.copy()
    env["PYTHONPATH"] = str(repo) + os.pathsep + env.get("PYTHONPATH", "")
    env["BOARDLOOP_ROOT"] = str(root)
    env["BOARDLOOP_PORT"] = str(port)
    log_handle = open(log_dir / "serve.log", "a", encoding="utf-8")
    try:
        subprocess.Popen(
            [sys.executable, "-m", "boardloop", "serve", "--root", str(root), "--port", str(port)],
            cwd=str(repo),
            env=env,
            stdout=log_handle,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
    finally:
        log_handle.close()
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        health = _health(port)
        if health and Path(health["root"]) == root.resolve():
            return port
        time.sleep(0.1)
    raise RuntimeError("服务没有在 5 秒内起来。日志在 ~/.boardloop/serve.log")


def _project_root() -> Path:
    raw = os.environ.get("BOARDLOOP_ROOT") or os.getcwd()
    return Path(raw).resolve()


def _health(port: int) -> dict | None:
    try:
        return _get(port, "/api/health")
    except Exception:
        return None


def _wait(port: int, run_id: str) -> dict:
    deadline = time.monotonic() + 900
    while time.monotonic() < deadline:
        state = _get(port, "/api/state")
        run = state.get("run") or {}
        if run.get("id") == run_id and run.get("status") != "running":
            return state
        time.sleep(0.25)
    raise TimeoutError("等任务结束超时")


def _get(port: int, path: str) -> dict:
    status, payload = _request(port, "GET", path, None)
    if status != 200:
        raise RuntimeError(payload.get("error") or f"HTTP {status}")
    return payload


def _post(port: int, path: str, body: dict) -> tuple[int, dict]:
    return _request(port, "POST", path, body)


def _request(port: int, method: str, path: str, body: dict | None) -> tuple[int, dict]:
    data = None if body is None else json.dumps(body).encode("utf-8")
    request = urllib.request.Request(
        f"http://127.0.0.1:{port}{path}",
        data=data,
        method=method,
    )
    if data is not None:
        request.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return response.status, json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8")
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError:
            payload = {"error": raw or exc.reason}
        return exc.code, payload


def _schema(item: tuple) -> dict:
    name, description, schema = item
    return {
        "name": name,
        "description": description,
        "inputSchema": schema or {"type": "object", "properties": {}},
    }


def _result(msg_id, result: dict) -> dict:
    return {"jsonrpc": "2.0", "id": msg_id, "result": result}


def _read_message(stream) -> dict | None:
    line = stream.readline()
    if not line:
        return None
    if line.lstrip().startswith(b"{"):
        return json.loads(line.decode("utf-8"))
    headers = {}
    while line not in (b"\r\n", b"\n"):
        if b":" in line:
            key, value = line.split(b":", 1)
            headers[key.decode().lower().strip()] = value.decode().strip()
        line = stream.readline()
        if not line:
            return None
    length = int(headers.get("content-length", "0"))
    if length <= 0:
        return None
    return json.loads(stream.read(length).decode("utf-8"))


def _write_message(message: dict) -> None:
    raw = json.dumps(message, ensure_ascii=False).encode("utf-8")
    sys.stdout.buffer.write(f"Content-Length: {len(raw)}\r\n\r\n".encode("ascii") + raw)
    sys.stdout.buffer.flush()
