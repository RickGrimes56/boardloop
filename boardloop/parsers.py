"""Turn compiler, linker, and serial text into structured results."""

from __future__ import annotations

import re


_DIAG = re.compile(
    r"^(?P<file>(?:[A-Za-z]:)?[^:\n]+?):(?P<line>\d+):(?:(?P<col>\d+):)?"
    r"\s+(?P<level>fatal error|error|warning):\s+(?P<msg>.+)$"
)
_UNDEF = re.compile(r"undefined reference to [`']([^'`]+)[`']")
_REGION = re.compile(
    r"(FLASH|RAM):\s+([0-9.]+)\s+(B|KB|MB)\s+([0-9.]+)\s+(B|KB|MB)\s+([0-9.]+)%"
)
_SIZE_ROW = re.compile(r"^(\S+)\s+(\d+)\s+(\d+)\s*$")
_WAVE = re.compile(r"^wave,(-?\d+),(-?\d+),(-?\d+)\s*$")
_PCT = re.compile(r"\b(RAM|FLASH)\s+([0-9]+(?:\.[0-9]+)?)\s*%")


def parse_diagnostics(text: str) -> tuple[list[dict], list[dict]]:
    errors: list[dict] = []
    warnings: list[dict] = []
    seen: set[tuple] = set()
    for raw in text.splitlines():
        line = raw.strip()
        match = _DIAG.match(line)
        if match:
            item = {
                "file": match.group("file").replace("\\", "/"),
                "line": int(match.group("line")),
                "column": int(match.group("col") or 0),
                "level": "error" if match.group("level") != "warning" else "warning",
                "message": match.group("msg").strip(),
            }
            _push(item, errors, warnings, seen)
            continue
        if _UNDEF.search(line):
            located = re.search(r"((?:[A-Za-z]:)?[^\s:]+):(\d+)", line)
            item = {
                "file": located.group(1).replace("\\", "/") if located else "",
                "line": int(located.group(2)) if located else 0,
                "column": 0,
                "level": "error",
                "message": line,
            }
            _push(item, errors, warnings, seen)
    return errors, warnings


def _push(item: dict, errors: list[dict], warnings: list[dict], seen: set[tuple]) -> None:
    key = (item["file"], item["line"], item["level"], item["message"])
    if key in seen:
        return
    seen.add(key)
    if item["level"] == "warning":
        warnings.append(item)
    else:
        errors.append(item)


def parse_memory_usage(text: str) -> dict | None:
    found: dict[str, dict] = {}
    for match in _REGION.finditer(text):
        name = match.group(1).lower()
        found[name] = {
            "used": _to_bytes(match.group(2), match.group(3)),
            "size": _to_bytes(match.group(4), match.group(5)),
            "pct": float(match.group(6)),
        }
    if "flash" not in found and "ram" not in found:
        return _parse_percent_only(text)
    return {"flash": found.get("flash"), "ram": found.get("ram")}


def parse_size_a(text: str, flash_origin: int, flash_size: int, ram_origin: int, ram_size: int) -> dict | None:
    flash_used = 0
    ram_used = 0
    saw = False
    for raw in text.splitlines():
        match = _SIZE_ROW.match(raw.strip())
        if not match or match.group(1) in ("section", "Total"):
            continue
        size = int(match.group(2))
        addr = int(match.group(3))
        saw = True
        if flash_size and flash_origin <= addr < flash_origin + flash_size:
            flash_used += size
        elif ram_size and ram_origin <= addr < ram_origin + ram_size:
            ram_used += size
    if not saw:
        return None
    return {
        "flash": _region(flash_used, flash_size),
        "ram": _region(ram_used, ram_size),
    }


def settle_elab(text: str, code: int) -> dict:
    errors, warnings = parse_diagnostics(text)
    memory = parse_memory_usage(text)
    verified = "verified ok" in text.lower()
    alive = "[alive]" in text
    if errors:
        evidence = f"{errors[0].get('file')}:{errors[0].get('line')}: {errors[0].get('message')}".strip(": ")
    elif code == 0:
        evidence = "elab 退出码 0"
    elif code == 2:
        evidence = "串口未验证"
    else:
        tail = [line.strip() for line in text.splitlines() if line.strip()]
        evidence = tail[-1] if tail else f"退出码 {code}"
    return {
        "errors": errors,
        "warnings": warnings,
        "memory": memory,
        "verified": verified,
        "alive": alive,
        "evidence": evidence,
    }


def parse_serial(text: str) -> tuple[list[str], list[dict]]:
    lines: list[str] = []
    wave: list[dict] = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        match = _WAVE.match(line)
        if match:
            wave.append(
                {
                    "sine": int(match.group(1)),
                    "tri": int(match.group(2)),
                    "sq": int(match.group(3)),
                }
            )
            continue
        lines.append(line)
    return lines[-400:], wave[-512:]


def _parse_percent_only(text: str) -> dict | None:
    found: dict[str, dict] = {}
    for match in _PCT.finditer(text):
        found[match.group(1).lower()] = {
            "used": None,
            "size": None,
            "pct": float(match.group(2)),
        }
    if not found:
        return None
    return {"flash": found.get("flash"), "ram": found.get("ram")}


def _region(used: int, size: int) -> dict:
    pct = round(used * 1000 / size) / 10 if size else None
    return {"used": used, "size": size or None, "pct": pct}


def _to_bytes(number: str, unit: str) -> int:
    value = float(number)
    if unit == "KB":
        value *= 1024
    elif unit == "MB":
        value *= 1024 * 1024
    return int(round(value))
