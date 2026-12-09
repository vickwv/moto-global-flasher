#!/usr/bin/env python3
"""
moto-global-flasher: Safe, cross-platform (Windows/macOS/Linux) Motorola & Lenovo
stock fastboot firmware flasher and bootloader relock assistant.

Zero third-party dependencies (Python 3.8+ standard library only).

Tested on: Lenovo Legion Y70 2026 (avr / XT2611-1) -> Motorola Edge 70 Max Global ROM
(XT2611-3 / TELEU / RETEU) with carrier channel configuration and bootloader relock.
"""

from __future__ import annotations

import argparse
import dataclasses
import datetime
import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

__version__ = "1.0.0"

MOTO_UNLOCK_URL = (
    "https://en-us.support.motorola.com/app/standalone/bootloader/unlock-your-device-b"
)
RECEIPT_FILENAME = ".moto_flash_receipt.json"


# ---------------------------------------------------------------------------
# Data models
# ---------------------------------------------------------------------------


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


# ---------------------------------------------------------------------------
# Pure parsing & verification helpers (easily unit-testable)
# ---------------------------------------------------------------------------


def parse_unlock_data(raw_output: str) -> str:
    """Extract and join Motorola `fastboot oem get_unlock_data` lines into one string."""
    parts: List[str] = []
    for raw_line in raw_output.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if line.startswith("(bootloader)"):
            payload = line[len("(bootloader)") :].strip()
        elif line.startswith("INFO"):
            payload = line[len("INFO") :].strip()
        else:
            continue
        if not payload or "unlock data" in payload.lower():
            continue
        parts.append(payload)

    joined = re.sub(r"\s+", "", "".join(parts))
    segments = joined.split("#")
    if len(segments) < 4 or any(not seg for seg in segments[:4]):
        raise ValueError(
            "Could not parse valid 4-segment Motorola unlock data from output. "
            f"Got: {joined!r}"
        )
    if not re.fullmatch(r"[0-9A-Fa-f#]+", joined):
        raise ValueError(f"Parsed unlock data contains unexpected characters: {joined!r}")
    return joined


def parse_utag_value(raw_output: str, tag_name: str = "carrier") -> Optional[str]:
    """Parse Motorola fastboot UTAG XML output from `fastboot oem config <tag>`."""
    cleaned_lines = []
    for line in raw_output.splitlines():
        s = line.strip()
        if s.startswith("(bootloader)"):
            cleaned_lines.append(s[len("(bootloader)") :].strip())
    cleaned = "\n".join(cleaned_lines)
    pattern = (
        rf'<UTAG\s+[^>]*name="{re.escape(tag_name)}"[^>]*>.*?'
        r"<value>\s*([^\s<]+)\s*</value>"
    )
    m = re.search(pattern, cleaned, re.DOTALL | re.IGNORECASE)
    return m.group(1).strip() if m else None


def extract_android_major(version_text: str) -> Optional[int]:
    """
    Extract Android major version from strings like:
      'avr_g-user 16 W3WW36.65-64-4 ...'
      'Lenovo/avr_cn/avr:16/W3WWL36.65-48-7/...'
      '16'
    """
    if not version_text:
        return None
    s = version_text.strip()
    if s.isdigit():
        return int(s)
    m = re.search(r"-user(?:debug)?\s+(\d{2})\b", s)
    if m:
        return int(m.group(1))
    m = re.search(r":(\d{2})/", s)
    if m:
        return int(m.group(1))
    return None


def check_device_compatibility(device_product: str, spec_phone_model: str) -> bool:
    """
    Check whether a device codename (e.g. 'avr') matches a firmware model
    (e.g. 'avr_g', 'avr_cn', 'avr').
    """
    dev = device_product.strip().lower()
    mod = spec_phone_model.strip().lower()
    if not dev or not mod:
        return False
    if dev == mod:
        return True
    base_dev = dev.split("_")[0]
    base_mod = mod.split("_")[0]
    return bool(base_dev) and base_dev == base_mod


def parse_flashfile(xml_path: Path) -> FirmwareSpec:
    """Parse Motorola flashfile.xml into a structured FirmwareSpec."""
    xml_path = xml_path.resolve()
    if not xml_path.is_file():
        raise FileNotFoundError(f"flashfile.xml not found: {xml_path}")

    tree = ET.parse(xml_path)
    root = tree.getroot()

    header = root.find("header")
    phone_model = ""
    software_version = ""
    cid_value = ""
    max_sparse_size: Optional[int] = None

    if header is not None:
        pm = header.find("phone_model")
        if pm is not None:
            phone_model = pm.attrib.get("model", "").strip()
        sv = header.find("software_version")
        if sv is not None:
            software_version = sv.attrib.get("version", "").strip()
        cid = header.find("cid_value")
        if cid is not None:
            cid_value = cid.attrib.get("value", "").strip()
        sp = header.find("sparsing")
        if sp is not None and sp.attrib.get("max-sparse-size", "").isdigit():
            max_sparse_size = int(sp.attrib["max-sparse-size"])

    steps_node = root.find("steps")
    if steps_node is None:
        raise ValueError(f"<steps> element not found in {xml_path}")

    steps: List[FlashStep] = []
    skipped_reboots: List[FlashStep] = []
    unsupported_steps: List[FlashStep] = []

    for idx, node in enumerate(steps_node.findall("step"), start=1):
        step = FlashStep(
            index=idx,
            operation=node.attrib.get("operation", "").strip().lower(),
            partition=node.attrib.get("partition", "").strip(),
            filename=node.attrib.get("filename", "").strip(),
            var=node.attrib.get("var", "").strip(),
            md5=(node.attrib.get("MD5") or node.attrib.get("md5") or "").strip().lower(),
            sha1=(node.attrib.get("SHA1") or node.attrib.get("sha1") or "").strip().lower(),
            sha256=(
                node.attrib.get("SHA256") or node.attrib.get("sha256") or ""
            ).strip().lower(),
        )
        if step.operation in ("reboot", "reboot-bootloader"):
            skipped_reboots.append(step)
        elif step.operation in ("getvar", "oem", "flash", "erase"):
            steps.append(step)
        else:
            unsupported_steps.append(step)

    return FirmwareSpec(
        xml_path=xml_path,
        rom_dir=xml_path.parent,
        phone_model=phone_model,
        software_version=software_version,
        cid_value=cid_value,
        max_sparse_size=max_sparse_size,
        steps=tuple(steps),
        skipped_reboots=tuple(skipped_reboots),
        unsupported_steps=tuple(unsupported_steps),
    )


def compute_file_hash(file_path: Path, algorithm: str = "md5") -> str:
    h = hashlib.new(algorithm)
    with file_path.open("rb") as f:
        while True:
            chunk = f.read(8 * 1024 * 1024)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest().lower()


def verify_zip_integrity(zip_path: Path) -> None:
    """Run full CRC32 verification on a firmware zip archive."""
    print(f"[ZIP] Testing CRC32 integrity of {zip_path.name} (this may take 1-2 minutes)...")
    with zipfile.ZipFile(zip_path, "r") as zf:
        bad_member = zf.testzip()
        if bad_member is not None:
            raise RuntimeError(
                f"Corrupted file inside zip archive: {bad_member}. Re-download the firmware."
            )
        count = len(zf.namelist())
    print(f"[ZIP] OK: All {count} archive entries passed CRC32 verification.")


def extract_zip_firmware(zip_path: Path, extract_dir: Path) -> Path:
    """Verify and extract a firmware zip archive into extract_dir."""
    verify_zip_integrity(zip_path)
    extract_dir.mkdir(parents=True, exist_ok=True)
    print(f"[ZIP] Extracting to {extract_dir} ...")
    with zipfile.ZipFile(zip_path, "r") as zf:
        zf.extractall(extract_dir)
    # Locate flashfile.xml (root or single nested directory)
    direct = extract_dir / "flashfile.xml"
    if direct.is_file():
        return extract_dir
    matches = list(extract_dir.rglob("flashfile.xml"))
    if not matches:
        raise FileNotFoundError(f"No flashfile.xml found after extracting {zip_path}")
    return matches[0].parent


def verify_firmware_hashes(spec: FirmwareSpec, verbose: bool = True) -> int:
    """
    Verify every file referenced in flashfile.xml exists and matches its declared
    MD5 / SHA1 / SHA256 digest. Returns the number of verified unique files.
    """
    if spec.unsupported_steps:
        ops = [f"#{s.index}:{s.operation}" for s in spec.unsupported_steps]
        raise RuntimeError(
            f"flashfile.xml contains unsupported operations: {', '.join(ops)}. "
            "Refusing to proceed automatically."
        )

    files_to_check: List[Tuple[str, str, str]] = []  # (filename, algo, expected)
    seen: Dict[Tuple[str, str], str] = {}

    for step in spec.steps:
        if not step.filename:
            continue
        fpath = spec.rom_dir / step.filename
        if not fpath.is_file():
            raise FileNotFoundError(
                f"Missing firmware image referenced by step #{step.index}: {fpath}"
            )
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
        print(f"[HASH] Verifying {total} firmware image checksum(s)...")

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
    return total


# ---------------------------------------------------------------------------
# Tool discovery & subprocess runner
# ---------------------------------------------------------------------------


class DeviceTools:
    def __init__(self, tools_dir: Optional[Path] = None) -> None:
        self.adb = self._find_binary("adb", tools_dir)
        self.fastboot = self._find_binary("fastboot", tools_dir)
        self.env = os.environ.copy()

    @staticmethod
    def _find_binary(name: str, tools_dir: Optional[Path]) -> str:
        exe_names = [f"{name}.exe", name] if platform.system() == "Windows" else [name]
        if tools_dir is not None:
            for candidate_name in exe_names:
                p = tools_dir / candidate_name
                if p.is_file():
                    return str(p)
            raise FileNotFoundError(f"Could not find {name} inside {tools_dir}")
        for candidate_name in exe_names:
            found = shutil.which(candidate_name)
            if found:
                return found
        raise FileNotFoundError(
            f"'{name}' not found in PATH. Install Android Platform Tools "
            "(https://developer.android.com/tools/releases/platform-tools) or pass --tools-dir."
        )

    def run(
        self,
        cmd: Sequence[str],
        cwd: Optional[Path] = None,
        env_extra: Optional[Dict[str, str]] = None,
        stream: bool = False,
        check: bool = True,
    ) -> Tuple[int, str]:
        run_env = self.env.copy()
        if env_extra:
            run_env.update(env_extra)

        if not stream:
            proc = subprocess.run(
                list(cmd),
                cwd=str(cwd) if cwd else None,
                env=run_env,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                errors="replace",
            )
            if check and proc.returncode != 0:
                raise RuntimeError(
                    f"Command failed (exit {proc.returncode}): {' '.join(cmd)}\n{proc.stdout}"
                )
            return proc.returncode, proc.stdout

        output_chunks: List[str] = []
        with subprocess.Popen(
            list(cmd),
            cwd=str(cwd) if cwd else None,
            env=run_env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            errors="replace",
            bufsize=1,
        ) as proc:
            assert proc.stdout is not None
            for line in proc.stdout:
                sys.stdout.write(line)
                sys.stdout.flush()
                output_chunks.append(line)
            returncode = proc.wait()
        combined = "".join(output_chunks)
        if check and returncode != 0:
            raise RuntimeError(
                f"Command failed (exit {returncode}): {' '.join(cmd)}"
            )
        return returncode, combined

    def list_adb_devices(self) -> List[str]:
        _, out = self.run([self.adb, "devices", "-l"], check=False)
        devices = [
            line.strip()
            for line in out.splitlines()[1:]
            if line.strip() and not line.startswith("*")
        ]
        # macOS fallback: newer macOS often hits usb_osx.cpp e00002c7 unless ADB_LIBUSB=1
        if not devices and platform.system() == "Darwin":
            print(
                "[ADB] No device seen with default macOS USB backend. "
                "Retrying with ADB_LIBUSB=1..."
            )
            self.run([self.adb, "kill-server"], check=False)
            self.env["ADB_LIBUSB"] = "1"
            _, out = self.run([self.adb, "devices", "-l"], check=False)
            devices = [
                line.strip()
                for line in out.splitlines()[1:]
                if line.strip() and not line.startswith("*")
            ]
        return devices

    def list_fastboot_devices(self) -> List[str]:
        _, out = self.run([self.fastboot, "devices"], check=False)
        return [line.strip() for line in out.splitlines() if line.strip()]

    def fastboot_getvar(self, var: str) -> str:
        _, out = self.run([self.fastboot, "getvar", var], check=False)
        for line in out.splitlines():
            line = line.strip()
            prefix = f"{var}:"
            if line.lower().startswith(prefix.lower()):
                return line[len(prefix) :].strip()
        return ""

    def adb_getprop(self, prop: str) -> str:
        code, out = self.run([self.adb, "shell", "getprop", prop], check=False)
        return out.strip() if code == 0 else ""


# ---------------------------------------------------------------------------
# High-level workflow commands
# ---------------------------------------------------------------------------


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
            " " in str(target) or not str(target).isascii()
        ):
            print(
                f"[WARN] Windows path contains spaces or non-ASCII characters: {target}\n"
                "       Consider passing --extract-dir C:\\moto_rom to avoid tool path issues."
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


def cmd_check(args: argparse.Namespace) -> int:
    tools = DeviceTools(Path(args.tools_dir) if args.tools_dir else None)
    print(f"[TOOLS] adb:      {tools.adb}")
    print(f"[TOOLS] fastboot: {tools.fastboot}")
    _, fb_ver = tools.run([tools.fastboot, "--version"], check=False)
    print(f"[TOOLS] {fb_ver.splitlines()[0] if fb_ver else 'unknown version'}")

    fb_devs = tools.list_fastboot_devices()
    if not fb_devs:
        adb_devs = tools.list_adb_devices()
        if not adb_devs:
            print(
                "\n[ERROR] No ADB or Fastboot device detected.\n"
                "  - Enable Developer Options -> OEM Unlocking & USB Debugging.\n"
                "  - Connect with a data USB cable and accept the USB debugging prompt.\n"
                "  - Or boot into Fastboot mode manually (Power + Volume Down)."
            )
            return 1
        print(f"\n[ADB] Connected: {adb_devs[0]}")
        props = {
            "device": tools.adb_getprop("ro.product.device"),
            "model": tools.adb_getprop("ro.product.model"),
            "android": tools.adb_getprop("ro.build.version.release"),
            "security_patch": tools.adb_getprop("ro.build.version.security_patch"),
            "display_id": tools.adb_getprop("ro.build.display.id"),
            "carrier": tools.adb_getprop("ro.carrier"),
            "verifiedbootstate": tools.adb_getprop("ro.boot.verifiedbootstate"),
        }
        print("\n=== DEVICE INFO (ADB - READ ONLY) ===")
        for k, v in props.items():
            print(f"  {k:18s}: {v}")

        _, bat = tools.run([tools.adb, "shell", "dumpsys", "battery"], check=False)
        m_lvl = re.search(r"level:\s*(\d+)", bat)
        if m_lvl:
            lvl = int(m_lvl.group(1))
            print(f"  {'battery_level':18s}: {lvl}%")
            if lvl < 50:
                print("[WARN] Battery is below 50%. Charge the phone before flashing!")

        if args.reboot_bootloader:
            print("\n[ADB] Rebooting into Fastboot mode...")
            tools.run([tools.adb, "reboot", "bootloader"])
            for _ in range(30):
                time.sleep(1)
                fb_devs = tools.list_fastboot_devices()
                if fb_devs:
                    break
        else:
            print(
                "\nTip: Run again with --reboot-bootloader (or boot Fastboot manually) "
                "to fetch Motorola bootloader unlock data."
            )
            return 0

    if not fb_devs:
        print("[ERROR] Timed out waiting for Fastboot device.")
        return 1

    print(f"\n[FASTBOOT] Connected: {fb_devs[0]}")
    print("\n=== DEVICE INFO (FASTBOOT - READ ONLY) ===")
    for var in (
        "product",
        "sku",
        "cid",
        "ro.carrier",
        "current-slot",
        "securestate",
        "battery-voltage",
        "max-download-size",
        "max-sparse-size",
    ):
        val = tools.fastboot_getvar(var)
        print(f"  {var:18s}: {val}")

    if args.get_unlock_data:
        print("\n[FASTBOOT] Fetching unlock data (`fastboot oem get_unlock_data`)...")
        _, raw = tools.run([tools.fastboot, "oem", "get_unlock_data"])
        joined = parse_unlock_data(raw)
        print("\n=== COPY THIS SINGLE LINE TO MOTOROLA UNLOCK PORTAL ===")
        print(joined)
        print("=======================================================")
        print(f"Portal URL: {MOTO_UNLOCK_URL}")
    return 0


def cmd_unlock(args: argparse.Namespace) -> int:
    tools = DeviceTools(Path(args.tools_dir) if args.tools_dir else None)
    fb_devs = tools.list_fastboot_devices()
    if not fb_devs:
        print("[ERROR] Device must be in Fastboot mode before unlocking.")
        return 1

    code = args.code.strip()
    if len(code) < 10:
        print("[ERROR] Unlock code looks too short. Check the email from Motorola.")
        return 1

    state = tools.fastboot_getvar("securestate")
    print(f"[FASTBOOT] Current securestate: {state}")
    if "unlocked" in state.lower():
        print("[INFO] Bootloader is already unlocked.")
        return 0

    print("\n[WARNING] Unlocking the bootloader WILL WIPE ALL USER DATA on the phone!")
    print("          Watch your phone screen: when prompted, use Volume keys to select")
    print("          'Unlock the bootloader' and press Power to confirm within ~45 seconds.")
    if not args.yes:
        ans = input("Type UNLOCK to proceed: ").strip()
        if ans != "UNLOCK":
            print("Aborted.")
            return 1

    print("\n[FASTBOOT] Sending unlock command... Check your phone screen NOW!")
    tools.run([tools.fastboot, "oem", "unlock", code], stream=True)

    new_state = tools.fastboot_getvar("securestate")
    print(f"\n[FASTBOOT] Post-unlock securestate: {new_state}")
    if "unlocked" in new_state.lower():
        print("[OK] Bootloader unlocked! Keep the phone in Fastboot mode for flashing.")
        return 0
    print("[WARN] Could not verify unlocked state via fastboot (device may be rebooting).")
    return 0


def cmd_verify(args: argparse.Namespace) -> int:
    rom_dir = resolve_firmware_dir(args.firmware, args.extract_dir)
    spec = parse_flashfile(rom_dir / "flashfile.xml")
    print("\n=== FIRMWARE METADATA ===")
    print(f"  rom_dir         : {spec.rom_dir}")
    print(f"  phone_model     : {spec.phone_model}")
    print(f"  software_version: {spec.software_version}")
    print(f"  cid_value       : {spec.cid_value}")
    print(f"  total steps     : {len(spec.steps)} (skipped reboots: {len(spec.skipped_reboots)})")
    print(f"  fb_mode_clear   : {'YES' if spec.has_fb_mode_clear else 'NO'}")
    print()
    verify_firmware_hashes(spec, verbose=True)

    print("\n=== PLANNED FASTBOOT COMMANDS (NO REBOOT) ===")
    for i, step in enumerate(spec.steps, start=1):
        fb_args = step.to_fastboot_args()
        if fb_args:
            print(f"  [{i:02d}/{len(spec.steps):02d}] fastboot {' '.join(fb_args)}")
    if spec.skipped_reboots:
        print("\n[INFO] Intentionally skipped reboot step(s) so device stays in Fastboot.")
    return 0


def cmd_flash(args: argparse.Namespace) -> int:
    rom_dir = resolve_firmware_dir(args.firmware, args.extract_dir)
    spec = parse_flashfile(rom_dir / "flashfile.xml")

    print("\n=== FIRMWARE METADATA ===")
    print(f"  rom_dir         : {spec.rom_dir}")
    print(f"  phone_model     : {spec.phone_model}")
    print(f"  software_version: {spec.software_version}")
    print(f"  total steps     : {len(spec.steps)} (skipped reboots: {len(spec.skipped_reboots)})")

    if spec.has_fb_mode_set and not spec.has_fb_mode_clear:
        print(
            "[WARN] flashfile.xml sets fb_mode_set but has NO fb_mode_clear! "
            "Device may loop into Fastboot unless fb_mode_clear is run."
        )

    verified_count = verify_firmware_hashes(spec, verbose=True)

    if args.dry_run:
        print("\n[DRY-RUN] Verification succeeded. Planned commands:")
        for i, step in enumerate(spec.steps, start=1):
            fb_args = step.to_fastboot_args()
            if fb_args:
                print(f"  [{i:02d}/{len(spec.steps):02d}] fastboot {' '.join(fb_args)}")
        return 0

    tools = DeviceTools(Path(args.tools_dir) if args.tools_dir else None)
    fb_devs = tools.list_fastboot_devices()
    if not fb_devs:
        print("[ERROR] No Fastboot device connected. Put the phone in Fastboot mode first.")
        return 1

    product = tools.fastboot_getvar("product")
    securestate = tools.fastboot_getvar("securestate")
    current_slot = tools.fastboot_getvar("current-slot")
    voltage = tools.fastboot_getvar("battery-voltage")
    current_fp = (
        tools.fastboot_getvar("ro.build.fingerprint[0]")
        + tools.fastboot_getvar("ro.build.fingerprint[1]")
    )

    print("\n=== PRE-FLASH DEVICE SAFETY CHECK ===")
    print(f"  device product  : {product}")
    print(f"  firmware model  : {spec.phone_model}")
    print(f"  current build   : {current_fp or '(unavailable in fastboot)'}")
    print(f"  target build    : {spec.software_version}")
    print(f"  current slot    : {current_slot}")
    print(f"  securestate     : {securestate}")
    print(f"  battery-voltage : {voltage} mV")

    if "locked" in securestate.lower() and "unlocked" not in securestate.lower():
        print("[ERROR] Bootloader appears LOCKED. Unlock the bootloader first!")
        return 1

    if not check_device_compatibility(product, spec.phone_model):
        if not args.force:
            print(
                f"[ERROR] Device codename ({product!r}) does not match firmware model "
                f"({spec.phone_model!r}). Aborting! Pass --force only if you are 100% sure."
            )
            return 1
        print("[WARN] Continuing despite codename mismatch because --force was set.")

    cur_major = extract_android_major(current_fp)
    tgt_major = extract_android_major(spec.software_version)
    if cur_major is not None and tgt_major is not None and tgt_major < cur_major:
        print(
            f"[ERROR] ANTI-ROLLBACK DANGER: Current device is Android {cur_major}, "
            f"but target firmware is older Android {tgt_major}! Downgrading can HARD BRICK."
        )
        if not args.force:
            return 1

    print(
        "\n[REMINDER] Compare current build vs target build above!\n"
        "           NEVER downgrade to an older firmware version (Anti-Rollback risk).\n"
        "           This script WILL NOT reboot after flashing so you can safely relock."
    )
    if not args.yes:
        ans = input("Type FLASH to start flashing all partitions: ").strip()
        if ans != "FLASH":
            print("Aborted.")
            return 1

    log_path = rom_dir / f"flash_{datetime.datetime.now().strftime('%Y%m%d_%H%M%S')}.log"
    receipt_path = rom_dir / RECEIPT_FILENAME
    total = len(spec.steps)
    started_at = time.time()

    print(f"\n[FLASH] Starting {total} steps (log: {log_path})...")
    print("[FLASH] DO NOT unplug the USB cable or touch the phone!\n")

    with log_path.open("w", encoding="utf-8") as logf:
        for i, step in enumerate(spec.steps, start=1):
            fb_args = step.to_fastboot_args()
            if fb_args is None:
                continue
            cmd = [tools.fastboot] + fb_args
            banner = f"[{i:02d}/{total:02d}] Running: fastboot {' '.join(fb_args)}\n"
            sys.stdout.write(banner)
            sys.stdout.flush()
            logf.write(banner)

            t0 = time.time()
            code, out = tools.run(cmd, cwd=rom_dir, stream=True, check=False)
            logf.write(out)
            logf.flush()

            if code != 0:
                print(
                    f"\n[ERROR] Step [{i:02d}/{total:02d}] FAILED (exit {code})!\n"
                    "        STOPPED IMMEDIATELY. DO NOT RELOCK THE BOOTLOADER!\n"
                    f"        Inspect log: {log_path}"
                )
                return code
            _ = time.time() - t0

    elapsed = time.time() - started_at
    receipt = {
        "status": "success",
        "completed_at_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "product": product,
        "firmware_model": spec.phone_model,
        "software_version": spec.software_version,
        "verified_images": verified_count,
        "steps_executed": total,
        "rebooted": False,
        "log_file": str(log_path),
    }
    receipt_path.write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")

    print(
        f"\n[OK] ALL {total}/{total} FLASH STEPS COMPLETED IN {elapsed:.1f}s WITH ZERO ERRORS!\n"
        "     The device is STILL in Fastboot mode (NOT rebooted).\n"
        f"     Receipt saved: {receipt_path}\n\n"
        "Next step to relock (DO NOT boot into Android first!):\n"
        f'  python3 moto_flasher.py relock --carrier teleu --receipt "{receipt_path}"'
    )
    return 0


def cmd_relock(args: argparse.Namespace) -> int:
    tools = DeviceTools(Path(args.tools_dir) if args.tools_dir else None)
    fb_devs = tools.list_fastboot_devices()
    if not fb_devs:
        print("[ERROR] Device must be in Fastboot mode to configure carrier and relock.")
        return 1

    if args.receipt:
        rp = Path(args.receipt).expanduser().resolve()
        if not rp.is_file():
            print(f"[ERROR] Flash receipt not found: {rp}")
            return 1
        data = json.loads(rp.read_text(encoding="utf-8"))
        if data.get("status") != "success" or data.get("rebooted") is not False:
            print(f"[ERROR] Flash receipt is not valid for safe relock: {data}")
            return 1
        print(
            f"[OK] Verified clean flash receipt: {data.get('software_version')} "
            f"({data.get('steps_executed')} steps, 0 errors, not rebooted)."
        )
    else:
        print(
            "[WARN] No --receipt provided. Make sure ALL flashfile.xml steps succeeded\n"
            "       with zero errors and the phone has NOT booted into Android yet!"
        )

    carrier = args.carrier.strip().lower()
    if not re.fullmatch(r"[a-z0-9_]+", carrier):
        print(f"[ERROR] Invalid carrier channel name: {carrier!r}")
        return 1

    print(f"\n[STEP 1/3] Setting software channel (`fastboot oem config carrier {carrier}`)...")
    tools.run([tools.fastboot, "oem", "config", "carrier", carrier], stream=True)

    _, utag_raw = tools.run([tools.fastboot, "oem", "config", "carrier"])
    actual_carrier = parse_utag_value(utag_raw, "carrier")
    if actual_carrier != carrier:
        print(
            f"[ERROR] Carrier UTAG readback mismatch: expected {carrier!r}, got {actual_carrier!r}.\n"
            "        Aborting before relock!"
        )
        return 1
    print(f"[OK] Confirmed carrier UTAG persisted as: {actual_carrier}")

    print("\n[STEP 2/3] Wiping userdata, metadata, and cache...")
    tools.run([tools.fastboot, "erase", "userdata"], stream=True)
    tools.run([tools.fastboot, "erase", "metadata"], stream=True)
    # Some A/B devices do not expose a separate cache partition; warn rather than fail.
    code, _ = tools.run([tools.fastboot, "erase", "cache"], stream=True, check=False)
    if code != 0:
        print("[INFO] `fastboot erase cache` returned non-zero (normal on A/B devices without cache partition).")

    print(
        "\n====================================================================\n"
        "[FINAL SAFETY GATE BEFORE RELOCKING BOOTLOADER]\n"
        "  1. Every partition flashed cleanly with ZERO errors.\n"
        "  2. Firmware version >= previous version (no Anti-Rollback downgrade).\n"
        "  3. The phone has NOT booted into Android since flashing finished.\n"
        "  4. Carrier channel is confirmed as: " + actual_carrier + "\n"
        "====================================================================\n"
        "Watch your phone screen: when prompted, use Volume keys to select\n"
        "'Lock the bootloader' and press Power to confirm."
    )
    if not args.yes:
        ans = input("Type RELOCK to lock the bootloader now: ").strip()
        if ans != "RELOCK":
            print("Aborted before locking. Device remains unlocked in Fastboot.")
            return 1

    print("\n[STEP 3/3] Sending `fastboot oem lock`... Check your phone screen NOW!")
    code, out = tools.run([tools.fastboot, "oem", "lock"], stream=True, check=False)
    if code != 0 and "re-run" in out.lower():
        print("[FASTBOOT] Bootloader requested second confirmation; sending `fastboot oem lock` again...")
        tools.run([tools.fastboot, "oem", "lock"], stream=True)
    elif code != 0:
        print(f"[ERROR] `fastboot oem lock` failed (exit {code}).")
        return code

    # Check if device is still in fastboot (some models reboot automatically after lock)
    if tools.list_fastboot_devices():
        state = tools.fastboot_getvar("securestate")
        print(f"\n[FASTBOOT] Final securestate: {state}")
        if args.reboot or (
            not args.no_reboot
            and input("Reboot into the new Global ROM now? [Y/n]: ").strip().lower()
            in ("", "y", "yes")
        ):
            tools.run([tools.fastboot, "reboot"], stream=True)
            print("[OK] Rebooting into your new Global ROM! First boot takes 1-3 minutes.")
    else:
        print("[OK] Device is already rebooting into your new Global ROM!")
    return 0


def cmd_wizard(args: argparse.Namespace) -> int:
    print(f"=== moto-global-flasher v{__version__} Interactive Wizard ===\n")
    print("This wizard guides you safely through:")
    print("  1) Read-only device check & Motorola unlock data extraction")
    print("  2) Bootloader unlock")
    print("  3) Firmware CRC32 + MD5 verification & zero-reboot flash")
    print("  4) Carrier channel setup (e.g. teleu) & Bootloader relock\n")

    if input("Run Step 1 (device check + get unlock data)? [Y/n]: ").strip().lower() in (
        "",
        "y",
        "yes",
    ):
        rc = cmd_check(
            argparse.Namespace(
                tools_dir=args.tools_dir,
                reboot_bootloader=True,
                get_unlock_data=True,
            )
        )
        if rc != 0:
            return rc

    if input("\nRun Step 2 (unlock bootloader)? [y/N]: ").strip().lower() in ("y", "yes"):
        code = input("Paste the unlock code from Motorola email: ").strip()
        rc = cmd_unlock(
            argparse.Namespace(tools_dir=args.tools_dir, code=code, yes=False)
        )
        if rc != 0:
            return rc

    receipt_path: Optional[str] = None
    if input("\nRun Step 3 (verify & flash firmware WITHOUT reboot)? [Y/n]: ").strip().lower() in (
        "",
        "y",
        "yes",
    ):
        fw = input("Path to firmware .zip or extracted folder: ").strip().strip('"').strip("'")
        rc = cmd_flash(
            argparse.Namespace(
                tools_dir=args.tools_dir,
                firmware=fw,
                extract_dir=None,
                dry_run=False,
                force=False,
                yes=False,
            )
        )
        if rc != 0:
            return rc
        rom_dir = resolve_firmware_dir(fw)
        candidate = rom_dir / RECEIPT_FILENAME
        if candidate.is_file():
            receipt_path = str(candidate)

    if input("\nRun Step 4 (set carrier channel & relock bootloader)? [Y/n]: ").strip().lower() in (
        "",
        "y",
        "yes",
    ):
        carrier = input("Target carrier channel [teleu]: ").strip() or "teleu"
        return cmd_relock(
            argparse.Namespace(
                tools_dir=args.tools_dir,
                carrier=carrier,
                receipt=receipt_path,
                reboot=False,
                no_reboot=False,
                yes=False,
            )
        )
    return 0


# ---------------------------------------------------------------------------
# CLI entry point
# ---------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="moto_flasher.py",
        description=(
            "Cross-platform Motorola/Lenovo stock firmware flasher & safe bootloader "
            "relock tool (Windows / macOS / Linux)."
        ),
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    parser.add_argument(
        "--tools-dir",
        help="Optional directory containing adb and fastboot executables.",
    )

    sub = parser.add_subparsers(dest="command", required=True)

    p_check = sub.add_parser("check", help="Inspect device info and optionally get unlock data.")
    p_check.add_argument(
        "--reboot-bootloader",
        action="store_true",
        help="Reboot device from ADB into Fastboot mode automatically.",
    )
    p_check.add_argument(
        "--get-unlock-data",
        action="store_true",
        help="Fetch and join `fastboot oem get_unlock_data` into a single line.",
    )
    p_check.set_defaults(func=cmd_check)

    p_unlock = sub.add_parser("unlock", help="Unlock bootloader with Motorola unlock code.")
    p_unlock.add_argument("--code", required=True, help="Unlock code received from Motorola.")
    p_unlock.add_argument("-y", "--yes", action="store_true", help="Skip interactive confirmation.")
    p_unlock.set_defaults(func=cmd_unlock)

    p_verify = sub.add_parser(
        "verify", help="Verify zip CRC32 + flashfile.xml MD5 hashes without touching the phone."
    )
    p_verify.add_argument("--firmware", required=True, help="Path to firmware .zip or directory.")
    p_verify.add_argument("--extract-dir", help="Custom directory when extracting a .zip.")
    p_verify.set_defaults(func=cmd_verify)

    p_flash = sub.add_parser(
        "flash", help="Verify firmware and flash all partitions WITHOUT rebooting."
    )
    p_flash.add_argument("--firmware", required=True, help="Path to firmware .zip or directory.")
    p_flash.add_argument("--extract-dir", help="Custom directory when extracting a .zip.")
    p_flash.add_argument("--dry-run", action="store_true", help="Verify and print commands only.")
    p_flash.add_argument("--force", action="store_true", help="Bypass codename/version guard.")
    p_flash.add_argument("-y", "--yes", action="store_true", help="Skip interactive confirmation.")
    p_flash.set_defaults(func=cmd_flash)

    p_relock = sub.add_parser(
        "relock", help="Configure software carrier channel, wipe userdata, and relock bootloader."
    )
    p_relock.add_argument(
        "--carrier",
        default="teleu",
        help="Software channel to persist via UTAG (default: teleu; use retcn for CN ROM).",
    )
    p_relock.add_argument(
        "--receipt",
        help="Path to .moto_flash_receipt.json generated by `flash` for extra safety verification.",
    )
    p_relock.add_argument("--reboot", action="store_true", help="Reboot immediately after lock.")
    p_relock.add_argument("--no-reboot", action="store_true", help="Stay in Fastboot after lock.")
    p_relock.add_argument("-y", "--yes", action="store_true", help="Skip interactive confirmation.")
    p_relock.set_defaults(func=cmd_relock)

    p_wiz = sub.add_parser("wizard", help="Interactive step-by-step guided workflow.")
    p_wiz.set_defaults(func=cmd_wizard)

    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except KeyboardInterrupt:
        print("\nInterrupted by user.")
        return 130
    except Exception as exc:
        print(f"\n[ERROR] {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
