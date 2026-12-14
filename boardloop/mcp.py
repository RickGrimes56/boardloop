"""stdio MCP server. Cursor calls these tools instead of asking for pasted logs."""

from __future__ import annotations

import json
import os
import select
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

from boardloop import __version__
from boardloop.config import ConfigError, load_config
from boardloop.debug import DebugSession, find_elf, gdb_binary
from boardloop.follow import SerialFollow
from boardloop.report import format_report
from boardloop.scan import scan_workspace

_follow = SerialFollow()
_debug = DebugSession()
_project: Path | None = None
_roots_supported = False
_client_roots: list[Path] | None = None
_inbox: list[dict] = []
_rpc = 0
_engine = None

_PORT_ARG = {
    "type": "object",
    "properties": {
        "port": {"type": "string", "description": "COMx 或 /dev/ttyACM*。先用 board_ports 看有哪些。"},
        "baud": {"type": "integer", "description": "波特率，默认 115200。"},
    },
    "required": ["port"],
}
_READ_ARG = {
    "type": "object",
    "properties": {
        "cursor": {"type": "integer", "description": "上次返回的 cursor。不传就从上次交给 Agent 的位置继续。"},
        "waitMs": {"type": "integer", "description": "没有新行时最多等多少毫秒，默认 1000，最大 4000。"},
        "maxLines": {"type": "integer", "description": "这一段最多多少行，默认 40。"},
    },
}

_TOOLS = [
    ("board_scan", "扫描当前工作区里的 Cortex-M 工程，列出芯片、构建方式和厂家 OpenOCD cfg / SVD。", {}),
    ("board_use", "选定要编译、烧录、调试的工程目录。多个工程时必须先选。", {
        "type": "object",
        "properties": {"project": {"type": "string"}},
        "required": ["project"],
    }),
    ("board_ports", "列出本机串口。Agent 用返回的端口名打开 COM，不要让用户抄日志。", {}),
    (
        "board_serial_open",
        "打开 COM，开始把日志放进缓冲。之后反复 board_serial_read 取新增行。这是给 Agent 的流，不是让用户粘贴。",
        _PORT_ARG,
    ),
    (
        "board_serial_read",
        "读取上一次之后新增的串口行。这是 Agent 看 COM 的方式：打开后循环调用，直到够判断或用户让停。",
        _READ_ARG,
    ),
    ("board_serial_close", "关闭 COM 流。", {}),
    (
        "board_debug_start",
        "用 OpenOCD 启动调试并 halt。ST 多数用自带 target 脚本；GD32、AT32、MM32 等要把厂家提供的 .cfg 填到 vendorCfg。SVD 只用于外设寄存器名。",
        {
            "type": "object",
            "properties": {
                "project": {"type": "string"},
                "vendorCfg": {"type": "string", "description": "厂家 OpenOCD 目标脚本 .cfg。"},
                "svd": {"type": "string", "description": "厂家 SVD，用来查外设寄存器名。"},
                "interface": {"type": "string", "description": "stlink、cmsis-dap 或 jlink。"},
            },
        },
    ),
    (
        "board_debug",
        "向已经 halt 的目标发一条调试命令，把输出返回给 Agent。允许断点、step/next/continue、bt、info registers、print、x、monitor mdw。continue 大约 2.5 秒后会打断。",
        {
            "type": "object",
            "properties": {"command": {"type": "string"}},
            "required": ["command"],
        },
    ),
    ("board_debug_read", "读取 OpenOCD / GDB 新输出，分段交给 Agent。", _READ_ARG),
    ("board_debug_stop", "结束 OpenOCD 和 GDB。", {}),
    ("board_status", "查看当前工程、工具链、上一次编译占用、串口判据和是否有任务在跑。不启动新任务。", {}),
    ("board_doctor", "检查 arm-none-eabi-gcc、OpenOCD、GDB、st-flash、厂家 cfg 和串口。改代码前先看缺什么。", {}),
    ("board_build", "编译当前固件，返回编译错误、警告，以及 FLASH/RAM 占用。不要让用户把编译日志贴回来。", {}),
    ("board_flash", "用 OpenOCD 烧录已编译的 elf。有 debug.vendorCfg 时用厂家脚本。target=sim 时不会烧录。", {}),
    ("board_serial", "一次性读串口直到命中判据或超时。要持续看 COM，改用 board_serial_open 再循环 board_serial_read。", {}),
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
        message = _inbox.pop(0) if _inbox else _read_message(stdin)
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
        global _roots_supported
        caps = (message.get("params") or {}).get("capabilities") or {}
        _roots_supported = isinstance(caps, dict) and "roots" in caps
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
    if not isinstance(arguments, dict):
        arguments = {}
    try:
        local = _call_local(name, arguments)
    except ConfigError as exc:
        return str(exc), True
    except Exception as exc:
        if name.startswith("board_serial_") or name.startswith("board_debug") or name in ("board_scan", "board_use", "board_ports"):
            return f"调用失败: {exc}", True
        local = None
    if local is not None:
        return local
    if os.environ.get("BOARDLOOP_EMBED") == "1":
        try:
            return _embed(name, arguments)
        except ConfigError as exc:
            return str(exc), True
        except Exception as exc:
            return f"调用失败: {exc}", True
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


def _call_local(name: str, arguments: dict) -> tuple[str, bool] | None:
    if name == "board_scan":
        hits = scan_workspace(_scan_roots())
        if not hits:
            return "工作区里没有认出 Cortex-M 工程。\n", False
        rows = []
        for item in hits:
            vendor = "、".join(item["vendorCfg"]) if item["vendorCfg"] else "工程里没找到"
            svd = "、".join(item["svd"]) if item["svd"] else "无"
            rows.append(
                f"- {item['name']}  {item['chip']}  {item['cpu']}  构建 {item['build']}\n"
                f"  厂家 cfg: {vendor}    SVD: {svd}\n"
                f"  {item['root']}"
            )
        return "\n".join(rows) + "\n", False
    if name == "board_use":
        global _project
        _project = _allow(Path(str(arguments.get("project") or "")))
        return f"当前工程: {_project}\n", False
    if name == "board_ports":
        from boardloop.engine import list_ports

        ports = list_ports()
        if not ports:
            return "没有枚举到串口。接上板子的 USB 转串口后再 board_ports。\n", False
        return "串口:\n" + "\n".join(f"- {item}" for item in ports) + "\n", False
    if name == "board_serial_open":
        baud = int(arguments.get("baud") or 115200)
        _follow.start(str(arguments.get("port") or ""), baud)
        return (
            f"已打开 {_follow.port} @ {_follow.baud}。\n"
            "日志在缓冲里。请立刻 board_serial_read，之后有需要就继续读。不要让用户把 COM 日志贴回来。\n"
        ), False
    if name == "board_serial_read":
        payload = _follow.read(
            arguments.get("cursor") if "cursor" in arguments else None,
            int(arguments.get("waitMs") or 1000),
            int(arguments.get("maxLines") or 40),
        )
        for line in payload["lines"]:
            _write_message({
                "jsonrpc": "2.0",
                "method": "notifications/message",
                "params": {"level": "info", "logger": "com", "data": line},
            })
        return _format_serial(payload), False
    if name == "board_serial_close":
        port = _follow.port
        _follow.close()
        return f"已关闭 {port or '串口'}。\n", False
    if name == "board_debug_start":
        return _debug_start(arguments)
    if name == "board_debug":
        text = _debug.command(str(arguments.get("command") or ""))
        return (text or "命令没有输出。") + "\n", False
    if name == "board_debug_read":
        payload = _debug.read(
            int(arguments.get("cursor") or 0),
            int(arguments.get("waitMs") or 800),
            int(arguments.get("maxLines") or 40),
        )
        body = "\n".join(payload["lines"]) if payload["lines"] else "这段时间调试器没有新输出。"
        state = "调试会话还在" if payload["open"] else "调试会话已结束"
        return f"{state}  cursor={payload['cursor']}\n{body}\n", False
    if name == "board_debug_stop":
        _debug.stop()
        return "已结束 OpenOCD 和 GDB。\n", False
    return None


def _debug_start(arguments: dict) -> tuple[str, bool]:
    project = _active_project(str(arguments.get("project") or ""))
    try:
        cfg = load_config(project)
    except ConfigError:
        cfg = None
    vendor = str(arguments.get("vendorCfg") or (cfg.debug.get("vendorCfg") if cfg else "") or "")
    svd = str(arguments.get("svd") or (cfg.debug.get("svd") if cfg else "") or "")
    interface = str(arguments.get("interface") or (cfg.debug.get("interface") if cfg else "") or (cfg.flash["interface"] if cfg else "stlink"))
    target = cfg.flash["target"] if cfg else "unknown"
    openocd = shutil.which("openocd") or ""
    gdb = gdb_binary()
    if not openocd:
        raise ConfigError("没有 openocd。调试和烧录都要它，装好后放进 PATH。")
    if not gdb:
        raise ConfigError("没有 arm-none-eabi-gdb。调试需要它，通常和 arm-none-eabi-gcc 在同一套工具链里。")
    elf = find_elf(project)
    text = _debug.start(
        project=project,
        interface=interface,
        target=target,
        vendor=vendor,
        svd=svd,
        elf=elf,
        openocd=openocd,
        gdb=gdb,
        port=3333,
    )
    return text + "\n", False


def _embed(name: str, arguments: dict) -> tuple[str, bool]:
    from boardloop.engine import Busy, Engine

    global _engine
    if name == "board_cancel":
        if _engine is not None:
            _engine.request_cancel()
        _follow.close()
        return "已请求取消。\n", False
    if name == "board_status" and _engine is not None:
        return format_report(_engine.snapshot()), False
    project = _active_project(str(arguments.get("project") or ""))
    if _engine is None or _engine.root != project:
        running = _engine is not None and (_engine.run or {}).get("status") == "running"
        if running:
            raise ConfigError("当前工程还有任务在跑。先 board_cancel。")
        _engine = Engine(project)
    assert isinstance(_engine, Engine)
    if name == "board_status":
        return format_report(_engine.snapshot()), False
    if name == "board_log":
        channel = str(arguments.get("channel") or "build")
        text = (_engine.snapshot().get("logs") or {}).get(channel) or ""
        return (text.strip() or f"{channel} 还没有日志。") + "\n", False
    if _follow.opened and name == "board_serial":
        return "串口流还开着。继续 board_serial_read，或先 board_serial_close。\n", False
    action = {
        "board_doctor": "doctor",
        "board_build": "build",
        "board_flash": "flash",
        "board_serial": "serial",
        "board_loop": "loop",
    }[name]
    try:
        run_id = _engine.start(action, "agent")
    except Busy:
        return "已有任务在跑。先 board_status，需要的话再 board_cancel。\n", False
    return format_report(_engine.wait(run_id)), False


def _format_serial(payload: dict) -> str:
    count = len(payload["lines"])
    header = f"COM {payload['port'] or '-'} @ {payload['baud']}  cursor={payload['cursor']}  新增 {count} 行"
    if not payload["open"]:
        header += "  端口已关闭"
    body = "\n".join(payload["lines"]) if payload["lines"] else "这段时间没有新行。"
    note = "这是给 Agent 的串口流。要下一段再调用 board_serial_read，不要让用户把日志贴回来。"
    if payload.get("dropped"):
        note = "更早的行已经不在缓冲里。\n" + note
    if payload.get("error"):
        note = str(payload["error"]) + "\n" + note
    return header + "\n" + body + "\n" + note + "\n"


def _active_project(argument: str) -> Path:
    if argument:
        return _allow(Path(argument))
    if _project is not None:
        return _project
    raw = os.environ.get("BOARDLOOP_ROOT")
    if raw and os.environ.get("BOARDLOOP_EMBED") != "1":
        return Path(raw).resolve()
    hits = scan_workspace(_scan_roots())
    if len(hits) == 1:
        return Path(hits[0]["root"])
    if not hits:
        raise ConfigError("工作区里没有 Cortex-M 工程。打开固件目录，或用 board_use 指到工程根。")
    names = "、".join(item["name"] for item in hits[:8])
    raise ConfigError(f"有多个工程：{names}。先 board_use 选一个。")


def _allow(path: Path) -> Path:
    if not str(path):
        raise ConfigError("要给工程目录")
    resolved = path.expanduser().resolve()
    if not resolved.is_dir():
        raise ConfigError(f"工程目录不存在: {resolved.name}")
    for anchor in _anchors():
        if resolved == anchor or anchor in resolved.parents:
            return resolved
    raise ConfigError("工程不在当前工作区里")


def _anchors() -> list[Path]:
    found: list[Path] = []
    for item in _scan_roots() + [Path.cwd().resolve()]:
        if item.is_dir() and item not in found:
            found.append(item)
    raw = os.environ.get("BOARDLOOP_ROOT")
    if raw:
        path = Path(raw).resolve()
        if path.is_dir() and path not in found:
            found.append(path)
    return found


def _scan_roots() -> list[Path]:
    raw = os.environ.get("BOARDLOOP_ROOT")
    if raw and os.environ.get("BOARDLOOP_EMBED") != "1":
        path = Path(raw).resolve()
        return [path] if path.is_dir() else []
    roots = _workspace_roots()
    if roots:
        return roots
    if raw:
        path = Path(raw).resolve()
        return [path] if path.is_dir() else []
    return [Path.cwd().resolve()]


def _workspace_roots() -> list[Path]:
    global _client_roots, _rpc
    if _client_roots is not None:
        return _client_roots
    _client_roots = []
    if not _roots_supported:
        return _client_roots
    _rpc += 1
    req_id = f"boardloop-roots-{_rpc}"
    _write_message({"jsonrpc": "2.0", "id": req_id, "method": "roots/list"})
    deadline = time.monotonic() + 1.5
    while time.monotonic() < deadline:
        message = _read_incoming(min(0.2, max(0.0, deadline - time.monotonic())))
        if message is None:
            continue
        if message.get("id") != req_id:
            _inbox.append(message)
            continue
        from urllib.parse import unquote, urlparse

        for item in (message.get("result") or {}).get("roots") or []:
            parsed = urlparse(str(item.get("uri") or ""))
            if parsed.scheme != "file":
                continue
            raw_path = unquote(parsed.path)
            if os.name == "nt" and len(raw_path) > 2 and raw_path[0] == "/" and raw_path[2] == ":":
                raw_path = raw_path[1:]
            path = Path(raw_path).resolve()
            if path.is_dir() and path not in _client_roots:
                _client_roots.append(path)
        break
    return _client_roots


def _read_incoming(timeout: float) -> dict | None:
    if _inbox:
        return _inbox.pop(0)
    ready, _, _ = select.select([sys.stdin], [], [], timeout)
    if not ready:
        return None
    return _read_message(sys.stdin.buffer)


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
