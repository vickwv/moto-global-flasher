"""Data structures for firmware specifications, device snapshots, and flash receipts."""

from __future__ import annotations

import dataclasses
from pathlib import Path
from typing import List, Optional, Tuple


@dataclasses.dataclass(frozen=True)
class FlashStep:
    index: int
    operation: str
    partition: str = ""
    filename: str = ""
    var: str = ""
    md5: str = ""
    sha1: str = ""
    sha256: str = ""

    def to_fastboot_args(self) -> Optional[List[str]]:
        op = self.operation
        if op == "getvar":
            return ["getvar", self.var]
        if op == "oem":
            return ["oem"] + self.var.split()
        if op == "flash":
            return ["flash", self.partition, self.filename]
        if op == "erase":
            return ["erase", self.partition]
        if op in ("reboot", "reboot-bootloader"):
            return None
        raise ValueError(f"Unsupported flashfile.xml operation: {op!r}")


@dataclasses.dataclass(frozen=True)
class FirmwareSpec:
    xml_path: Path
    rom_dir: Path
    phone_model: str
    software_version: str
    cid_value: str
    max_sparse_size: Optional[int]
    steps: Tuple[FlashStep, ...]
    skipped_reboots: Tuple[FlashStep, ...]
    unsupported_steps: Tuple[FlashStep, ...]

    @property
    def has_fb_mode_set(self) -> bool:
        return any(s.operation == "oem" and s.var == "fb_mode_set" for s in self.steps)

    @property
    def has_fb_mode_clear(self) -> bool:
        return any(s.operation == "oem" and s.var == "fb_mode_clear" for s in self.steps)

    @property
    def flash_steps(self) -> Tuple[FlashStep, ...]:
        return tuple(s for s in self.steps if s.operation == "flash")


@dataclasses.dataclass(frozen=True)
class BuildVersionInfo:
    raw: str
    android_major: Optional[int]
    build_id: str
    numeric_tuple: Optional[Tuple[int, ...]]


@dataclasses.dataclass(frozen=True)
class RollbackAssessment:
    status: str  # "safe_upgrade", "same", "danger_downgrade", "unknown"
    reason: str
    current: BuildVersionInfo
    target: BuildVersionInfo


@dataclasses.dataclass(frozen=True)
class PostCheckItem:
    name: str
    value: str
    status: str  # "PASS", "WARN", "FAIL"
    detail: str
