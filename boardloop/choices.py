"""Menu choices for the cockpit. The user picks these; the JSON file is written for them."""

from __future__ import annotations

import json
from pathlib import Path

from boardloop.chips import cpu_of, lookup_chip, memory_of
from boardloop.config import ConfigError, ProjectConfig, load_config
from boardloop.follow import check_port
from boardloop.scan import _vendor_files, describe_project

PARTS: tuple[tuple[str, str], ...] = (
    ("STM32F030C8", "STM32F030"),
    ("STM32F103C8", "STM32F103C8（蓝丸）"),
    ("STM32F103CB", "STM32F103CB"),
    ("STM32F103RB", "STM32F103RB"),
    ("STM32F103RC", "STM32F103RC"),
    ("STM32F303CC", "STM32F303"),
    ("STM32F401CC", "STM32F401CC"),
    ("STM32F407VG", "STM32F407VG"),
    ("STM32F407ZG", "STM32F407ZG"),
    ("STM32F411CE", "STM32F411CE"),
    ("STM32F429ZI", "STM32F429ZI"),
    ("STM32F746ZG", "STM32F746"),
    ("STM32G031K8", "STM32G031"),
    ("STM32G474RE", "STM32G474"),
    ("STM32H743ZI", "STM32H743"),
    ("STM32L476RG", "STM32L476"),
    ("STM32U575ZI", "STM32U575"),
    ("GD32F103C8", "GD32F103C8"),
    ("GD32F303CC", "GD32F303CC"),
    ("GD32F407VG", "GD32F407"),
    ("GD32E230C8", "GD32E230"),
    ("AT32F403ACGT7", "AT32F403A"),
    ("nRF52832", "nRF52832"),
    ("nRF52840", "nRF52840"),
    ("LPC1768", "LPC1768"),
    ("TM4C123GH6PM", "TM4C123"),
)

MODES = (("hardware", "接到板子上"), ("sim", "只在电脑上仿真"))
BUILDS = (
    ("auto", "自动看工程"),
    ("cmake", "CMake"),
    ("make", "Makefile"),
    ("pio", "PlatformIO"),
    ("gcc", "沿用工程里的源文件"),
)
INTERFACES = (("stlink", "ST-Link"), ("cmsis-dap", "CMSIS-DAP"), ("jlink", "J-Link"))
BAUDS = (9600, 19200, 38400, 57600, 115200, 230400, 460800, 921600)
EXPECTS = (
    ("alive", "看到 [alive]", r"\[alive\]"),
    ("ready", "看到 ready", "ready"),
    ("ok", "看到 OK", r"\bOK\b"),
    ("boot", "看到 boot", "boot"),
)


def form_options(root: Path, cfg: ProjectConfig | None, ports: list[str]) -> dict:
    known = {value for value, _label in PARTS}
    chips = [_chip(value, label) for value, label in PARTS]
    if cfg and cfg.chip and cfg.chip not in known:
        chips.insert(0, _chip(cfg.chip, cfg.chip))
    vendor_files, svd_files = _vendor_files(root)
    current = _current(cfg, vendor_files, svd_files, ports)
    expects = [{"value": value, "label": label} for value, label, _pattern in EXPECTS]
    if current["expect"] == "keep":
        expects.append({"value": "keep", "label": "沿用现在的判据"})
    if current["port"] not in ports and current["port"] != "auto":
        ports = [current["port"], *ports]
    return {
        "chips": chips,
        "modes": [{"value": value, "label": label} for value, label in MODES],
        "builds": [{"value": value, "label": label} for value, label in BUILDS],
        "interfaces": [{"value": value, "label": label} for value, label in INTERFACES],
        "bauds": list(BAUDS),
        "expects": expects,
        "ports": ["auto", *[item for item in ports if item != "auto"]],
        "vendorCfgs": vendor_files,
        "svds": svd_files,
        "current": current,
    }


def apply_form(root: Path, payload: dict) -> None:
    if not isinstance(payload, dict):
        raise ConfigError("配置要是一组选项")
    existing = _read_existing(root)
    chip = str(payload.get("chip") or "")
    allowed = {value for value, _label in PARTS}
    if existing.get("chip"):
        allowed.add(str(existing["chip"]))
    if chip not in allowed or lookup_chip(chip) is None:
        raise ConfigError("请从菜单里选一颗芯片")
    target = str(payload.get("target") or "")
    if target not in {value for value, _label in MODES}:
        raise ConfigError("请选择接到板子还是只在电脑上仿真")
    build_choice = str(payload.get("build") or "auto")
    if build_choice not in {value for value, _label in BUILDS}:
        raise ConfigError("请从菜单里选构建方式")
    interface = str(payload.get("interface") or "stlink")
    if interface not in {value for value, _label in INTERFACES}:
        raise ConfigError("请从菜单里选下载器")
    try:
        baud = int(payload.get("baud") or 115200)
    except (TypeError, ValueError) as exc:
        raise ConfigError("请从菜单里选波特率") from exc
    if baud not in BAUDS:
        raise ConfigError("请从菜单里选波特率")
    expect_id = str(payload.get("expect") or "alive")
    if expect_id == "keep":
        pattern = str((_read_existing(root).get("serial") or {}).get("expect") or r"\[alive\]")
    else:
        pattern = next((item[2] for item in EXPECTS if item[0] == expect_id), "")
    if not pattern:
        raise ConfigError("请从菜单里选串口要看到的字")
    port = str(payload.get("port") or "auto")
    if port != "auto":
        check_port(port)
    vendor_files, svd_files = _vendor_files(root)
    vendor = _picked_file(payload.get("vendorCfg"), vendor_files, "厂家脚本")
    svd = _picked_file(payload.get("svd"), svd_files, "SVD")
    family = lookup_chip(chip)
    assert family is not None
    origin, flash, ram = memory_of(chip)
    data = {
        "name": _keep_name(existing, root),
        "chip": chip,
        "cpu": cpu_of(chip),
        "target": target,
        "memory": {
            "flashOrigin": f"0x{origin:08X}",
            "flashSize": flash,
            "ramOrigin": "0x20000000",
            "ramSize": ram,
        },
        "build": _build_section(root, existing, build_choice),
        "flash": {
            "interface": interface,
            "target": family.openocd or "unknown",
            "elf": _keep_elf(existing),
        },
        "serial": {
            "port": port,
            "baud": baud,
            "expect": pattern,
            "timeoutSec": _keep_timeout(existing),
        },
        "debug": {"interface": interface, "vendorCfg": vendor, "svd": svd},
    }
    if isinstance(existing.get("hostSim"), dict) and existing["hostSim"]:
        data["hostSim"] = existing["hostSim"]
    if existing.get("backend") in ("native", "elab"):
        data["backend"] = existing["backend"]
    if isinstance(existing.get("elab"), dict) and existing["elab"]:
        data["elab"] = existing["elab"]
    path = root / "boardloop.json"
    previous = path.read_text(encoding="utf-8") if path.is_file() else None
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    try:
        load_config(root)
    except ConfigError:
        if previous is None:
            path.unlink(missing_ok=True)
        else:
            path.write_text(previous, encoding="utf-8")
        raise


def _chip(value: str, label: str) -> dict:
    family = lookup_chip(value)
    return {
        "value": value,
        "label": label,
        "cpu": family.cpu if family else "",
        "needsVendor": bool(family and family.needs_vendor),
    }


def _current(cfg: ProjectConfig | None, vendor_files: list[str], svd_files: list[str], ports: list[str]) -> dict:
    if cfg is None:
        return {
            "chip": "STM32F103C8",
            "target": "hardware",
            "build": "auto",
            "interface": "stlink",
            "port": "auto",
            "baud": 115200,
            "expect": "alive",
            "vendorCfg": "",
            "svd": "",
        }
    expect = "keep"
    for key, _label, pattern in EXPECTS:
        if cfg.serial.expect == pattern:
            expect = key
            break
    build = cfg.build["kind"] if not cfg.discovered else "auto"
    if build not in {value for value, _label in BUILDS}:
        build = "auto"
    interface = cfg.debug.get("interface") or cfg.flash.get("interface") or "stlink"
    if interface not in {value for value, _label in INTERFACES}:
        interface = "stlink"
    port = cfg.serial.port if cfg.serial.port == "auto" or cfg.serial.port in ports else cfg.serial.port
    vendor = cfg.debug.get("vendorCfg") or ""
    if vendor not in vendor_files:
        vendor = ""
    svd = cfg.debug.get("svd") or ""
    if svd not in svd_files:
        svd = ""
    baud = cfg.serial.baud if cfg.serial.baud in BAUDS else 115200
    return {
        "chip": cfg.chip or "STM32F103C8",
        "target": cfg.target,
        "build": build,
        "interface": interface,
        "port": port,
        "baud": baud,
        "expect": expect,
        "vendorCfg": vendor,
        "svd": svd,
    }


def _build_section(root: Path, existing: dict, choice: str) -> dict:
    current = existing.get("build") if isinstance(existing.get("build"), dict) else {}
    if choice == "gcc":
        if current.get("kind") == "gcc" and current.get("sources"):
            return current
        raise ConfigError("这个工程没有列好源文件。请改选「自动看工程」、CMake 或 Makefile。")
    if choice == "auto":
        info = describe_project(root) or {}
        detected = info.get("build") or ""
        if detected in ("cmake", "make", "pio"):
            return {"kind": detected, "dir": ".", "target": ""}
        if current.get("kind") == "gcc" and current.get("sources"):
            return current
        return {"kind": "none", "dir": ".", "target": ""}
    return {"kind": choice, "dir": str(current.get("dir") or "."), "target": str(current.get("target") or "")}


def _picked_file(value, known: list[str], label: str) -> str:
    text = str(value or "")
    if text in ("", "none"):
        return ""
    if text not in known:
        raise ConfigError(f"菜单里没有这份{label}。先把文件放进工程目录，再刷新菜单。")
    return text


def _read_existing(root: Path) -> dict:
    path = root / "boardloop.json"
    if not path.is_file():
        return {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return {}
    return raw if isinstance(raw, dict) else {}


def _keep_name(existing: dict, root: Path) -> str:
    name = str(existing.get("name") or root.name)
    if name and all(ch.isalnum() or ch in "._+-" for ch in name):
        return name
    return root.name


def _keep_elf(existing: dict) -> str:
    flash = existing.get("flash") if isinstance(existing.get("flash"), dict) else {}
    build = existing.get("build") if isinstance(existing.get("build"), dict) else {}
    return str(flash.get("elf") or build.get("elf") or "build/firmware.elf")


def _keep_timeout(existing: dict) -> float:
    serial = existing.get("serial") if isinstance(existing.get("serial"), dict) else {}
    try:
        timeout = float(serial.get("timeoutSec") or 8)
    except (TypeError, ValueError):
        return 8
    if timeout < 1 or timeout > 120:
        return 8
    if timeout == int(timeout):
        return int(timeout)
    return timeout
