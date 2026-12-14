"""Load and check a firmware project's boardloop.json."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path

from boardloop.chips import cpu_of, lookup_chip, memory_of


class ConfigError(Exception):
    """The project file, or a discovered project, cannot be run safely."""


_TOKEN = re.compile(r"^[A-Za-z0-9_.+-]+$")
_CPU = re.compile(r"^[a-z0-9-]+$")
_REL = re.compile(r"^[A-Za-z0-9_./+-]+$")
_PORT = re.compile(
    r"^(auto|COM\d{1,3}"
    r"|/dev/tty(?:ACM|USB|S|AMA)\d+"
    r"|/dev/(?:tty|cu)\.[A-Za-z0-9._-]+"
    r"|/dev/pts/\d+)$"
)


@dataclass
class MemorySpec:
    flash_origin: int = 0x08000000
    flash_size: int = 0
    ram_origin: int = 0x20000000
    ram_size: int = 0


@dataclass
class SerialSpec:
    port: str = "auto"
    baud: int = 115200
    expect: str = r"\[alive\]"
    timeout_sec: float = 8.0


@dataclass
class ProjectConfig:
    root: Path
    name: str
    chip: str
    cpu: str
    target: str
    backend: str
    memory: MemorySpec
    build: dict
    host_sim: dict
    flash: dict
    serial: SerialSpec
    debug: dict = field(default_factory=dict)
    elab: dict = field(default_factory=dict)
    discovered: bool = False


def load_config(root: Path) -> ProjectConfig:
    root = root.resolve()
    if not root.is_dir():
        raise ConfigError(f"工程目录不存在: {root}")
    path = root / "boardloop.json"
    if path.is_file():
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise ConfigError(f"boardloop.json 不是合法 JSON: {exc}") from exc
        if not isinstance(raw, dict):
            raise ConfigError("boardloop.json 的顶层必须是对象")
        return _from_mapping(root, raw, discovered=False)
    return _discover(root)


def _discover(root: Path) -> ProjectConfig:
    chip = "未知芯片"
    for ioc in sorted(root.glob("*.ioc")):
        text = ioc.read_text(encoding="utf-8", errors="replace")
        match = re.search(r"^Mcu\.CPN=(.+)$", text, re.M)
        if match:
            chip = match.group(1).strip()
            break
    build: dict = {"kind": "none"}
    cmake = root / "CMakeLists.txt"
    makefile = root / "Makefile"
    if cmake.is_file() and "arm-none-eabi" in cmake.read_text(encoding="utf-8", errors="replace"):
        build = {"kind": "cmake"}
    elif makefile.is_file() and "arm-none-eabi" in makefile.read_text(encoding="utf-8", errors="replace"):
        build = {"kind": "make", "dir": "."}
    memory = _memory_for_chip(chip)
    raw = {
        "name": root.name,
        "chip": chip,
        "cpu": cpu_of(chip, "cortex-m"),
        "target": "hardware",
        "build": build,
        "memory": {
            "flashOrigin": memory.flash_origin,
            "flashSize": memory.flash_size,
            "ramOrigin": memory.ram_origin,
            "ramSize": memory.ram_size,
        },
    }
    return _from_mapping(root, raw, discovered=True)


def _from_mapping(root: Path, raw: dict, discovered: bool) -> ProjectConfig:
    name = str(raw.get("name") or root.name)
    if not _TOKEN.match(name):
        raise ConfigError("name 只能包含字母、数字、点、下划线和短横线")
    chip = str(raw.get("chip") or "未知芯片")
    if len(chip) > 64 or any(ch in chip for ch in "\n\r/\\"):
        raise ConfigError("chip 不合法")
    cpu = str(raw.get("cpu") or cpu_of(chip, "cortex-m"))
    if not _CPU.match(cpu):
        raise ConfigError("cpu 不合法")
    target = str(raw.get("target") or "hardware")
    if target not in ("sim", "hardware"):
        raise ConfigError("target 只能是 sim 或 hardware")
    backend = str(raw.get("backend") or "native")
    if backend not in ("native", "elab"):
        raise ConfigError("backend 只能是 native 或 elab")
    memory = _memory(raw.get("memory") or {}, chip)
    default_build = {"kind": "none"} if backend == "elab" else {"kind": "gcc"}
    build = _build(raw.get("build") or default_build)
    host_sim = _host_sim(raw.get("hostSim") or {})
    flash = _flash(raw.get("flash") or {}, chip)
    serial = _serial(raw.get("serial") or {})
    debug = _debug(raw.get("debug") or {})
    elab = _elab(raw.get("elab") or {})
    if backend == "elab" and not elab.get("project"):
        raise ConfigError("elab 后端需要 elab.project")
    return ProjectConfig(
        root=root,
        name=name,
        chip=chip,
        cpu=cpu,
        target=target,
        backend=backend,
        memory=memory,
        build=build,
        host_sim=host_sim,
        flash=flash,
        serial=serial,
        debug=debug,
        elab=elab,
        discovered=discovered,
    )


def _memory_for_chip(chip: str) -> MemorySpec:
    _origin, flash, ram = memory_of(chip)
    return MemorySpec(flash_size=flash, ram_size=ram)


def _memory(raw: dict, chip: str) -> MemorySpec:
    if not isinstance(raw, dict):
        raise ConfigError("memory 必须是对象")
    base = _memory_for_chip(chip)
    spec = MemorySpec(
        flash_origin=_addr(raw.get("flashOrigin"), base.flash_origin),
        flash_size=_size(raw.get("flashSize"), base.flash_size),
        ram_origin=_addr(raw.get("ramOrigin"), base.ram_origin),
        ram_size=_size(raw.get("ramSize"), base.ram_size),
    )
    return spec


def _addr(value, default: int) -> int:
    if value is None or value == "":
        return default
    if isinstance(value, int):
        number = value
    elif isinstance(value, str):
        number = int(value, 0)
    else:
        raise ConfigError("地址必须是整数或十六进制字符串")
    if number < 0 or number > 0xFFFFFFFF:
        raise ConfigError("地址超出 32 位范围")
    return number


def _size(value, default: int) -> int:
    if value is None or value == "":
        return default
    if isinstance(value, str) and value.lower().endswith("k"):
        number = int(value[:-1], 0) * 1024
    elif isinstance(value, str):
        number = int(value, 0)
    elif isinstance(value, int):
        number = value
    else:
        raise ConfigError("容量必须是整数")
    if number < 0 or number > 16 * 1024 * 1024:
        raise ConfigError("容量不在合理范围内")
    return number


def _build(raw: dict) -> dict:
    if not isinstance(raw, dict):
        raise ConfigError("build 必须是对象")
    kind = str(raw.get("kind") or "gcc")
    if kind not in ("gcc", "cmake", "make", "pio", "none"):
        raise ConfigError("build.kind 只能是 gcc、cmake、make、pio 或 none")
    cflags = []
    for flag in raw.get("cflags") or []:
        text = str(flag)
        if not _safe_cflag(text):
            raise ConfigError(f"不允许的编译参数: {text}")
        cflags.append(text)
    data = {
        "kind": kind,
        "sources": _rel_list(raw.get("sources") or []),
        "includes": _rel_list(raw.get("includes") or []),
        "ld": _rel(raw.get("ld") or "stm32f103.ld") if kind == "gcc" else "",
        "elf": _rel(raw.get("elf") or "build/firmware.elf"),
        "cflags": cflags,
        "dir": _rel(raw.get("dir") or "."),
        "target": str(raw.get("target") or ""),
        "toolchain": _rel(raw.get("toolchain") or "") if raw.get("toolchain") else "",
    }
    if data["target"] and not _TOKEN.match(data["target"]):
        raise ConfigError("build.target 不合法")
    if kind == "gcc" and not data["sources"]:
        raise ConfigError("gcc 构建需要 sources")
    return data


def _host_sim(raw: dict) -> dict:
    if not isinstance(raw, dict):
        raise ConfigError("hostSim 必须是对象")
    if not raw:
        return {"sources": [], "includes": [], "output": "build/firmware_host"}
    return {
        "sources": _rel_list(raw.get("sources") or []),
        "includes": _rel_list(raw.get("includes") or []),
        "output": _rel(raw.get("output") or "build/firmware_host"),
    }


def _flash(raw: dict, chip: str) -> dict:
    if not isinstance(raw, dict):
        raise ConfigError("flash 必须是对象")
    family = lookup_chip(chip)
    interface = str(raw.get("interface") or "stlink")
    target = str(raw.get("target") or (family.openocd if family and family.openocd else "unknown"))
    if not _TOKEN.match(interface) or not _TOKEN.match(target):
        raise ConfigError("flash.interface / flash.target 只能是 OpenOCD 脚本名")
    elf = str(raw.get("elf") or "")
    return {
        "interface": interface,
        "target": target,
        "elf": _rel(elf) if elf else "",
    }


def _serial(raw: dict) -> SerialSpec:
    if not isinstance(raw, dict):
        raise ConfigError("serial 必须是对象")
    port = str(raw.get("port") or "auto")
    if not _PORT.match(port):
        raise ConfigError("serial.port 只能是 auto、COMx 或 /dev/tty*")
    baud = int(raw.get("baud") or 115200)
    if baud < 300 or baud > 2_000_000:
        raise ConfigError("波特率超出范围")
    expect = str(raw.get("expect") or r"\[alive\]")
    if len(expect) > 120:
        raise ConfigError("serial.expect 过长")
    try:
        re.compile(expect)
    except re.error as exc:
        raise ConfigError(f"serial.expect 不是合法正则: {exc}") from exc
    timeout = float(raw.get("timeoutSec") or 8)
    if timeout < 1 or timeout > 120:
        raise ConfigError("serial.timeoutSec 需要在 1 到 120 之间")
    return SerialSpec(port=port, baud=baud, expect=expect, timeout_sec=timeout)


def _debug(raw: dict) -> dict:
    if not isinstance(raw, dict):
        raise ConfigError("debug 必须是对象")
    vendor = str(raw.get("vendorCfg") or "")
    svd = str(raw.get("svd") or "")
    if vendor:
        vendor = _vendor_path(vendor, ".cfg")
    if svd:
        svd = _vendor_path(svd, ".svd")
    interface = str(raw.get("interface") or "")
    if interface and not _TOKEN.match(interface):
        raise ConfigError("debug.interface 不合法")
    return {"vendorCfg": vendor, "svd": svd, "interface": interface}


def _vendor_path(value: str, suffix: str) -> str:
    text = str(value).strip().replace("\\", "/")
    if any(ch in text for ch in "\n\r\0"):
        raise ConfigError("厂家文件路径不合法")
    if not text.lower().endswith(suffix):
        raise ConfigError(f"厂家文件要以 {suffix} 结尾")
    if text.startswith("/") or (len(text) > 2 and text[1] == ":"):
        return text
    return _rel(text)


def _elab(raw: dict) -> dict:
    if not isinstance(raw, dict):
        raise ConfigError("elab 必须是对象")
    project = str(raw.get("project") or "")
    if project and not _TOKEN.match(project):
        raise ConfigError("elab.project 不合法")
    binary = str(raw.get("bin") or "")
    if binary and any(ch in binary for ch in "\n\r"):
        raise ConfigError("elab.bin 不合法")
    return {"project": project, "bin": binary}


def _rel(value: str) -> str:
    text = str(value).replace("\\", "/")
    if not text or text.startswith("/") or text.startswith("../") or "/../" in f"/{text}/":
        raise ConfigError(f"路径必须留在工程目录内: {value}")
    if not _REL.match(text):
        raise ConfigError(f"路径含有不允许的字符: {value}")
    return text


def _rel_list(values) -> list[str]:
    if not isinstance(values, list):
        raise ConfigError("sources / includes 必须是数组")
    if len(values) > 500:
        raise ConfigError("源文件列表过长")
    return [_rel(item) for item in values]


def _safe_cflag(flag: str) -> bool:
    if len(flag) > 80 or not re.match(r"^-[A-Za-z0-9][A-Za-z0-9_=+.,-]*$", flag):
        return False
    if flag.startswith("-O"):
        return True
    lowered = flag.lower()
    banned = ("-i", "-t", "-wl", "-l", "-include")
    if flag.startswith("-o") or any(lowered.startswith(item) for item in banned):
        return False
    return True


def inside(root: Path, rel: str) -> Path:
    path = (root / rel).resolve()
    if path != root and root not in path.parents:
        raise ConfigError(f"路径逃出工程目录: {rel}")
    return path
