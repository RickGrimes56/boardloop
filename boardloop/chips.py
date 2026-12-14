"""Cortex-M families this plugin knows how to build, flash, and debug."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Family:
    name: str
    prefixes: tuple[str, ...]
    cpu: str
    openocd: str
    flash_origin: int
    flash: int
    ram: int
    needs_vendor: bool = False


# openocd is the stem of OpenOCD's own target/<stem>.cfg.
# needs_vendor means that script is only a fallback; the vendor .cfg is the one that matches the flash.
FAMILIES: tuple[Family, ...] = (
    Family("STM32F0", ("STM32F0",), "cortex-m0", "stm32f0x", 0x08000000, 64 * 1024, 8 * 1024),
    Family("STM32F1", ("STM32F1",), "cortex-m3", "stm32f1x", 0x08000000, 64 * 1024, 20 * 1024),
    Family("STM32F2", ("STM32F2",), "cortex-m3", "stm32f2x", 0x08000000, 256 * 1024, 128 * 1024),
    Family("STM32F3", ("STM32F3",), "cortex-m4", "stm32f3x", 0x08000000, 256 * 1024, 48 * 1024),
    Family("STM32F4", ("STM32F4",), "cortex-m4", "stm32f4x", 0x08000000, 512 * 1024, 128 * 1024),
    Family("STM32F7", ("STM32F7",), "cortex-m7", "stm32f7x", 0x08000000, 512 * 1024, 256 * 1024),
    Family("STM32G0", ("STM32G0",), "cortex-m0plus", "stm32g0x", 0x08000000, 128 * 1024, 36 * 1024),
    Family("STM32G4", ("STM32G4",), "cortex-m4", "stm32g4x", 0x08000000, 128 * 1024, 32 * 1024),
    Family("STM32H5", ("STM32H5",), "cortex-m33", "stm32h5x", 0x08000000, 512 * 1024, 272 * 1024),
    Family("STM32H7", ("STM32H7",), "cortex-m7", "stm32h7x", 0x08000000, 1024 * 1024, 512 * 1024),
    Family("STM32L0", ("STM32L0",), "cortex-m0plus", "stm32l0", 0x08000000, 64 * 1024, 8 * 1024),
    Family("STM32L1", ("STM32L1",), "cortex-m3", "stm32l1", 0x08000000, 128 * 1024, 16 * 1024),
    Family("STM32L4", ("STM32L4",), "cortex-m4", "stm32l4x", 0x08000000, 256 * 1024, 64 * 1024),
    Family("STM32L5", ("STM32L5",), "cortex-m33", "stm32l5", 0x08000000, 256 * 1024, 128 * 1024),
    Family("STM32U5", ("STM32U5",), "cortex-m33", "stm32u5", 0x08000000, 512 * 1024, 256 * 1024),
    Family("STM32WB", ("STM32WB",), "cortex-m4", "stm32wbx", 0x08000000, 256 * 1024, 64 * 1024),
    Family("STM32WL", ("STM32WL",), "cortex-m4", "stm32wlx", 0x08000000, 256 * 1024, 64 * 1024),
    Family("GD32E23", ("GD32E23",), "cortex-m23", "gd32e23x", 0x08000000, 64 * 1024, 8 * 1024, True),
    Family("GD32F1", ("GD32F1",), "cortex-m3", "stm32f1x", 0x08000000, 64 * 1024, 20 * 1024, True),
    Family("GD32F3", ("GD32F3",), "cortex-m4", "stm32f1x", 0x08000000, 256 * 1024, 48 * 1024, True),
    Family("GD32F4", ("GD32F4",), "cortex-m4", "stm32f4x", 0x08000000, 512 * 1024, 128 * 1024, True),
    Family("GD32F30", ("GD32F30",), "cortex-m4", "stm32f1x", 0x08000000, 256 * 1024, 48 * 1024, True),
    Family("AT32", ("AT32",), "cortex-m4", "stm32f4x", 0x08000000, 256 * 1024, 64 * 1024, True),
    Family("APM32", ("APM32",), "cortex-m4", "stm32f4x", 0x08000000, 256 * 1024, 64 * 1024, True),
    Family("MM32", ("MM32",), "cortex-m0", "stm32f0x", 0x08000000, 64 * 1024, 8 * 1024, True),
    Family("CW32", ("CW32",), "cortex-m0plus", "stm32f0x", 0x08000000, 64 * 1024, 8 * 1024, True),
    Family("HK32", ("HK32",), "cortex-m0", "stm32f0x", 0x08000000, 64 * 1024, 8 * 1024, True),
    Family("nRF51", ("NRF51",), "cortex-m0", "nrf51", 0x00000000, 256 * 1024, 32 * 1024),
    Family("nRF52", ("NRF528", "NRF52"), "cortex-m4", "nrf52", 0x00000000, 512 * 1024, 64 * 1024),
    Family("nRF53", ("NRF5340", "NRF53"), "cortex-m33", "nrf53", 0x00000000, 1024 * 1024, 512 * 1024, True),
    Family("LPC17", ("LPC17",), "cortex-m3", "lpc17xx", 0x00000000, 512 * 1024, 64 * 1024),
    Family("LPC43", ("LPC43",), "cortex-m4", "lpc4350", 0x1A000000, 512 * 1024, 32 * 1024, True),
    Family("Kinetis", ("MK",), "cortex-m4", "kx", 0x00000000, 512 * 1024, 64 * 1024, True),
    Family("iMXRT", ("MIMXRT",), "cortex-m7", "imxrt", 0x60000000, 0, 512 * 1024, True),
    Family("TM4C", ("TM4C",), "cortex-m4", "stellaris", 0x00000000, 256 * 1024, 32 * 1024),
)

_EXACT_MEMORY: tuple[tuple[str, int, int], ...] = (
    ("STM32F103C8", 64 * 1024, 20 * 1024),
    ("STM32F103CB", 128 * 1024, 20 * 1024),
    ("STM32F103RC", 256 * 1024, 48 * 1024),
    ("STM32F103RB", 128 * 1024, 20 * 1024),
    ("STM32F401CC", 256 * 1024, 64 * 1024),
    ("STM32F407VG", 1024 * 1024, 128 * 1024),
    ("STM32F407ZG", 1024 * 1024, 128 * 1024),
    ("STM32F411CE", 512 * 1024, 128 * 1024),
    ("STM32F429ZI", 2048 * 1024, 256 * 1024),
)


def _norm(chip: str) -> str:
    return "".join(ch for ch in chip.upper() if ch.isalnum())


def lookup_chip(chip: str) -> Family | None:
    name = _norm(chip)
    if not name:
        return None
    best: tuple[int, Family] | None = None
    for family in FAMILIES:
        for prefix in family.prefixes:
            if name.startswith(prefix) and (best is None or len(prefix) > best[0]):
                best = (len(prefix), family)
    return best[1] if best else None


def memory_of(chip: str) -> tuple[int, int, int]:
    """Flash origin, flash size, ram size. Zeros mean the family did not say."""
    family = lookup_chip(chip)
    origin = family.flash_origin if family else 0x08000000
    flash = family.flash if family else 0
    ram = family.ram if family else 0
    name = _norm(chip)
    for prefix, exact_flash, exact_ram in _EXACT_MEMORY:
        if name.startswith(prefix):
            return origin, exact_flash, exact_ram
    return origin, flash, ram


def cpu_of(chip: str, fallback: str = "cortex-m") -> str:
    family = lookup_chip(chip)
    if family:
        return family.cpu
    return fallback
