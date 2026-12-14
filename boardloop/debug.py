"""OpenOCD + GDB for Cortex-M. The vendor file is their target script (.cfg)."""

from __future__ import annotations

import os
import re
import select
import shutil
import threading
import time
from pathlib import Path

from boardloop.chips import lookup_chip
from boardloop.config import ConfigError, inside

_GDB = re.compile(
    r"(?i)^(?:"
    r"bt|backtrace|where|frame|up|down|list|"
    r"info(?:\s+\S+){1,3}|"
    r"(?:p|print|x|disas|disassemble)(?:\s+\S+){0,6}|"
    r"(?:break|b|tbreak|delete|disable|enable)(?:\s+\S+){0,4}|"
    r"(?:step|s|next|n|finish|until)(?:\s+\d+)?|"
    r"(?:continue|c)|interrupt|"
    r"monitor\s+reset\s+halt|"
    r"monitor\s+halt|"
    r"monitor\s+reg|"
    r"monitor\s+targets|"
    r"monitor\s+flash\s+banks|"
    r"monitor\s+mdw(?:\s+\S+){1,2}"
    r")$"
)
_PERIPH = re.compile(r"<peripheral(?:\s[^>]*)?>(.*?)</peripheral>", re.S | re.I)
_TAG = re.compile(r"<(name|baseAddress|addressOffset|description)>\s*([^<]*?)\s*</\1>", re.I)
_INTERFACE = re.compile(r"^[A-Za-z0-9_.+-]+$")


def check_gdb_command(command: str) -> str:
    text = " ".join(str(command or "").strip().split())
    if not text or len(text) > 180 or any(ch in text for ch in "\n\r;|`!$"):
        raise ConfigError("这条调试命令不能执行")
    lowered = text.lower()
    if lowered.startswith(("shell", "python", "source", "compile", "make", "dump", "target", "file")):
        raise ConfigError("调试只接受断点、单步、寄存器、调用栈和内存读取")
    if not _GDB.match(text):
        raise ConfigError("调试只接受断点、单步、寄存器、调用栈和内存读取")
    return text


def openocd_scripts(openocd: str) -> Path | None:
    binary = Path(openocd).resolve()
    candidates = [
        binary.parent.parent / "share" / "openocd" / "scripts",
        Path("/usr/share/openocd/scripts"),
        Path("/usr/local/share/openocd/scripts"),
    ]
    for candidate in candidates:
        if (candidate / "interface").is_dir() and (candidate / "target").is_dir():
            return candidate
    return None


def resolve_vendor_file(raw: str, project: Path, suffix: str) -> Path:
    text = str(raw or "").strip().replace("\\", "/")
    if not text:
        raise ConfigError("没有填写厂家文件")
    if not text.lower().endswith(suffix):
        raise ConfigError(f"厂家文件要以 {suffix} 结尾")
    if text.startswith("/") or (len(text) > 2 and text[1] == ":"):
        path = Path(text)
    else:
        path = inside(project, text)
    if not path.is_file():
        raise ConfigError(f"找不到厂家文件: {text}")
    if path.stat().st_size > (8_000_000 if suffix == ".svd" else 262144):
        raise ConfigError("厂家文件过大")
    return path


def openocd_argv(
    openocd: str,
    interface: str,
    target: str,
    vendor: str,
    project: Path,
    commands: list[str],
) -> list[str]:
    if not _INTERFACE.match(interface):
        raise ConfigError("debug.interface / flash.interface 不合法")
    if target and not _INTERFACE.match(target):
        raise ConfigError("flash.target 不合法")
    argv = [openocd]
    scripts = openocd_scripts(openocd)
    if scripts is not None:
        argv += ["-s", str(scripts)]
    if vendor:
        path = resolve_vendor_file(vendor, project, ".cfg")
        sample = path.read_text(encoding="utf-8", errors="replace")[:3000]
        owns_interface = "interface/" in sample or "source [find interface" in sample
        if not owns_interface:
            argv += ["-f", f"interface/{interface}.cfg"]
        argv += ["-f", str(path)]
    else:
        if not target or target == "unknown":
            raise ConfigError("没有 OpenOCD 目标脚本。把厂家提供的 .cfg 填到 debug.vendorCfg")
        argv += ["-f", f"interface/{interface}.cfg", "-f", f"target/{target}.cfg"]
    for command in commands:
        if any(ch in command for ch in "\n\r"):
            raise ConfigError("OpenOCD 命令含有换行")
        argv += ["-c", command]
    return argv


def debug_lines(chip: str, vendor: str, svd: str, openocd_path: str, gdb_path: str) -> list[str]:
    family = lookup_chip(chip)
    lines = [f"  gdb: {gdb_path or '未找到 arm-none-eabi-gdb'}"]
    if vendor:
        lines.append(f"  厂家 cfg: {vendor}")
    elif family and family.openocd:
        where = "OpenOCD 自带"
        if family.needs_vendor:
            where = "只是后备，这颗料通常要用厂家 .cfg"
        lines.append(f"  目标脚本: {where} target/{family.openocd}.cfg")
    else:
        lines.append("  厂家 cfg: 未配置。OpenOCD 调试要这份目标脚本，向芯片厂家要 .cfg，填到 debug.vendorCfg")
    if svd:
        lines.append(f"  SVD: {svd}")
    else:
        lines.append("  SVD: 未配置。没有它也能断点；看外设寄存器名才要厂家的 .svd")
    if openocd_path:
        scripts = openocd_scripts(openocd_path)
        lines.append(f"  OpenOCD 脚本目录: {scripts or '没找到，仍会让 openocd 用它自己的默认路径'}")
    return lines


def load_svd(path: Path) -> list[dict]:
    text = path.read_text(encoding="utf-8", errors="replace")
    peripherals = []
    for block in _PERIPH.findall(text):
        head = re.split(r"<registers\b", block, maxsplit=1, flags=re.I)[0]
        fields = {key.lower(): value.strip() for key, value in _TAG.findall(head)}
        name = fields.get("name") or ""
        if not name or name.startswith("_"):
            continue
        registers = []
        for reg in re.findall(r"<register>(.*?)</register>", block, re.S | re.I):
            reg_fields = {key.lower(): value.strip() for key, value in _TAG.findall(reg)}
            if reg_fields.get("name"):
                registers.append(reg_fields)
            if len(registers) >= 48:
                break
        peripherals.append({
            "name": name,
            "base": fields.get("baseaddress", ""),
            "description": fields.get("description", ""),
            "registers": registers,
        })
        if len(peripherals) >= 240:
            break
    return peripherals


class DebugSession:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._lines: list[tuple[int, str, str]] = []
        self._seq = 0
        self._event = threading.Event()
        self.openocd: object | None = None
        self.gdb = None
        self.error = ""
        self.summary = ""
        self._svd: list[dict] = []
        self._port = 3333

    def start(
        self,
        *,
        project: Path,
        interface: str,
        target: str,
        vendor: str,
        svd: str,
        elf: Path | None,
        openocd: str,
        gdb: str,
        port: int,
    ) -> str:
        self.stop()
        self.error = ""
        self._port = port
        argv = openocd_argv(
            openocd,
            interface,
            target,
            vendor,
            project,
            [f"gdb_port {port}", "tcl_port disabled", "telnet_port disabled"],
        )
        self.openocd = _popen(argv, project, binary=False)
        self._pump(self.openocd)
        if not self._wait_listen(port, 8):
            tail = self._tail()
            self.stop()
            raise ConfigError("OpenOCD 没有进入调试监听。\n" + tail)
        if svd:
            self._svd = load_svd(resolve_vendor_file(svd, project, ".svd"))
        gdb_argv = [gdb, "--nx", "--quiet", "--interpreter=console"]
        if elf is not None and elf.is_file():
            gdb_argv.append(str(elf))
        self.gdb = _popen(gdb_argv, project, binary=True)
        self._read_gdb(5)
        script = [
            "set pagination off",
            "set confirm off",
            f"target extended-remote 127.0.0.1:{port}",
            "monitor reset halt",
        ]
        chunks = [self._gdb_raw(item, 6) for item in script]
        symbol = elf.name if elf is not None and elf.is_file() else "没有 elf，调用栈没有符号"
        vendor_note = "厂家 cfg" if vendor else f"OpenOCD 自带 target/{target}.cfg"
        self.summary = f"调试已挂上（{vendor_note}，{symbol}）"
        return self.summary + "\n" + "\n".join(chunk.strip() for chunk in chunks if chunk.strip())

    def command(self, command: str) -> str:
        text = " ".join(command.strip().split())
        lowered = text.lower()
        if lowered == "svd" or lowered.startswith("svd "):
            return self._svd_text(text[3:].strip())
        if self.gdb is None or self.gdb.poll() is not None:
            raise ConfigError("调试还没开始。先 board_debug_start")
        checked = check_gdb_command(text)
        if checked.lower() in ("c", "continue"):
            timer = threading.Timer(2.5, self._interrupt)
            timer.daemon = True
            timer.start()
            try:
                return self._gdb_raw(checked, 5)
            finally:
                timer.cancel()
        return self._gdb_raw(checked, 8)

    def read(self, cursor: int, wait_ms: int, max_lines: int) -> dict:
        wait_ms = max(0, min(int(wait_ms), 4000))
        max_lines = max(1, min(int(max_lines), 40))
        cursor = max(0, int(cursor))
        deadline = time.monotonic() + wait_ms / 1000
        while True:
            with self._lock:
                fresh = [(seq, source, line) for seq, source, line in self._lines if seq > cursor]
            if fresh or wait_ms == 0 or time.monotonic() >= deadline:
                break
            self._event.wait(timeout=max(0.0, min(0.2, deadline - time.monotonic())))
            self._event.clear()
        chunk = fresh[:max_lines]
        next_cursor = chunk[-1][0] if chunk else cursor
        return {
            "cursor": next_cursor,
            "lines": [f"{source}: {line}" for _, source, line in chunk],
            "open": self.gdb is not None and self.gdb.poll() is None,
        }

    def stop(self) -> None:
        gdb = self.gdb
        openocd = self.openocd
        self.gdb = None
        self.openocd = None
        _stop_proc(gdb)
        _stop_proc(openocd)
        self.summary = ""

    def _svd_text(self, name: str) -> str:
        if not self._svd:
            return "没有加载 SVD。把厂家的 .svd 填到 debug.svd 后再 board_debug_start。\n"
        if not name:
            shown = ", ".join(item["name"] for item in self._svd[:60])
            extra = f"\n…共 {len(self._svd)} 个" if len(self._svd) > 60 else ""
            return "外设: " + shown + extra + "\n"
        for item in self._svd:
            if item["name"].lower() == name.lower():
                lines = [f"{item['name']} @ {item['base']} {item['description']}".rstrip()]
                for reg in item["registers"][:40]:
                    lines.append(f"  {reg.get('name')} +{reg.get('addressoffset', '')} {reg.get('description', '')}".rstrip())
                return "\n".join(lines) + "\n"
        return f"SVD 里没有 {name}\n"

    def _gdb_raw(self, command: str, timeout: float) -> str:
        assert self.gdb is not None and self.gdb.stdin is not None
        self.gdb.stdin.write((command + "\n").encode())
        self.gdb.stdin.flush()
        return self._read_gdb(timeout)

    def _read_gdb(self, timeout: float) -> str:
        assert self.gdb is not None and self.gdb.stdout is not None
        fd = self.gdb.stdout.fileno()
        buf = bytearray()
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self.gdb.poll() is not None:
                break
            ready, _, _ = select.select([fd], [], [], 0.1)
            if not ready:
                continue
            chunk = os.read(fd, 4096)
            if not chunk:
                break
            buf.extend(chunk)
            if buf.endswith(b"(gdb) ") or b"\n(gdb) " in buf[-16:]:
                break
        text = buf.decode("utf-8", errors="replace")
        text = text.replace("(gdb) ", "").strip()
        if text:
            self._push("gdb", text)
        return text

    def _interrupt(self) -> None:
        gdb = self.gdb
        if gdb is None or gdb.poll() is not None or gdb.stdin is None:
            return
        try:
            gdb.stdin.write(b"\x03")
            gdb.stdin.flush()
        except OSError:
            return

    def _wait_listen(self, port: int, timeout: float) -> bool:
        assert self.openocd is not None
        deadline = time.monotonic() + timeout
        needle = f"Listening on port {port}"
        while time.monotonic() < deadline:
            if self.openocd.poll() is not None:
                return False
            if needle in self._tail():
                return True
            self._event.wait(0.1)
            self._event.clear()
        return needle in self._tail()

    def _pump(self, proc) -> None:
        source = "openocd" if proc is self.openocd else "gdb"

        def reader() -> None:
            assert proc.stdout is not None
            for raw in iter(proc.stdout.readline, ""):
                self._push(source, raw.rstrip("\n"))
            self._event.set()

        threading.Thread(target=reader, daemon=True).start()

    def _push(self, source: str, line: str) -> None:
        if not line.strip():
            return
        with self._lock:
            self._seq += 1
            self._lines.append((self._seq, source, line[:500]))
            if len(self._lines) > 2000:
                self._lines = self._lines[-2000:]
        self._event.set()

    def _tail(self) -> str:
        with self._lock:
            rows = [line for _, source, line in self._lines if source == "openocd"]
        return "\n".join(rows[-20:])


def _popen(argv: list[str], cwd: Path, binary: bool):
    import subprocess

    kwargs = {
        "cwd": str(cwd),
        "stdin": subprocess.PIPE,
        "stdout": subprocess.PIPE,
        "stderr": subprocess.STDOUT,
        "bufsize": 0 if binary else 1,
        "start_new_session": os.name != "nt",
    }
    if binary:
        return subprocess.Popen(argv, **kwargs)
    return subprocess.Popen(argv, text=True, errors="replace", **kwargs)


def _stop_proc(proc) -> None:
    if proc is None or proc.poll() is not None:
        return
    try:
        if os.name == "nt":
            proc.terminate()
        else:
            os.killpg(proc.pid, 15)
    except (ProcessLookupError, PermissionError, OSError):
        return
    try:
        proc.wait(timeout=2)
    except Exception:
        try:
            proc.kill()
        except (ProcessLookupError, PermissionError, OSError):
            pass


def find_elf(project: Path) -> Path | None:
    newest: Path | None = None
    newest_mtime = -1.0
    for path in project.rglob("*.elf"):
        if any(part in {".git", "node_modules", ".next"} for part in path.parts):
            continue
        try:
            mtime = path.stat().st_mtime
        except OSError:
            continue
        if mtime > newest_mtime:
            newest = path
            newest_mtime = mtime
    return newest


def gdb_binary() -> str:
    return shutil.which("arm-none-eabi-gdb") or ""
