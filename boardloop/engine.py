"""Run doctor, build, flash, and serial against one firmware project."""

from __future__ import annotations

import glob
import os
import queue
import select
import shlex
import shutil
import signal
import subprocess
import sys
import threading
import time
import uuid
from dataclasses import dataclass
from pathlib import Path

from boardloop.chips import lookup_chip
from boardloop.choices import apply_form, form_options
from boardloop.config import ConfigError, ProjectConfig, inside, load_config
from boardloop.debug import debug_lines, gdb_binary, openocd_argv
from boardloop.parsers import parse_diagnostics, parse_memory_usage, parse_serial, parse_size_a

ACTIONS = ("doctor", "build", "flash", "serial", "loop")
_LOG_CAP = 200_000

try:
    import termios
except ImportError:  # Windows has no termios; serial uses pyserial there.
    termios = None  # type: ignore[assignment]


def _baud_flag(baud: int):
    if termios is None:
        return None
    table = {
        9600: termios.B9600,
        19200: termios.B19200,
        38400: termios.B38400,
        57600: termios.B57600,
        115200: termios.B115200,
    }
    for name, rate in (("B230400", 230400), ("B460800", 460800), ("B921600", 921600)):
        flag = getattr(termios, name, None)
        if flag is not None:
            table[rate] = flag
    return table.get(baud)


@dataclass
class CommandResult:
    code: int
    text: str
    cancelled: bool
    timed_out: bool


class Busy(Exception):
    def __init__(self, run: dict):
        super().__init__(run.get("action") or "run")
        self.run = run


class TooManyStreams(Exception):
    pass


MAX_STREAMS = 4


def probe_tools() -> dict:
    names = {
        "armGcc": "arm-none-eabi-gcc",
        "hostCc": "cc",
        "cmake": "cmake",
        "make": "make",
        "openocd": "openocd",
        "gdb": "arm-none-eabi-gdb",
        "stFlash": "st-flash",
        "objcopy": "arm-none-eabi-objcopy",
        "size": "arm-none-eabi-size",
    }
    found = {}
    for key, command in names.items():
        path = shutil.which(command)
        if key == "hostCc" and not path:
            path = shutil.which("gcc")
        found[key] = {"ok": bool(path), "path": path or ""}
    try:
        import serial  # noqa: F401

        found["pyserial"] = True
    except ImportError:
        found["pyserial"] = False
    return found


def list_ports() -> list[str]:
    try:
        from serial.tools import list_ports as listed

        devices = [item.device for item in listed.comports() if item.device]
        if devices:
            return devices
    except Exception:
        pass
    return sorted(glob.glob("/dev/ttyACM*") + glob.glob("/dev/ttyUSB*"))


class Engine:
    def __init__(self, root: Path):
        self.root = Path(root).resolve()
        self.mu = threading.Lock()
        self.stop = threading.Event()
        self.listeners: list[queue.Queue] = []
        self.proc: subprocess.Popen | None = None
        self.revision = 0
        self.last_pub = 0.0
        self.config: ProjectConfig | None = None
        self.config_error = ""
        self.toolchain = probe_tools()
        self.ports = list_ports()
        self.run: dict | None = None
        self.steps = _fresh_steps()
        self.logs = {name: "" for name in ("doctor", "build", "flash", "serial")}
        self.errors: list[dict] = []
        self.warnings: list[dict] = []
        self.memory = None
        self.serial = _fresh_serial()
        self._reload()

    def form_options(self) -> dict:
        self.ports = list_ports()
        return form_options(self.root, self.config, self.ports)

    def apply_form(self, payload: dict) -> None:
        with self.mu:
            if self.run and self.run.get("status") == "running":
                raise Busy(self.run)
        apply_form(self.root, payload)
        with self.mu:
            self._reload()
            self.ports = list_ports()
            self.revision += 1
        self._publish(force=True)

    def snapshot(self) -> dict:
        with self.mu:
            return self._view()

    def subscribe(self) -> queue.Queue:
        item: queue.Queue = queue.Queue(maxsize=8)
        with self.mu:
            if len(self.listeners) >= MAX_STREAMS:
                raise TooManyStreams()
            self.listeners.append(item)
            snap = self._view()
        self._offer(item, snap)
        return item

    def unsubscribe(self, item: queue.Queue) -> None:
        with self.mu:
            self.listeners = [listener for listener in self.listeners if listener is not item]

    def start(self, action: str, actor: str = "user") -> str:
        if action not in ACTIONS:
            raise ValueError(f"未知动作: {action}")
        if actor not in ("user", "agent", "cli"):
            actor = "user"
        with self.mu:
            if self.run and self.run.get("status") == "running":
                raise Busy(self.run)
            self.stop.clear()
            self._prepare_unlocked(action)
            run_id = uuid.uuid4().hex[:8]
            self.run = {
                "id": run_id,
                "action": action,
                "status": "running",
                "step": action if action != "loop" else "doctor",
                "actor": actor,
            }
            self.revision += 1
        self._publish(force=True)
        threading.Thread(target=self._worker, args=(action, run_id), daemon=True).start()
        return run_id

    def request_cancel(self) -> None:
        self.stop.set()
        with self.mu:
            proc = self.proc
        if proc is not None:
            _kill(proc)

    def wait(self, run_id: str, timeout: float = 900) -> dict:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            snap = self.snapshot()
            run = snap.get("run") or {}
            if run.get("id") == run_id and run.get("status") != "running":
                return snap
            time.sleep(0.1)
        raise TimeoutError("任务超时")

    def run_argv(self, argv: list[str], cwd: Path, timeout: float, channel: str) -> CommandResult:
        shown = "$ " + " ".join(shlex.quote(part) for part in argv) + "\n"
        self._append_log(channel, shown)
        if self.stop.is_set():
            return CommandResult(130, shown, True, False)
        popen_kwargs: dict = {
            "cwd": str(cwd),
            "stdout": subprocess.PIPE,
            "stderr": subprocess.STDOUT,
            "text": True,
            "errors": "replace",
            "bufsize": 1,
        }
        if os.name == "nt":
            popen_kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
        else:
            popen_kwargs["start_new_session"] = True
        try:
            proc = subprocess.Popen(argv, **popen_kwargs)
        except FileNotFoundError:
            message = shown + f"找不到命令: {argv[0]}\n"
            self._append_log(channel, f"找不到命令: {argv[0]}\n")
            return CommandResult(127, message, False, False)
        with self.mu:
            self.proc = proc
        chunks = [shown]
        timed_out = False
        cancelled = False

        def reader() -> None:
            assert proc.stdout is not None
            try:
                for line in proc.stdout:
                    chunks.append(line)
                    self._append_log(channel, line)
            except Exception as exc:  # pragma: no cover - pipe errors
                note = f"\n[boardloop] 读取输出失败: {exc}\n"
                chunks.append(note)
                self._append_log(channel, note)

        thread = threading.Thread(target=reader, daemon=True)
        thread.start()
        started = time.monotonic()
        while True:
            if self.stop.is_set():
                cancelled = True
                _kill(proc)
                break
            try:
                proc.wait(timeout=0.2)
                break
            except subprocess.TimeoutExpired:
                if time.monotonic() - started > timeout:
                    timed_out = True
                    _kill(proc)
                    break
        thread.join(timeout=2)
        if proc.stdout is not None:
            proc.stdout.close()
        with self.mu:
            if self.proc is proc:
                self.proc = None
        if self.stop.is_set():
            cancelled = True
        code = proc.returncode
        if code is None:
            code = 124 if timed_out else 130
        if timed_out:
            self._append_log(channel, f"\n[boardloop] 超时（{int(timeout)} 秒）\n")
        return CommandResult(code, "".join(chunks), cancelled, timed_out)

    def _worker(self, action: str, run_id: str) -> None:
        status = "failed"
        try:
            self._reload()
            if self.config_error:
                self._fail_current(self.config_error)
            elif self.config is None:
                self._fail_current("没有工程配置")
            else:
                self._execute(action)
                status = self._overall_status()
        except Exception as exc:
            self._fail_current(str(exc))
            status = "failed"
        self._finish(run_id, status)

    def _execute(self, action: str) -> None:
        assert self.config is not None
        if self.config.backend == "elab":
            self._execute_elab(action)
            return
        if action == "doctor":
            self._doctor()
        elif action == "build":
            self._build()
        elif action == "flash":
            self._flash()
        elif action == "serial":
            self._serial()
        elif action == "loop":
            if not self._doctor():
                self._skip("build", "flash", "serial")
                return
            if self._stopped():
                return
            if not self._build():
                self._skip("flash", "serial")
                return
            if self._stopped():
                return
            if not self._flash():
                self._skip("serial")
                return
            if self._stopped():
                return
            self._serial()

    def _execute_elab(self, action: str) -> None:
        assert self.config is not None
        from boardloop.parsers import settle_elab

        binary = _elab_bin(self.config)
        project = self.config.elab["project"]
        commands = {
            "doctor": [binary, "doctor"],
            "build": [binary, "build", "-p", project],
            "flash": [binary, "run", "--steps", "flash", "-p", project],
            "serial": [binary, "run", "--steps", "monitor", "-p", project],
            "loop": [binary, "loop", "-p", project, "-v"],
        }
        channel = "build" if action == "loop" else action
        self._begin(channel if action != "loop" else "doctor")
        result = self.run_argv(commands[action], self.config.root, 900, channel)
        if action == "loop":
            with self.mu:
                text = self.logs["build"]
                for name in ("doctor", "flash", "serial"):
                    self.logs[name] = text
        settled = settle_elab(result.text, result.code)
        with self.mu:
            self.errors = settled["errors"]
            self.warnings = settled["warnings"]
            if settled["memory"]:
                self.memory = settled["memory"]
        if result.cancelled:
            self._end(self._running_step() or channel, "cancelled", "已取消")
            return
        evidence = settled["evidence"]
        if action == "loop":
            build_status = "failed" if settled["errors"] or result.code not in (0, 2) else "ok"
            flash_status = "ok" if settled["verified"] else ("skipped" if build_status == "failed" else "ok" if result.code == 0 else "failed")
            if result.code == 0:
                serial_status = "ok"
            elif result.code == 2:
                serial_status = "inconclusive"
            elif build_status == "failed":
                serial_status = "skipped"
            else:
                serial_status = "failed"
            self._end("doctor", "ok" if result.code in (0, 2) or not settled["errors"] else "failed", "elab doctor")
            self._end("build", build_status, evidence or "elab build")
            self._end("flash", flash_status, "Verified OK" if settled["verified"] else "elab flash")
            self._end("serial", serial_status, "命中 [alive]" if settled["alive"] else "elab serial")
            return
        step_status = "cancelled" if result.cancelled else _code_status(result.code)
        self._end(action, step_status, evidence or f"退出码 {result.code}")

    def _doctor(self) -> bool:
        assert self.config is not None
        self._begin("doctor")
        self.toolchain = probe_tools()
        self.ports = list_ports()
        lines = ["工具链:"]
        for key, label in (
            ("armGcc", "arm-none-eabi-gcc"),
            ("hostCc", "主机 cc"),
            ("cmake", "cmake"),
            ("make", "make"),
            ("openocd", "openocd"),
            ("gdb", "arm-none-eabi-gdb"),
            ("stFlash", "st-flash"),
        ):
            item = self.toolchain[key]
            lines.append(f"  {label}: {item['path'] or '未找到'}")
        lines.append(f"  pyserial: {'已安装' if self.toolchain['pyserial'] else '未安装'}")
        lines.append("串口: " + (", ".join(self.ports) if self.ports else "没有枚举到"))
        lines.append("调试文件:")
        lines.extend(debug_lines(
            self.config.chip,
            self.config.debug.get("vendorCfg") or "",
            self.config.debug.get("svd") or "",
            self.toolchain["openocd"]["path"],
            self.toolchain["gdb"]["path"] or gdb_binary(),
        ))
        self._append_log("doctor", "\n".join(lines) + "\n")
        missing = self._missing_tools()
        if missing:
            self._end("doctor", "failed", "缺少 " + "、".join(missing))
            return False
        evidence = "工具链就绪"
        if self.config.target == "sim":
            evidence += " · 仿真不会烧录"
        elif not self.toolchain["openocd"]["ok"] and not self.toolchain["stFlash"]["ok"]:
            evidence += " · 没有 OpenOCD / st-flash，烧录会失败"
        self._end("doctor", "ok", evidence)
        return True

    def _missing_tools(self) -> list[str]:
        assert self.config is not None
        cfg = self.config
        missing = []
        if cfg.backend == "elab":
            try:
                _elab_bin(cfg)
            except ConfigError as exc:
                missing.append(str(exc))
            return missing
        kind = cfg.build["kind"]
        if kind == "none":
            missing.append("boardloop.json 里的 build.kind")
        elif kind == "gcc" and not self.toolchain["armGcc"]["ok"]:
            missing.append("arm-none-eabi-gcc")
        elif kind == "cmake" and not self.toolchain["cmake"]["ok"]:
            missing.append("cmake")
        elif kind == "make" and not self.toolchain["make"]["ok"]:
            missing.append("make")
        elif kind == "pio" and not (shutil.which("platformio") or shutil.which("pio")):
            missing.append("platformio")
        if cfg.target == "sim" and not self.toolchain["hostCc"]["ok"]:
            missing.append("主机 cc")
        return missing

    def _build(self) -> bool:
        assert self.config is not None
        self._begin("build")
        cfg = self.config
        if cfg.build["kind"] == "none":
            self._end("build", "failed", "没有可用的构建方式")
            return False
        if cfg.build["kind"] == "gcc":
            result, elf = self._build_gcc()
        elif cfg.build["kind"] == "cmake":
            result, elf = self._build_cmake()
        elif cfg.build["kind"] == "make":
            result, elf = self._build_make()
        elif cfg.build["kind"] == "pio":
            result, elf = self._build_pio()
        else:
            self._end("build", "failed", "没有可用的构建方式")
            return False
        if result.cancelled:
            self._end("build", "cancelled", "已取消")
            return False
        if result.timed_out:
            self._end("build", "failed", "编译超时")
            return False
        self._take_diagnostics(result.text, result.code)
        memory = parse_memory_usage(result.text)
        if memory is None and elf is not None and elf.is_file() and self.toolchain["size"]["ok"]:
            sized = self.run_argv(
                [self.toolchain["size"]["path"], "-A", "-d", str(elf)],
                cfg.root,
                20,
                "build",
            )
            memory = parse_size_a(
                sized.text,
                cfg.memory.flash_origin,
                cfg.memory.flash_size,
                cfg.memory.ram_origin,
                cfg.memory.ram_size,
            )
        if memory:
            with self.mu:
                self.memory = memory
                self.revision += 1
        if result.code != 0:
            self._end("build", "failed", _first_error(self.errors) or f"退出码 {result.code}")
            return False
        self._end("build", "ok", _memory_evidence(memory))
        return True

    def _build_gcc(self) -> tuple[CommandResult, Path | None]:
        assert self.config is not None
        cfg = self.config
        gcc = self.toolchain["armGcc"]["path"]
        if not gcc:
            text = "没有找到 arm-none-eabi-gcc。安装 STM32CubeCLT，或把 GNU Arm 工具链放进 PATH。\n"
            self._append_log("build", text)
            return CommandResult(127, text, False, False), None
        elf = inside(cfg.root, cfg.build["elf"])
        linker = inside(cfg.root, cfg.build["ld"])
        elf.parent.mkdir(parents=True, exist_ok=True)
        sources = [str(inside(cfg.root, item)) for item in cfg.build["sources"]]
        includes = [f"-I{inside(cfg.root, item)}" for item in cfg.build["includes"]]
        map_path = elf.with_suffix(".map")
        argv = [
            gcc,
            f"-mcpu={cfg.cpu}",
            "-mthumb",
            "-std=c11",
            *cfg.build["cflags"],
            *includes,
            f"-T{linker}",
            "-nostartfiles",
            "--specs=nosys.specs",
            "-Wl,--gc-sections",
            "-Wl,--print-memory-usage",
            f"-Wl,-Map,{map_path}",
            *sources,
            "-o",
            str(elf),
        ]
        return self.run_argv(argv, cfg.root, 180, "build"), elf

    def _build_cmake(self) -> tuple[CommandResult, Path | None]:
        assert self.config is not None
        cfg = self.config
        cmake = self.toolchain["cmake"]["path"] or "cmake"
        build_dir = inside(cfg.root, "build")
        argv = [cmake, "-S", str(cfg.root), "-B", str(build_dir)]
        if cfg.build["toolchain"]:
            argv.append(f"-DCMAKE_TOOLCHAIN_FILE={inside(cfg.root, cfg.build['toolchain'])}")
        configured = self.run_argv(argv, cfg.root, 180, "build")
        if configured.code != 0 or configured.cancelled:
            return configured, self._find_elf()
        built = self.run_argv([cmake, "--build", str(build_dir)], cfg.root, 600, "build")
        return built, self._find_elf()

    def _build_make(self) -> tuple[CommandResult, Path | None]:
        assert self.config is not None
        cfg = self.config
        make = self.toolchain["make"]["path"] or "make"
        directory = inside(cfg.root, cfg.build["dir"])
        jobs = min(os.cpu_count() or 1, 8)
        argv = [make, "-C", str(directory), f"-j{jobs}"]
        if cfg.build["target"]:
            argv.append(cfg.build["target"])
        return self.run_argv(argv, cfg.root, 600, "build"), self._find_elf()

    def _build_pio(self) -> tuple[CommandResult, Path | None]:
        assert self.config is not None
        cfg = self.config
        pio = shutil.which("platformio") or shutil.which("pio") or "platformio"
        argv = [pio, "run"]
        if cfg.build["target"]:
            argv += ["-e", cfg.build["target"]]
        return self.run_argv(argv, cfg.root, 900, "build"), self._find_elf()

    def _flash(self) -> bool:
        assert self.config is not None
        self._begin("flash")
        cfg = self.config
        elf = self._find_elf()
        if elf is None or not elf.is_file():
            self._end("flash", "failed", "没有 elf，先编译")
            return False
        if cfg.target == "sim":
            self._append_log("flash", f"仿真：跳过烧录，elf 在 {elf.name}\n")
            self._end("flash", "sim", "仿真：固件留在本机，没有烧进芯片")
            return True
        if self.toolchain["openocd"]["ok"]:
            program = "program " + _tcl_path(elf) + " verify reset exit"
            try:
                argv = openocd_argv(
                    self.toolchain["openocd"]["path"],
                    cfg.debug.get("interface") or cfg.flash["interface"],
                    cfg.flash["target"],
                    cfg.debug.get("vendorCfg") or "",
                    cfg.root,
                    ["adapter speed 4000", program],
                )
            except ConfigError as exc:
                self._append_log("flash", str(exc) + "\n")
                self._end("flash", "failed", str(exc)[:180])
                return False
            result = self.run_argv(argv, cfg.root, 90, "flash")
        elif self.toolchain["stFlash"]["ok"] and self.toolchain["objcopy"]["ok"]:
            binary = elf.with_suffix(".bin")
            copied = self.run_argv(
                [self.toolchain["objcopy"]["path"], "-O", "binary", str(elf), str(binary)],
                cfg.root,
                30,
                "flash",
            )
            if copied.code != 0:
                self._end("flash", "failed", "objcopy 失败")
                return False
            result = self.run_argv(
                [self.toolchain["stFlash"]["path"], "--reset", "write", str(binary), "0x08000000"],
                cfg.root,
                90,
                "flash",
            )
        else:
            self._append_log("flash", "没有 openocd，也没有 st-flash。\n")
            self._end("flash", "failed", "没有烧录工具")
            return False
        if result.cancelled:
            self._end("flash", "cancelled", "已取消")
            return False
        if result.code != 0:
            self._take_diagnostics(result.text, result.code)
            self._end("flash", "failed", _first_error(self.errors) or f"退出码 {result.code}")
            return False
        evidence = "Verified OK" if "verified" in result.text.lower() else "烧录命令退出码 0"
        self._end("flash", "ok", evidence)
        return True

    def _serial(self) -> bool:
        assert self.config is not None
        self._begin("serial")
        cfg = self.config
        if cfg.target == "sim":
            return self._serial_sim()
        return self._serial_hardware()

    def _serial_sim(self) -> bool:
        assert self.config is not None
        cfg = self.config
        if not cfg.host_sim["sources"]:
            self._end("serial", "failed", "仿真串口缺少 hostSim.sources")
            return False
        cc = self.toolchain["hostCc"]["path"]
        if not cc:
            self._end("serial", "failed", "仿真串口需要本机 cc 或 gcc")
            return False
        output = inside(cfg.root, cfg.host_sim["output"])
        output.parent.mkdir(parents=True, exist_ok=True)
        sources = [str(inside(cfg.root, item)) for item in cfg.host_sim["sources"]]
        includes = [f"-I{inside(cfg.root, item)}" for item in cfg.host_sim["includes"]]
        compiled = self.run_argv(
            [cc, "-std=c11", "-Wall", "-Wextra", *includes, *sources, "-o", str(output)],
            cfg.root,
            60,
            "serial",
        )
        if compiled.cancelled:
            self._end("serial", "cancelled", "已取消")
            return False
        if compiled.code != 0:
            self._take_diagnostics(compiled.text, compiled.code)
            self._end("serial", "failed", _first_error(self.errors) or "主机编译失败")
            return False
        ran = self.run_argv([str(output)], cfg.root, cfg.serial.timeout_sec + 5, "serial")
        return self._judge_serial(ran.text, ran.code, ran.cancelled, simulated=True)

    def _serial_hardware(self) -> bool:
        assert self.config is not None
        cfg = self.config
        try:
            port = cfg.serial.port if cfg.serial.port != "auto" else _pick_port(self.ports or list_ports())
        except ConfigError as exc:
            self._append_log("serial", str(exc) + "\n")
            self._end("serial", "failed", str(exc))
            return False
        self._append_log("serial", f"打开 {port} @ {cfg.serial.baud}\n")
        try:
            text = _capture_port(
                port,
                cfg.serial.baud,
                cfg.serial.timeout_sec,
                cfg.serial.expect,
                self.stop,
                lambda chunk: self._append_log("serial", chunk),
            )
        except (OSError, ConfigError) as exc:
            self._append_log("serial", f"{exc}\n")
            self._end("serial", "failed", str(exc))
            return False
        return self._judge_serial(text, 0, self.stop.is_set(), simulated=False)

    def _judge_serial(self, text: str, code: int, cancelled: bool, simulated: bool) -> bool:
        assert self.config is not None
        import re

        lines, wave = parse_serial(text)
        matched = re.search(self.config.serial.expect, text) is not None
        if cancelled:
            verdict, status, detail = "idle", "cancelled", "已取消"
            ok = False
        elif code not in (0, None) and not matched:
            verdict, status, detail = "failed", "failed", f"串口程序退出码 {code}"
            ok = False
        elif matched:
            verdict, status = "ok", "ok"
            detail = "命中 " + _matched_line(text, self.config.serial.expect)
            ok = True
        elif text.strip():
            verdict, status, detail = "inconclusive", "inconclusive", "有数据，但没有命中判据"
            ok = False
        else:
            verdict, status, detail = "failed", "failed", "没有读到数据"
            ok = False
        with self.mu:
            self.serial = {
                "verdict": verdict,
                "simulated": simulated,
                "detail": detail,
                "lines": lines,
                "wave": wave,
            }
            self.revision += 1
        prefix = "仿真串口" if simulated else "串口"
        self._end("serial", status, f"{prefix}：{detail}")
        return ok

    def _find_elf(self) -> Path | None:
        assert self.config is not None
        cfg = self.config
        for rel in (cfg.flash.get("elf"), cfg.build.get("elf")):
            if not rel:
                continue
            path = inside(cfg.root, rel)
            if path.is_file():
                return path
        candidates = []
        for path in self.root.rglob("*.elf"):
            resolved = path.resolve()
            if self.root == resolved or self.root in resolved.parents:
                candidates.append(resolved)
        if not candidates:
            return None
        return max(candidates, key=lambda item: item.stat().st_mtime)

    def _take_diagnostics(self, text: str, code: int) -> None:
        errors, warnings = parse_diagnostics(text)
        if code not in (0, None) and not errors:
            tail = [line.strip() for line in text.splitlines() if line.strip() and not line.startswith("$ ")]
            errors = [{
                "file": "",
                "line": 0,
                "column": 0,
                "level": "error",
                "message": tail[-1] if tail else f"退出码 {code}",
            }]
        with self.mu:
            self.errors = errors
            self.warnings = warnings
            self.revision += 1

    def _reload(self) -> None:
        try:
            self.config = load_config(self.root)
            self.config_error = ""
        except ConfigError as exc:
            self.config = None
            self.config_error = str(exc)
        self.toolchain = probe_tools()

    def _begin(self, step: str) -> None:
        with self.mu:
            if self.run:
                self.run["step"] = step
            item = _step(self.steps, step)
            item["status"] = "running"
            item["started"] = time.monotonic()
            self.revision += 1
        self._publish(force=True)

    def _end(self, step: str, status: str, evidence: str) -> None:
        with self.mu:
            item = _step(self.steps, step)
            started = item.get("started", time.monotonic())
            item["status"] = status
            item["evidence"] = evidence[:180]
            item["ms"] = int((time.monotonic() - started) * 1000)
            self.revision += 1
        self._publish(force=True)

    def _skip(self, *steps: str) -> None:
        for step in steps:
            self._end(step, "skipped", "上一步没过")

    def _fail_current(self, message: str) -> None:
        step = "doctor"
        with self.mu:
            if self.run and self.run.get("step") in ("doctor", "build", "flash", "serial"):
                step = self.run["step"]
        self._append_log(step, message + "\n")
        self._end(step, "failed", message[:180])

    def _finish(self, run_id: str, status: str) -> None:
        with self.mu:
            if self.run and self.run.get("id") == run_id:
                self.run["status"] = status
            self.revision += 1
        self._publish(force=True)

    def _overall_status(self) -> str:
        with self.mu:
            statuses = [item["status"] for item in self.steps]
            if self.stop.is_set() and "cancelled" in statuses:
                return "cancelled"
        if "failed" in statuses:
            return "failed"
        if "cancelled" in statuses:
            return "cancelled"
        if "inconclusive" in statuses:
            return "inconclusive"
        return "ok"

    def _stopped(self) -> bool:
        if not self.stop.is_set():
            return False
        step = self._running_step()
        if step:
            self._end(step, "cancelled", "已取消")
        return True

    def _running_step(self) -> str | None:
        with self.mu:
            for item in self.steps:
                if item["status"] == "running":
                    return item["id"]
        return None

    def _append_log(self, channel: str, text: str) -> None:
        listeners = None
        snap = None
        with self.mu:
            if channel not in self.logs:
                channel = "build"
            merged = self.logs[channel] + text
            if len(merged) > _LOG_CAP:
                merged = "…更早的日志已截断…\n" + merged[-(_LOG_CAP - 4000):]
            self.logs[channel] = merged
            self.revision += 1
            now = time.monotonic()
            if now - self.last_pub >= 0.12:
                self.last_pub = now
                snap = self._view()
                listeners = list(self.listeners)
        if snap is not None and listeners is not None:
            for item in listeners:
                self._offer(item, snap)

    def _prepare_unlocked(self, action: str) -> None:
        if action == "loop":
            self._reset_unlocked()
            return
        item = _step(self.steps, action)
        item["status"] = "idle"
        item["ms"] = None
        item["evidence"] = ""
        item.pop("started", None)
        self.logs[action] = ""
        self.errors = []
        self.warnings = []
        if action == "build":
            self.memory = None
        if action == "serial":
            self.serial = _fresh_serial()

    def _reset_unlocked(self) -> None:
        self.steps = _fresh_steps()
        self.logs = {name: "" for name in ("doctor", "build", "flash", "serial")}
        self.errors = []
        self.warnings = []
        self.memory = None
        self.serial = _fresh_serial()

    def _publish(self, force: bool = False) -> None:
        with self.mu:
            now = time.monotonic()
            if not force and now - self.last_pub < 0.12:
                return
            self.last_pub = now
            snap = self._view()
            listeners = list(self.listeners)
        for item in listeners:
            self._offer(item, snap)

    def _view(self) -> dict:
        cfg = self.config
        project = {
            "name": cfg.name if cfg else self.root.name,
            "chip": cfg.chip if cfg else "",
            "cpu": cfg.cpu if cfg else "",
            "target": cfg.target if cfg else "",
            "backend": cfg.backend if cfg else "",
            "discovered": bool(cfg and cfg.discovered),
            "root": str(self.root),
        }
        return {
            "revision": self.revision,
            "root": str(self.root),
            "project": project,
            "configError": self.config_error,
            "toolchain": self.toolchain,
            "hints": _hints(self.toolchain, cfg),
            "ports": list(self.ports),
            "run": dict(self.run) if self.run else None,
            "steps": [dict(item) for item in self.steps],
            "memory": self.memory,
            "logs": dict(self.logs),
            "errors": [dict(item) for item in self.errors],
            "warnings": [dict(item) for item in self.warnings],
            "serial": {
                "verdict": self.serial["verdict"],
                "simulated": self.serial["simulated"],
                "detail": self.serial["detail"],
                "lines": list(self.serial["lines"]),
                "wave": [dict(point) for point in self.serial["wave"]],
            },
        }

    @staticmethod
    def _offer(item: queue.Queue, snap: dict) -> None:
        try:
            item.put_nowait(snap)
        except queue.Full:
            try:
                item.get_nowait()
            except queue.Empty:
                pass
            try:
                item.put_nowait(snap)
            except queue.Full:
                pass


def _fresh_steps() -> list[dict]:
    return [
        {"id": "doctor", "label": "体检", "status": "idle", "ms": None, "evidence": ""},
        {"id": "build", "label": "编译", "status": "idle", "ms": None, "evidence": ""},
        {"id": "flash", "label": "烧录", "status": "idle", "ms": None, "evidence": ""},
        {"id": "serial", "label": "串口", "status": "idle", "ms": None, "evidence": ""},
    ]


def _fresh_serial() -> dict:
    return {"verdict": "idle", "simulated": False, "detail": "", "lines": [], "wave": []}


def _step(steps: list[dict], step_id: str) -> dict:
    for item in steps:
        if item["id"] == step_id:
            return item
    raise KeyError(step_id)


def _kill(proc: subprocess.Popen) -> None:
    if proc.poll() is not None:
        return
    try:
        if os.name == "nt":
            proc.terminate()
        else:
            os.killpg(proc.pid, signal.SIGTERM)
    except (ProcessLookupError, PermissionError):
        return
    try:
        proc.wait(timeout=2)
    except subprocess.TimeoutExpired:
        try:
            if os.name == "nt":
                proc.kill()
            else:
                os.killpg(proc.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass
        try:
            proc.wait(timeout=2)
        except subprocess.TimeoutExpired:
            pass


def _tcl_path(path: Path) -> str:
    text = path.resolve().as_posix()
    if any(ch in text for ch in "{}[]$\"`"):
        raise ConfigError("固件路径含有 OpenOCD 无法安全引用的字符")
    return "{" + text + "}"


def _elab_bin(cfg: ProjectConfig) -> str:
    raw = cfg.elab.get("bin") or ""
    if raw:
        path = Path(raw)
        if not path.is_file():
            raise ConfigError(f"elab.bin 不存在: {raw}")
        return str(path)
    found = shutil.which("elab")
    if not found:
        raise ConfigError("backend 是 elab，但 PATH 里没有 elab")
    return found


def _pick_port(ports: list[str]) -> str:
    if not ports:
        raise ConfigError("没有找到串口。接上板子，或在 boardloop.json 里写 serial.port")
    return ports[0]


def _capture_port(port: str, baud: int, timeout: float, expect: str, stop: threading.Event, on_chunk) -> str:
    if os.name == "nt":
        return _capture_pyserial(port, baud, timeout, expect, stop, on_chunk)
    return _capture_posix(port, baud, timeout, expect, stop, on_chunk)


def _capture_posix(port: str, baud: int, timeout: float, expect: str, stop: threading.Event, on_chunk) -> str:
    import re

    if termios is None:
        raise ConfigError("这个系统没有 termios，读串口需要 pip install pyserial")
    flag = _baud_flag(baud)
    if flag is None:
        raise ConfigError(f"不支持的波特率 {baud}")
    fd = os.open(port, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
    try:
        _raw_termios(fd, flag)
        pattern = re.compile(expect)
        buf = bytearray()
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if stop.is_set():
                break
            ready, _, _ = select.select([fd], [], [], 0.2)
            if not ready:
                continue
            try:
                chunk = os.read(fd, 4096)
            except BlockingIOError:
                continue
            if not chunk:
                continue
            buf.extend(chunk)
            on_chunk(chunk.decode("utf-8", errors="replace"))
            if pattern.search(buf.decode("utf-8", errors="replace")):
                break
            if len(buf) > 262144:
                break
        return buf.decode("utf-8", errors="replace")
    finally:
        os.close(fd)


def _raw_termios(fd: int, baud_flag: int) -> None:
    attr = termios.tcgetattr(fd)
    iflag, oflag, cflag, lflag, _ispeed, _ospeed, cc = attr
    iflag &= ~(
        termios.IGNBRK | termios.BRKINT | termios.PARMRK | termios.ISTRIP
        | termios.INLCR | termios.IGNCR | termios.ICRNL | termios.IXON
    )
    oflag &= ~termios.OPOST
    lflag &= ~(termios.ECHO | termios.ECHONL | termios.ICANON | termios.ISIG | termios.IEXTEN)
    cflag &= ~(termios.CSIZE | termios.PARENB)
    cflag |= termios.CS8 | termios.CREAD | termios.CLOCAL
    cc[termios.VMIN] = 0
    cc[termios.VTIME] = 0
    termios.tcsetattr(fd, termios.TCSANOW, [iflag, oflag, cflag, lflag, baud_flag, baud_flag, cc])


def _capture_pyserial(port: str, baud: int, timeout: float, expect: str, stop: threading.Event, on_chunk) -> str:
    import re

    try:
        import serial
    except ImportError as exc:
        raise ConfigError("Windows 上读串口需要 pip install pyserial") from exc
    pattern = re.compile(expect)
    buf = bytearray()
    deadline = time.monotonic() + timeout
    with serial.Serial(port, baud, timeout=0.2) as handle:
        while time.monotonic() < deadline:
            if stop.is_set():
                break
            chunk = handle.read(4096)
            if not chunk:
                continue
            buf.extend(chunk)
            on_chunk(chunk.decode("utf-8", errors="replace"))
            if pattern.search(buf.decode("utf-8", errors="replace")):
                break
            if len(buf) > 262144:
                break
    return buf.decode("utf-8", errors="replace")


def _hints(toolchain: dict, cfg: ProjectConfig | None) -> list[str]:
    hints = []
    if cfg and cfg.backend == "native" and cfg.build["kind"] == "gcc" and not toolchain["armGcc"]["ok"]:
        hints.append("没有 arm-none-eabi-gcc。Windows 安装 STM32CubeCLT，或把 GNU Arm 工具链放进 PATH。")
    if cfg and cfg.target == "hardware" and not toolchain["openocd"]["ok"] and not toolchain["stFlash"]["ok"]:
        hints.append("烧录需要 OpenOCD（ST-Link / CMSIS-DAP / J-Link）或 st-flash。")
    if cfg and cfg.target == "hardware" and not toolchain["pyserial"] and os.name == "nt":
        hints.append("Windows 读串口需要 pip install pyserial。")
    if cfg and cfg.target == "sim":
        hints.append("当前是仿真。接到板子时把 target 改成 hardware，并告诉 Agent 串口和下载器。")
    if cfg and cfg.target == "hardware":
        family = lookup_chip(cfg.chip)
        if family and family.needs_vendor and not cfg.debug.get("vendorCfg"):
            hints.append(
                f"{family.name} 烧录和调试要用厂家提供的 OpenOCD 目标脚本 .cfg，填到 debug.vendorCfg。"
                "OpenOCD 自带脚本往往对不上这颗料的 flash。"
            )
    return hints


def _memory_evidence(memory: dict | None) -> str:
    if not memory:
        return "编译完成"
    parts = []
    for key, label in (("flash", "FLASH"), ("ram", "RAM")):
        region = memory.get(key) or {}
        if region.get("pct") is not None:
            parts.append(f"{label} {region['pct']}%")
        elif region.get("used") is not None:
            parts.append(f"{label} {region['used']} B")
    return " · ".join(parts) if parts else "编译完成"


def _matched_line(text: str, expect: str) -> str:
    import re

    pattern = re.compile(expect)
    for raw in text.splitlines():
        line = raw.strip()
        if line and pattern.search(line):
            return line
    return "判据"


def _first_error(errors: list[dict]) -> str:
    if not errors:
        return ""
    item = errors[0]
    if item.get("file"):
        return f"{item['file']}:{item['line']}: {item['message']}"
    return str(item.get("message") or "")


def _code_status(code: int) -> str:
    if code == 0:
        return "ok"
    if code == 2:
        return "inconclusive"
    return "failed"
