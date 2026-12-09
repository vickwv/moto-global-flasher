"""Firmware archive verification, extraction, disk space checks, and per-image hash validation."""

from __future__ import annotations

import hashlib
import platform
import shutil
import zipfile
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from .models import FirmwareSpec
from .parser import parse_flashfile, parse_flashfile_bytes


def peek_flashfile_from_source(firmware_arg: str) -> FirmwareSpec:
    """
    Fast-read flashfile.xml metadata (phone_model, software_version, steps) WITHOUT
    extracting a multi-GB .zip archive first, enabling fail-fast device/ARB checks.
    """
    path = Path(firmware_arg).expanduser().resolve()
    if not path.exists():
        raise FileNotFoundError(f"Firmware path does not exist: {path}")

    if path.is_file() and path.suffix.lower() == ".zip":
        with zipfile.ZipFile(path, "r") as zf:
            candidates = [
                name for name in zf.namelist() if Path(name).name.lower() == "flashfile.xml"
            ]
            if not candidates:
                raise FileNotFoundError(f"No flashfile.xml found inside zip archive: {path}")
            # Prefer root-level flashfile.xml if multiple exist
            candidates.sort(key=lambda n: len(Path(n).parts))
            chosen = candidates[0]
            xml_bytes = zf.read(chosen)
        return parse_flashfile_bytes(xml_bytes, xml_path=path / chosen, rom_dir=path.parent)

    if path.is_dir():
        if (path / "flashfile.xml").is_file():
            return parse_flashfile(path / "flashfile.xml")
        matches = list(path.rglob("flashfile.xml"))
        if len(matches) == 1:
            return parse_flashfile(matches[0])
        raise FileNotFoundError(f"Could not find a unique flashfile.xml inside {path}")

    raise ValueError(f"Expected a firmware .zip file or extracted directory, got: {path}")


def compute_file_hash(file_path: Path, algorithm: str = "md5") -> str:
    h = hashlib.new(algorithm)
    with file_path.open("rb") as f:
        while True:
            chunk = f.read(8 * 1024 * 1024)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest().lower()


def check_free_disk_space(target_dir: Path, required_bytes: int) -> Tuple[bool, int]:
    """Check whether target_dir's filesystem has at least required_bytes free."""
    probe = target_dir
    while not probe.exists() and probe.parent != probe:
        probe = probe.parent
    usage = shutil.disk_usage(probe)
    return usage.free >= required_bytes, usage.free


def verify_zip_integrity(zip_path: Path) -> Tuple[int, int]:
    """
    Run full CRC32 verification on a firmware zip archive.
    Returns (entry_count, total_uncompressed_bytes).
    """
    print(f"[ZIP] Testing CRC32 integrity of {zip_path.name} (may take 1-2 minutes for large ROMs)...")
    with zipfile.ZipFile(zip_path, "r") as zf:
        bad_member = zf.testzip()
        if bad_member is not None:
            raise RuntimeError(
                f"Corrupted file inside zip archive: {bad_member}. Re-download the firmware!"
            )
        infos = zf.infolist()
        total_uncompressed = sum(info.file_size for info in infos)
    print(
        f"[ZIP] OK: All {len(infos)} archive entries passed CRC32 "
        f"(uncompressed size: {total_uncompressed / (1024 ** 3):.2f} GiB)."
    )
    return len(infos), total_uncompressed


def _validate_zip_member_paths(zf: zipfile.ZipFile, extract_dir: Path) -> None:
    """Block Zip Slip path-traversal entries (e.g. '../../evil') before extraction."""
    base_resolved = extract_dir.resolve()
    for info in zf.infolist():
        member_target = (base_resolved / info.filename).resolve()
        try:
            member_target.relative_to(base_resolved)
        except ValueError as exc:
            raise RuntimeError(
                f"Unsafe path inside zip archive (Zip Slip blocked): {info.filename!r}"
            ) from exc


def extract_zip_firmware(zip_path: Path, extract_dir: Path) -> Path:
    """Verify CRC32, check free disk space & Zip Slip safety, and extract into extract_dir."""
    _, uncompressed_bytes = verify_zip_integrity(zip_path)
    # Require uncompressed size + 1 GiB headroom
    needed = uncompressed_bytes + 1024 * 1024 * 1024
    ok_space, free_bytes = check_free_disk_space(extract_dir, needed)
    if not ok_space:
        raise RuntimeError(
            f"Not enough free disk space at {extract_dir}: need ~{needed / (1024 ** 3):.1f} GiB, "
            f"only {free_bytes / (1024 ** 3):.1f} GiB available."
        )

    extract_dir.mkdir(parents=True, exist_ok=True)
    print(f"[ZIP] Extracting to {extract_dir} ...")
    with zipfile.ZipFile(zip_path, "r") as zf:
        _validate_zip_member_paths(zf, extract_dir)
        zf.extractall(extract_dir)

    direct = extract_dir / "flashfile.xml"
    if direct.is_file():
        return extract_dir
    matches = list(extract_dir.rglob("flashfile.xml"))
    if not matches:
        raise FileNotFoundError(f"No flashfile.xml found after extracting {zip_path}")
    return matches[0].parent


def resolve_firmware_dir(firmware_arg: str, extract_dir: Optional[str] = None) -> Path:
    path = Path(firmware_arg).expanduser().resolve()
    if not path.exists():
        raise FileNotFoundError(f"Firmware path does not exist: {path}")

    if path.is_file() and path.suffix.lower() == ".zip":
        target = (
            Path(extract_dir).expanduser().resolve()
            if extract_dir
            else path.parent / (path.stem + "_extracted")
        )
        if platform.system() == "Windows" and (
            " " in str(target) or not str(target).isascii() or len(str(target)) > 100
        ):
            print(
                f"[WARN] Windows path may cause issues with some flash tools: {target}\n"
                "       Tip: pass --extract-dir C:\\moto_rom for a short ASCII path."
            )
        return extract_zip_firmware(path, target)

    if path.is_dir():
        if (path / "flashfile.xml").is_file():
            return path
        matches = list(path.rglob("flashfile.xml"))
        if len(matches) == 1:
            return matches[0].parent
        raise FileNotFoundError(f"Could not find a unique flashfile.xml inside {path}")

    raise ValueError(f"Expected a firmware .zip file or extracted directory, got: {path}")


def verify_firmware_hashes(spec: FirmwareSpec, verbose: bool = True) -> Tuple[int, int]:
    """
    Verify every file referenced in flashfile.xml exists and matches its declared
    MD5 / SHA1 / SHA256 digest.
    Returns (verified_unique_files, total_flash_bytes).
    """
    if spec.unsupported_steps:
        ops = [f"#{s.index}:{s.operation}" for s in spec.unsupported_steps]
        raise RuntimeError(
            f"flashfile.xml contains unsupported operations: {', '.join(ops)}. "
            "Refusing to proceed automatically."
        )

    files_to_check: List[Tuple[str, str, str]] = []
    seen: Dict[Tuple[str, str], str] = {}
    total_flash_bytes = 0

    for step in spec.steps:
        if not step.filename:
            continue
        fpath = spec.rom_dir / step.filename
        if not fpath.is_file():
            raise FileNotFoundError(
                f"Missing firmware image referenced by step #{step.index}: {fpath}"
            )
        if step.operation == "flash":
            total_flash_bytes += fpath.stat().st_size

        checks = []
        if step.md5:
            checks.append(("md5", step.md5))
        if step.sha1:
            checks.append(("sha1", step.sha1))
        if step.sha256:
            checks.append(("sha256", step.sha256))

        for algo, expected in checks:
            key = (step.filename, algo)
            if key in seen:
                if seen[key] != expected:
                    raise RuntimeError(
                        f"Conflicting {algo.upper()} digests for {step.filename} in flashfile.xml"
                    )
                continue
            seen[key] = expected
            files_to_check.append((step.filename, algo, expected))

    total = len(files_to_check)
    if verbose:
        print(
            f"[HASH] Verifying {total} firmware image checksum(s) "
            f"(total payload: {total_flash_bytes / (1024 ** 3):.2f} GiB)..."
        )

    for i, (filename, algo, expected) in enumerate(files_to_check, start=1):
        fpath = spec.rom_dir / filename
        actual = compute_file_hash(fpath, algo)
        if actual != expected:
            raise RuntimeError(
                f"CHECKSUM MISMATCH for {filename} ({algo.upper()}): "
                f"expected={expected}, actual={actual}. DO NOT FLASH!"
            )
        if verbose:
            size_mb = fpath.stat().st_size / (1024 * 1024)
            print(f"  [{i:02d}/{total:02d}] OK  {filename} ({size_mb:.1f} MB) {algo}={actual}")

    if verbose:
        print(f"[HASH] ALL {total} IMAGE FILES PASSED INTEGRITY VERIFICATION.")
    return total, total_flash_bytes
