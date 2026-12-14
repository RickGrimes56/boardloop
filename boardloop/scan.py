"""Find Cortex-M projects and vendor OpenOCD / SVD files inside a workspace."""

from __future__ import annotations

import json
import re
from pathlib import Path

from boardloop.chips import lookup_chip

_SKIP = {
    ".git",
    ".next",
    "node_modules",
    "build",
    "out",
    "dist",
    "CMakeFiles",
    "__pycache__",
}
_CPU = re.compile(r"-mcpu=(cortex-m[0-9]+(?:plus)?)", re.I)
_IOC_CHIP = re.compile(r"^Mcu\.(?:CPN|Name)=(.+)$", re.M)
_IOC_CORE = re.compile(r"^Mcu\.Core=.*Cortex-M", re.I | re.M)


def scan_workspace(roots: list[Path]) -> list[dict]:
    found: list[dict] = []
    seen: set[Path] = set()
    for root in roots:
        root = root.resolve()
        if not root.is_dir():
            continue
        for project in _candidates(root, 4):
            if project in seen:
                continue
            described = describe_project(project)
            if described is None:
                continue
            seen.add(project)
            found.append(described)
    return found


def describe_project(project: Path) -> dict | None:
    project = project.resolve()
    chip = ""
    cpu = ""
    build = "none"
    texts: list[str] = []
    ioc = _first(project, "*.ioc")
    if ioc is not None:
        sample = _read(ioc)
        texts.append(sample)
        match = _IOC_CHIP.search(sample)
        if match:
            chip = match.group(1).strip()
        if _IOC_CORE.search(sample):
            cpu = cpu or "cortex-m"
    if (project / "CMakeLists.txt").is_file():
        sample = _read(project / "CMakeLists.txt")
        texts.append(sample)
        if _arm(sample):
            build = "cmake"
    if build == "none" and (project / "Makefile").is_file():
        sample = _read(project / "Makefile")
        texts.append(sample)
        if _arm(sample):
            build = "make"
    if (project / "platformio.ini").is_file():
        sample = _read(project / "platformio.ini")
        texts.append(sample)
        if "ststm32" in sample or "nordicnrf52" in sample or "cortex-m" in sample.lower():
            build = "pio"
    if (project / "boardloop.json").is_file():
        build = build if build != "none" else "boardloop"
        try:
            raw = json.loads((project / "boardloop.json").read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            raw = {}
        if isinstance(raw, dict):
            chip = chip or str(raw.get("chip") or "")
            cpu = cpu or str(raw.get("cpu") or "")
    keil = _first(project, "*.uvprojx") or _first(project, "*.uvproj")
    if keil is not None and build == "none":
        texts.append(_read(keil))
        build = "keil"
    blob = "\n".join(texts)
    cpu_match = _CPU.search(blob)
    if cpu_match:
        cpu = cpu_match.group(1).lower()
    if not chip:
        chip = _chip_token(blob)
    family = lookup_chip(chip) if chip else None
    if family and (not cpu or cpu == "cortex-m"):
        cpu = family.cpu
    cortex = cpu.startswith("cortex-m") or family is not None or (project / "boardloop.json").is_file()
    if not cortex:
        return None
    if build == "none" and not (project / "boardloop.json").is_file() and ioc is None:
        return None
    vendor, svd = _vendor_files(project)
    return {
        "name": project.name,
        "root": str(project),
        "chip": chip or (family.name if family else "未知 Cortex-M"),
        "cpu": cpu or "cortex-m",
        "build": build,
        "openocd": family.openocd if family else "",
        "needsVendor": bool(family and family.needs_vendor),
        "vendorCfg": vendor,
        "svd": svd,
    }


def _candidates(root: Path, depth: int):
    if _looks(root):
        yield root
    if depth <= 0:
        return
    try:
        children = list(root.iterdir())
    except OSError:
        return
    for child in children:
        if not child.is_dir() or child.name in _SKIP or child.name.startswith("."):
            continue
        yield from _candidates(child, depth - 1)


def _looks(project: Path) -> bool:
    if (project / "boardloop.json").is_file() or (project / "platformio.ini").is_file():
        return True
    if (project / "CMakeLists.txt").is_file() or (project / "Makefile").is_file():
        return True
    try:
        for name in ("*.ioc", "*.uvprojx", "*.uvproj"):
            if any(project.glob(name)):
                return True
    except OSError:
        return False
    return False


def _arm(text: str) -> bool:
    lowered = text.lower()
    return "arm-none-eabi" in lowered or "cortex-m" in lowered


def _chip_token(text: str) -> str:
    match = re.search(r"\b((?:STM32|GD32|AT32|APM32|MM32|CW32|HK32|nRF|NRF|LPC|TM4C|MIMXRT|MK)[A-Za-z0-9]{2,12})\b", text)
    return match.group(1) if match else ""


def _vendor_files(project: Path) -> tuple[list[str], list[str]]:
    cfgs: list[str] = []
    svds: list[str] = []
    for path in _files(project, 3):
        suffix = path.suffix.lower()
        if suffix == ".cfg" and len(cfgs) < 8:
            sample = _read(path, 4000)
            if any(token in sample for token in ("flash bank", "_CHIPNAME", "transport select", "source [find target")):
                cfgs.append(path.relative_to(project).as_posix())
        elif suffix == ".svd" and len(svds) < 8:
            svds.append(path.relative_to(project).as_posix())
    return cfgs, svds


def _files(root: Path, depth: int):
    try:
        entries = list(root.iterdir())
    except OSError:
        return
    for entry in entries:
        if entry.name in _SKIP or entry.name.startswith("."):
            continue
        if entry.is_file() and entry.suffix.lower() in (".cfg", ".svd"):
            yield entry
        elif entry.is_dir() and depth > 0:
            yield from _files(entry, depth - 1)


def _first(project: Path, pattern: str) -> Path | None:
    try:
        return next(project.glob(pattern), None)
    except OSError:
        return None


def _read(path: Path, limit: int = 65536) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")[:limit]
    except OSError:
        return ""
