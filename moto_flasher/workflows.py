"""End-to-end workflows: check, unlock, catalog, download, verify, export, flash, relock, post-check, wizard."""

from __future__ import annotations

import argparse
import datetime
import getpass
import json
import os
import re
import sys
import time
import urllib.parse
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from . import LOLINET_AVR_BASE_URL, MOTO_UNLOCK_URL, RECEIPT_FILENAME, __version__
from .device import (
    MIN_RECOMMENDED_TOOLS_MAJOR,
    DeviceTools,
    DoctorCheckItem,
    get_install_hint_for_os,
    parse_platform_tools_version,
)
from .downloader import download_firmware, format_eta, list_mirror_directory
from .exporter import export_posix_script, export_windows_bat
from .models import PostCheckItem
from .parser import (
    assess_anti_rollback,
    check_device_compatibility,
    parse_flashfile,
    parse_unlock_data,
    parse_utag_value,
)
from .state import load_device_state, save_device_state
from .verifier import peek_flashfile_from_source, resolve_firmware_dir, verify_firmware_hashes


# ---------------------------------------------------------------------------
# Post-flash evaluation (pure logic, unit-testable)
# ---------------------------------------------------------------------------


def evaluate_post_check(
    props: Dict[str, str], expected_carrier: Optional[str] = None
) -> List[PostCheckItem]:
    items: List[PostCheckItem] = []

    model = props.get("ro.product.model", "")
    fp = props.get("ro.build.fingerprint", "")
    display_id = props.get("ro.build.display.id", "")
    android_ver = props.get("ro.build.version.release", "")
    patch = props.get("ro.build.version.security_patch", "")
    carrier = props.get("ro.carrier", "")
    vboot = props.get("ro.boot.verifiedbootstate", "")
    locked = props.get("ro.boot.flash.locked", "")
    vbmeta_state = props.get("ro.boot.vbmeta.device_state", "")
    baseband = props.get("gsm.version.baseband", "")

    items.append(
        PostCheckItem(
            "Model / OS",
            f"{model} (Android {android_ver}, {display_id})",
            "PASS" if model and display_id else "WARN",
            f"Security patch: {patch or 'unknown'}",
        )
    )
    items.append(
        PostCheckItem(
            "Build Fingerprint",
            fp or "(empty)",
            "PASS" if "release-keys" in fp else "WARN",
            "Official release-keys signature" if "release-keys" in fp else "Non-release-keys build",
        )
    )

    if expected_carrier:
        ok_carrier = carrier.lower() == expected_carrier.lower()
        items.append(
            PostCheckItem(
                "Software Channel (ro.carrier)",
                carrier or "(empty)",
                "PASS" if ok_carrier else "FAIL",
                f"Matches expected '{expected_carrier}'"
                if ok_carrier
                else f"Expected '{expected_carrier}', got '{carrier}'",
            )
        )
    else:
        items.append(
            PostCheckItem(
                "Software Channel (ro.carrier)",
                carrier or "(empty)",
                "PASS" if carrier else "WARN",
                "Note: 'teleu' is recommended for EU Global OTA on avr",
            )
        )

    items.append(
        PostCheckItem(
            "Verified Boot State",
            vboot or "(empty)",
            "PASS" if vboot.lower() == "green" else "WARN",
            "Green = official locked boot chain" if vboot.lower() == "green" else "Not green (unlocked or custom)",
        )
    )

    is_locked = locked == "1" and vbmeta_state.lower() == "locked"
    items.append(
        PostCheckItem(
            "Bootloader Lock",
            f"flash.locked={locked}, vbmeta={vbmeta_state}",
            "PASS" if is_locked else "WARN",
            "Bootloader is relocked (Play Integrity / banking apps ready)"
            if is_locked
            else "Bootloader is unlocked (normal only if you intentionally skipped relock)",
        )
    )

    items.append(
        PostCheckItem(
            "Baseband / Modem",
            baseband or "(empty)",
            "PASS" if baseband else "FAIL",
            "Modem firmware active" if baseband else "Baseband missing! Check radio flash.",
        )
    )

    return items


# ---------------------------------------------------------------------------
# Subcommand handlers
# ---------------------------------------------------------------------------


def run_doctor_checks(
    tools_dir: Optional[Path] = None,
    work_dir: Optional[Path] = None,
) -> List[DoctorCheckItem]:
    """Check Python, adb, fastboot, tool versions, OS USB prerequisites, and disk space."""
    import platform
    import shutil

    items: List[DoctorCheckItem] = []
    os_name = platform.system()

    # 1. Python version
    py_ver = sys.version_info
    py_str = f"{py_ver.major}.{py_ver.minor}.{py_ver.micro} ({os_name} {platform.machine()})"
    if (py_ver.major, py_ver.minor) >= (3, 10):
        items.append(DoctorCheckItem("Python", "PASS", py_str, "Supported Python runtime"))
    elif (py_ver.major, py_ver.minor) >= (3, 8):
        items.append(
            DoctorCheckItem("Python", "WARN", py_str, "Works on 3.8/3.9, Python 3.11+ recommended")
        )
    else:
        items.append(DoctorCheckItem("Python", "FAIL", py_str, "Python 3.8+ is required"))

    # 2. adb & fastboot discovery + version check
    found_paths: Dict[str, Optional[str]] = {"adb": None, "fastboot": None}
    for bin_name in ("adb", "fastboot"):
        try:
            bin_path = DeviceTools._find_binary(bin_name, tools_dir)
            found_paths[bin_name] = bin_path
        except FileNotFoundError:
            items.append(
                DoctorCheckItem(
                    bin_name,
                    "FAIL",
                    "not found",
                    f"Install Platform Tools: {get_install_hint_for_os(os_name)}",
                )
            )
            continue

        # Run --version
        try:
            import subprocess

            proc = subprocess.run(
                [bin_path, "--version"],
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                errors="replace",
                timeout=10,
            )
            first_line = (proc.stdout.splitlines() or ["unknown"])[0].strip()
            ver_tuple = parse_platform_tools_version(proc.stdout)
            if proc.returncode != 0:
                items.append(
                    DoctorCheckItem(bin_name, "FAIL", bin_path, f"Failed to execute: {first_line}")
                )
            elif ver_tuple is None:
                items.append(
                    DoctorCheckItem(
                        bin_name,
                        "WARN",
                        f"{bin_path} ({first_line})",
                        "Could not parse version number; ensure recent Google Platform Tools",
                    )
                )
            elif ver_tuple[0] < MIN_RECOMMENDED_TOOLS_MAJOR:
                items.append(
                    DoctorCheckItem(
                        bin_name,
                        "WARN",
                        f"{ver_tuple[0]}.{ver_tuple[1]}.{ver_tuple[2]} ({bin_path})",
                        f"Old Platform Tools (< {MIN_RECOMMENDED_TOOLS_MAJOR}.0) may fail on "
                        f"modern dynamic super partitions! Upgrade: {get_install_hint_for_os(os_name)}",
                    )
                )
            else:
                items.append(
                    DoctorCheckItem(
                        bin_name,
                        "PASS",
                        f"{ver_tuple[0]}.{ver_tuple[1]}.{ver_tuple[2]} ({bin_path})",
                        "Up-to-date Google Platform Tools",
                    )
                )
        except Exception as exc:
            items.append(DoctorCheckItem(bin_name, "FAIL", bin_path, f"Execution error: {exc}"))

    # 3. Check adb & fastboot come from the same directory (avoid mismatched old/new installs)
    if found_paths["adb"] and found_paths["fastboot"]:
        adb_parent = Path(found_paths["adb"]).resolve().parent
        fb_parent = Path(found_paths["fastboot"]).resolve().parent
        if adb_parent != fb_parent:
            items.append(
                DoctorCheckItem(
                    "Tools Consistency",
                    "WARN",
                    f"adb in {adb_parent}, fastboot in {fb_parent}",
                    "Different directories detected; pass --tools-dir to use one consistent bundle.",
                )
            )
        else:
            items.append(
                DoctorCheckItem(
                    "Tools Consistency",
                    "PASS",
                    str(adb_parent),
                    "adb and fastboot belong to the same Platform Tools installation",
                )
            )

    # 4. OS-specific USB prerequisites
    if os_name == "Linux":
        udev_dir = Path("/etc/udev/rules.d")
        has_moto = False
        if udev_dir.is_dir():
            for rule_file in udev_dir.glob("*.rules"):
                try:
                    txt = rule_file.read_text(encoding="utf-8", errors="ignore").lower()
                    if "22b8" in txt and "17ef" in txt:
                        has_moto = True
                        break
                except OSError:
                    continue
        if has_moto:
            items.append(
                DoctorCheckItem(
                    "Linux udev rules",
                    "PASS",
                    "22b8 (Motorola) & 17ef (Lenovo) present",
                    "USB permissions configured",
                )
            )
        else:
            items.append(
                DoctorCheckItem(
                    "Linux udev rules",
                    "WARN",
                    "missing 22b8/17ef rules",
                    "If adb/fastboot says 'no permissions', add Motorola (22b8) & Lenovo (17ef) udev rules.",
                )
            )
    elif os_name == "Darwin":
        items.append(
            DoctorCheckItem(
                "macOS USB backend",
                "PASS",
                "ADB_LIBUSB=1 fallback enabled",
                "Use a direct USB-C data cable; tool auto-retries ADB_LIBUSB=1 on e00002c7 errors",
            )
        )
    elif os_name == "Windows":
        items.append(
            DoctorCheckItem(
                "Windows USB driver",
                "WARN",
                "manual check required",
                "Ensure Motorola USB Drivers are installed and extract firmware to a short ASCII path (e.g. C:\\moto_rom)",
            )
        )

    # 5. Free disk space check (recommend >= 30 GiB for 12.5GB zip + extracted files)
    probe = (work_dir or Path.cwd()).expanduser().resolve()
    while not probe.exists() and probe.parent != probe:
        probe = probe.parent
    free_gib = shutil.disk_usage(probe).free / (1024 ** 3)
    if free_gib >= 30.0:
        items.append(
            DoctorCheckItem(
                "Disk Space",
                "PASS",
                f"{free_gib:.1f} GiB free at {probe}",
                "Enough room for downloading & extracting large (~12.5 GB) stock ROMs",
            )
        )
    else:
        items.append(
            DoctorCheckItem(
                "Disk Space",
                "WARN",
                f"{free_gib:.1f} GiB free at {probe}",
                "Recommend at least 30 GiB free when downloading & extracting full Motorola ROMs",
            )
        )

    return items


def cmd_doctor(args: argparse.Namespace) -> int:
    tools_dir = Path(args.tools_dir) if args.tools_dir else None
    work_dir = Path(args.work_dir) if getattr(args, "work_dir", None) else None
    items = run_doctor_checks(tools_dir=tools_dir, work_dir=work_dir)

    print(f"=== ENVIRONMENT & PREREQUISITES DOCTOR (moto-global-flasher v{__version__}) ===")
    has_fail = False
    for it in items:
        if it.status == "FAIL":
            has_fail = True
        print(f"  [{it.status:4s}] {it.name:20s}: {it.value}")
        print(f"         -> {it.detail}")

    # Optional live connection probe if both adb & fastboot exist
    if not has_fail and not getattr(args, "no_device_probe", False):
        try:
            tools = DeviceTools(tools_dir)
            fb_devs = tools.list_fastboot_devices()
            adb_devs = tools.list_adb_devices() if not fb_devs else []
            if fb_devs:
                print(f"\n[LIVE] Fastboot device ready: {fb_devs[0][0]} ({fb_devs[0][1]})")
            elif adb_devs:
                print(f"\n[LIVE] ADB device ready: {adb_devs[0]}")
            else:
                print("\n[LIVE] No device currently connected (connect phone when ready).")
        except Exception as exc:
            print(f"\n[LIVE] Device probe skipped: {exc}")

    if has_fail:
        print("\n[RESULT] Environment check FAILED. Fix the [FAIL] items above before flashing.")
        return 1
    print("\n[RESULT] Prerequisites look good! You are ready to proceed.")
    return 0


def cmd_check(args: argparse.Namespace) -> int:
    tools = DeviceTools(Path(args.tools_dir) if args.tools_dir else None)
    print(f"[TOOLS] adb:      {tools.adb}")
    print(f"[TOOLS] fastboot: {tools.fastboot}")
    _, fb_ver = tools.run([tools.fastboot, "--version"], check=False)
    print(f"[TOOLS] {fb_ver.splitlines()[0] if fb_ver else 'unknown version'}")

    fb_devs = tools.list_fastboot_devices()
    if not fb_devs:
        adb_dev = tools.require_single_adb_device()
        print(f"\n[ADB] Connected: {adb_dev}")
        props = {
            "device": tools.adb_getprop("ro.product.device"),
            "model": tools.adb_getprop("ro.product.model"),
            "sku": tools.adb_getprop("ro.boot.hardware.sku"),
            "android": tools.adb_getprop("ro.build.version.release"),
            "security_patch": tools.adb_getprop("ro.build.version.security_patch"),
            "display_id": tools.adb_getprop("ro.build.display.id"),
            "fingerprint": tools.adb_getprop("ro.build.fingerprint"),
            "carrier": tools.adb_getprop("ro.carrier"),
            "verifiedbootstate": tools.adb_getprop("ro.boot.verifiedbootstate"),
            "slot": tools.adb_getprop("ro.boot.slot_suffix"),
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
                print("[WARN] Battery is below 50%. Charge to at least 60% before flashing!")

        if args.reboot_bootloader:
            print("\n[ADB] Rebooting into Fastboot mode (no data is modified)...")
            tools.run([tools.adb, "reboot", "bootloader"])
            for _ in range(30):
                time.sleep(1)
                fb_devs = tools.list_fastboot_devices()
                if fb_devs:
                    break
        else:
            print(
                "\nNext: run with --reboot-bootloader --get-unlock-data to fetch the "
                "single-line Motorola unlock string (still 100% read-only)."
            )
            return 0

    if not fb_devs:
        tools.print_os_connection_help(mode="fastboot")
        print("[ERROR] Timed out waiting for Fastboot device.")
        return 1

    print(f"\n[FASTBOOT] Connected: {fb_devs[0][0]} ({fb_devs[0][1]})")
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
        print(
            "Tip: Test eligibility on the portal BEFORE backing up or wiping. "
            "If the portal button stays disabled, double-check there are no trailing spaces."
        )
    return 0


def cmd_unlock(args: argparse.Namespace) -> int:
    tools = DeviceTools(Path(args.tools_dir) if args.tools_dir else None)
    serial = tools.require_single_fastboot_serial()

    raw_code = args.code if args.code is not None else os.environ.get("MOTO_UNLOCK_CODE", "")
    if not raw_code:
        raw_code = getpass.getpass("Enter Motorola 20-character unlock code (input hidden): ")
    code = raw_code.strip()
    if len(code) < 10 or not re.fullmatch(r"[A-Za-z0-9]+", code):
        print("[ERROR] Unlock code format looks invalid. Copy the exact code from Motorola's email.")
        return 1

    state = tools.fastboot_getvar("securestate")
    print(f"[FASTBOOT] Device {serial} | current securestate: {state}")
    if "unlocked" in state.lower():
        print("[INFO] Bootloader is already unlocked. Keep the phone in Fastboot for flashing.")
        return 0

    print("\n[WARNING] Unlocking the bootloader WILL WIPE ALL USER DATA on this device!")
    print("          Keep your eyes on the phone screen: when the confirmation prompt appears,")
    print("          use Volume keys to select 'Unlock the bootloader' and press Power within ~45s.")
    if not args.yes:
        ans = input("Type UNLOCK to proceed: ").strip()
        if ans != "UNLOCK":
            print("Aborted.")
            return 1

    print("\n[FASTBOOT] Sending unlock command... Watch your phone screen NOW!")
    rc, out = tools.run([tools.fastboot, "oem", "unlock", code], stream=True, check=False)
    if rc != 0 and "re-run" in out.lower():
        print("[FASTBOOT] Bootloader requested second confirmation; re-sending unlock command...")
        tools.run([tools.fastboot, "oem", "unlock", code], stream=True)
    elif rc != 0:
        print(
            "\n[ERROR] Unlock failed. Common causes:\n"
            "  1) The on-screen confirmation prompt timed out (~45s) — re-run and confirm promptly.\n"
            "  2) 'OEM Unlocking' in Developer Options was not enabled (on brand-new phones it can\n"
            "     stay greyed out for up to 7 days of online usage)."
        )
        return rc

    if tools.list_fastboot_devices():
        new_state = tools.fastboot_getvar("securestate")
        print(f"\n[FASTBOOT] Post-unlock securestate: {new_state}")
        if "unlocked" in new_state.lower():
            print(
                "[OK] Bootloader unlocked and device stayed in Fastboot!\n"
                "     You do NOT need to boot into Android — proceed directly to `flash`."
            )
            return 0
    print("[INFO] Device may be rebooting to factory-reset. Re-enter Fastboot before flashing.")
    return 0


def cmd_catalog(args: argparse.Namespace) -> int:
    url = args.url or LOLINET_AVR_BASE_URL
    if args.channel:
        channel = args.channel.strip("/").upper()
        url = url.rstrip("/") + f"/{channel}/"
    print(f"[CATALOG] Listing {url} ...")
    entries = list_mirror_directory(url)
    if not entries:
        print("[WARN] No .zip files or subdirectories found.")
        return 1
    print(f"\n=== FOUND {len(entries)} ENTRIES ===")
    for item in entries:
        full_url = urllib.parse.urljoin(url, item)
        print(f"  - {Path(item).name or item}")
        print(f"    {full_url}")
    print(
        "\n[REMINDER] Always pick a firmware version EQUAL TO or NEWER than your phone's\n"
        "           current Android version & build number to avoid Anti-Rollback bricks!"
    )
    return 0


def cmd_download(args: argparse.Namespace) -> int:
    url = args.url.strip()
    out_dir = Path(args.output_dir).expanduser().resolve()
    filename = args.filename or Path(url.split("?")[0]).name or "firmware.zip"
    dest = out_dir / filename
    saved = download_firmware(url, dest)
    if args.verify:
        rom_dir = resolve_firmware_dir(str(saved), args.extract_dir)
        spec = parse_flashfile(rom_dir / "flashfile.xml")
        verify_firmware_hashes(spec, verbose=True)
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
    print(f"  fb_mode_set     : {'YES' if spec.has_fb_mode_set else 'NO'}")
    print(f"  fb_mode_clear   : {'YES' if spec.has_fb_mode_clear else 'NO'}")
    print()
    verify_firmware_hashes(spec, verbose=True)

    print("\n=== PLANNED FASTBOOT COMMANDS (ZERO REBOOT) ===")
    for i, step in enumerate(spec.steps, start=1):
        fb_args = step.to_fastboot_args()
        if fb_args:
            print(f"  [{i:02d}/{len(spec.steps):02d}] fastboot {' '.join(fb_args)}")
    if spec.skipped_reboots:
        print("\n[INFO] Intentionally skipped reboot step(s) so the device stays in Fastboot.")
    return 0


def cmd_export_script(args: argparse.Namespace) -> int:
    rom_dir = resolve_firmware_dir(args.firmware, args.extract_dir)
    spec = parse_flashfile(rom_dir / "flashfile.xml")
    if not args.skip_hash:
        verify_firmware_hashes(spec, verbose=True)

    out_dir = Path(args.output_dir).expanduser().resolve() if args.output_dir else spec.rom_dir
    out_dir.mkdir(parents=True, exist_ok=True)
    sh_path = export_posix_script(spec, out_dir / "flash_safe_no_reboot.sh")
    bat_path = export_windows_bat(spec, out_dir / "flash_safe_no_reboot.bat")

    print("\n[OK] Exported standalone zero-reboot flash scripts:")
    print(f"  macOS / Linux : {sh_path}")
    print(f"  Windows       : {bat_path}")
    print("Note: Place/run the exported script inside the extracted firmware directory.")
    return 0


def run_flash(args: argparse.Namespace) -> Tuple[int, Optional[Path]]:
    # Offline dry-run mode: verify archive/hashes and print plan without needing a phone
    if args.dry_run:
        rom_dir = resolve_firmware_dir(args.firmware, args.extract_dir)
        spec = parse_flashfile(rom_dir / "flashfile.xml")
        print("\n=== FIRMWARE METADATA ===")
        print(f"  rom_dir         : {spec.rom_dir}")
        print(f"  phone_model     : {spec.phone_model}")
        print(f"  software_version: {spec.software_version}")
        print(f"  total steps     : {len(spec.steps)} (skipped reboots: {len(spec.skipped_reboots)})")
        verify_firmware_hashes(spec, verbose=True)
        print("\n[DRY-RUN] Integrity checks passed. Planned commands (NO reboot):")
        for i, step in enumerate(spec.steps, start=1):
            fb_args = step.to_fastboot_args()
            if fb_args:
                print(f"  [{i:02d}/{len(spec.steps):02d}] fastboot {' '.join(fb_args)}")
        return 0, None

    # 1. FAIL-FAST: Check device connection, BL unlock state, battery, codename & ARB BEFORE 12GB extraction!
    tools = DeviceTools(Path(args.tools_dir) if args.tools_dir else None)
    serial = tools.require_single_fastboot_serial()

    product = tools.fastboot_getvar("product")
    securestate = tools.fastboot_getvar("securestate")
    current_slot = tools.fastboot_getvar("current-slot")
    voltage_str = tools.fastboot_getvar("battery-voltage")
    current_fp = tools.fastboot_get_multiline_var("ro.build.fingerprint")

    peek_spec = peek_flashfile_from_source(args.firmware)
    arb = assess_anti_rollback(current_fp, peek_spec.software_version)

    print("\n=== PRE-FLASH DEVICE & FIRMWARE SAFETY CHECK ===")
    print(f"  device serial   : {serial}")
    print(f"  device product  : {product}")
    print(f"  firmware model  : {peek_spec.phone_model}")
    print(f"  current build   : {current_fp or '(unavailable in fastboot)'}")
    print(f"  target build    : {peek_spec.software_version}")
    print(f"  anti-rollback   : [{arb.status.upper()}] {arb.reason}")
    print(f"  current slot    : {current_slot}")
    print(f"  securestate     : {securestate}")
    print(f"  battery-voltage : {voltage_str} mV")
    print(
        f"  planned steps   : {len(peek_spec.steps)} "
        f"(skipped reboots: {len(peek_spec.skipped_reboots)})"
    )

    if peek_spec.has_fb_mode_set and not peek_spec.has_fb_mode_clear:
        print(
            "[WARN] flashfile.xml runs fb_mode_set WITHOUT fb_mode_clear! "
            "Device may loop back into Fastboot until fb_mode_clear is run."
        )

    if "locked" in securestate.lower() and "unlocked" not in securestate.lower():
        print("[ERROR] Bootloader is LOCKED. Unlock the bootloader first!")
        return 1, None

    m_mv = re.search(r"(\d+)", voltage_str or "")
    if m_mv:
        mv = int(m_mv.group(1))
        if mv < 3800:
            print(
                f"[ERROR] Battery voltage is too low ({mv} mV < 3800 mV). "
                "Charge the phone before flashing! (Use --allow-low-battery to override.)"
            )
            if not args.allow_low_battery:
                return 1, None

    if not check_device_compatibility(product, peek_spec.phone_model):
        print(
            f"[ERROR] Device codename ({product!r}) does not match firmware model "
            f"({peek_spec.phone_model!r})! Refusing to flash."
        )
        if not args.force:
            return 1, None
        print("[WARN] Overriding codename check because --force was passed.")

    is_downgrade = arb.status == "danger_downgrade"
    if is_downgrade:
        print(
            "\n====================================================================\n"
            "[HIGH-RISK DOWNGRADE DETECTED]\n"
            f"  {arb.reason}\n"
            "  - Flashing an older version may fail or brick due to Anti-Rollback.\n"
            "  - RELOCKING THE BOOTLOADER AFTER A DOWNGRADE WILL BE STRICTLY FORBIDDEN\n"
            "    by this tool because locking over a downgrade almost certainly hard-bricks.\n"
            "===================================================================="
        )
        allow_dg = getattr(args, "allow_downgrade", False) or getattr(args, "force", False)
        if args.yes:
            if not allow_dg:
                print(
                    "[ERROR] Refusing downgrade in non-interactive (--yes) mode. "
                    "Pass --allow-downgrade to confirm (relock will remain disabled)."
                )
                return 1, None
            print("[WARN] Proceeding with downgrade (--allow-downgrade); relocking will be BLOCKED.")
        else:
            ans_dg = input(
                "Do you STILL want to flash this OLDER firmware (relock will be disabled)?\n"
                "Type DOWNGRADE to continue, or anything else to abort: "
            ).strip()
            if ans_dg != "DOWNGRADE":
                print("Aborted safely before extracting or flashing.")
                return 1, None
            print("[WARN] Downgrade confirmed by user. Relocking will be STRICTLY DISABLED.")
    elif arb.status == "unknown":
        print(
            "\n[WARN] Anti-Rollback status is UNKNOWN (could not numerically compare versions).\n"
            "       Manually confirm that target build >= current build before proceeding!"
        )

    # 2. Extract (if .zip) and perform full CRC32 + per-image MD5/SHA integrity verification
    rom_dir = resolve_firmware_dir(args.firmware, args.extract_dir)
    spec = parse_flashfile(rom_dir / "flashfile.xml")
    verified_count, total_flash_bytes = verify_firmware_hashes(spec, verbose=True)

    if is_downgrade:
        print(
            "\n[REMINDER] Downgrade flash mode: DO NOT relock the bootloader after flashing!"
        )
    else:
        print(
            "\n[REMINDER] This tool WILL NOT reboot after flashing so you can safely relock.\n"
            "           If you only want to test Global ROM unlocked first, you can reboot\n"
            "           manually afterward — but NEVER relock after booting into Android\n"
            "           without doing a clean zero-reboot re-flash first!"
        )
    if not args.yes:
        ans = input("Type FLASH to start flashing all partitions: ").strip()
        if ans != "FLASH":
            print("Aborted.")
            return 1, None

    log_path = rom_dir / f"flash_{datetime.datetime.now().strftime('%Y%m%d_%H%M%S')}.log"
    receipt_path = rom_dir / RECEIPT_FILENAME
    total = len(spec.steps)
    started_at = time.time()
    flashed_bytes = 0

    # 3. Immediately invalidate any previous 'success' receipt BEFORE writing a single partition!
    base_state = {
        "version": __version__,
        "status": "in_progress",
        "started_at_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "serial": serial,
        "product": product,
        "current_slot": current_slot,
        "firmware_model": spec.phone_model,
        "software_version": spec.software_version,
        "verified_images": verified_count,
        "steps_total": total,
        "fb_mode_clear_executed": False,
        "anti_rollback_status": arb.status,
        "downgrade": is_downgrade,
        "relock_allowed": False,
        "relocked": False,
        "rebooted": False,
        "log_file": str(log_path),
    }
    save_device_state(serial, base_state, receipt_path=receipt_path)

    print(f"\n[FLASH] Starting {total} steps (log: {log_path})")
    print("[FLASH] DO NOT unplug the USB cable or press any buttons on the phone!\n")

    with log_path.open("w", encoding="utf-8") as logf:
        for i, step in enumerate(spec.steps, start=1):
            fb_args = step.to_fastboot_args()
            if fb_args is None:
                continue

            step_bytes = (
                (rom_dir / step.filename).stat().st_size
                if step.operation == "flash" and step.filename
                else 0
            )
            elapsed_so_far = max(0.001, time.time() - started_at)
            if total_flash_bytes > 0 and flashed_bytes > 0:
                pct = flashed_bytes * 100.0 / total_flash_bytes
                rate = flashed_bytes / elapsed_so_far
                eta_str = format_eta((total_flash_bytes - flashed_bytes) / max(rate, 1.0))
                progress_tag = f"{pct:5.1f}% | ETA {eta_str}"
            else:
                progress_tag = "starting..."

            cmd = [tools.fastboot] + fb_args
            banner = f"[{i:02d}/{total:02d} | {progress_tag}] Running: fastboot {' '.join(fb_args)}\n"
            sys.stdout.write(banner)
            sys.stdout.flush()
            logf.write(banner)

            code, out = tools.run(cmd, cwd=rom_dir, stream=True, check=False)
            logf.write(out)
            logf.flush()

            if code != 0:
                failed_state = dict(
                    base_state,
                    status="failed",
                    failed_step=i,
                    failed_command="fastboot " + " ".join(fb_args),
                    failed_at_utc=datetime.datetime.now(datetime.timezone.utc).isoformat(),
                    relock_allowed=False,
                )
                save_device_state(serial, failed_state, receipt_path=receipt_path)
                print(
                    f"\n[ERROR] Step [{i:02d}/{total:02d}] FAILED (exit {code})!\n"
                    "        STOPPED IMMEDIATELY. Device state marked FAILED — RELOCK IS BLOCKED!\n"
                    f"        Inspect full log: {log_path}"
                )
                return code, None

            flashed_bytes += step_bytes

    elapsed = time.time() - started_at
    receipt = dict(
        base_state,
        status="success",
        completed_at_utc=datetime.datetime.now(datetime.timezone.utc).isoformat(),
        steps_executed=total,
        fb_mode_clear_executed=spec.has_fb_mode_clear,
        relock_allowed=not is_downgrade,
        relocked=False,
        rebooted=False,
    )
    save_device_state(serial, receipt, receipt_path=receipt_path)

    if is_downgrade:
        print(
            f"\n[OK] ALL {total}/{total} DOWNGRADE FLASH STEPS COMPLETED IN {elapsed:.1f}s.\n"
            f"     Device {serial} is STILL in Fastboot mode.\n"
            f"     Receipt saved: {receipt_path}\n\n"
            "[CRITICAL] RELOCKING IS FORBIDDEN AFTER A DOWNGRADE FLASH!\n"
            "           Keep the bootloader UNLOCKED and reboot directly:\n"
            "             fastboot oem config carrier teleu && fastboot reboot"
        )
    else:
        print(
            f"\n[OK] ALL {total}/{total} FLASH STEPS COMPLETED IN {elapsed:.1f}s WITH ZERO ERRORS!\n"
            f"     Device {serial} is STILL in Fastboot mode (NOT rebooted).\n"
            f"     Receipt saved: {receipt_path}\n\n"
            "Option 1 — Relock now (DO NOT boot into Android first!):\n"
            "  python3 moto_flasher.py relock --carrier teleu\n\n"
            "Option 2 — Try Global ROM unlocked first (safe preview):\n"
            "  fastboot oem config carrier teleu && fastboot reboot\n"
            "  (If you decide to relock later, re-run `flash` cleanly without rebooting first!)"
        )
    return 0, receipt_path


def cmd_flash(args: argparse.Namespace) -> int:
    rc, _ = run_flash(args)
    return rc


def _validate_receipt_record(data: Dict, serial: str, label: str) -> Optional[str]:
    """Validate a flash receipt / device state record. Returns error message or None if valid."""
    if data.get("rebooted") is True and not data.get("downgrade") and not data.get("relocked"):
        return (
            f"RELOCK BLOCKED ({label}): This device already booted into Android after the last flash.\n"
            "Never relock after booting into Android. Re-run `moto_flasher.py flash` cleanly\n"
            "WITHOUT rebooting first, then run `relock` immediately in Fastboot."
        )
    if (
        data.get("downgrade") is True
        or data.get("relock_allowed") is False
        or data.get("anti_rollback_status") == "danger_downgrade"
    ):
        return (
            f"RELOCK FORBIDDEN ({label}): Records a DOWNGRADE or disallowed relock state!\n"
            "Relocking after a downgrade carries extreme Anti-Rollback hard-brick risk and is\n"
            "strictly blocked. Keep the bootloader unlocked or flash a version >= previous."
        )
    if data.get("status") != "success":
        return (
            f"RELOCK BLOCKED ({label}): Last flash status is {data.get('status')!r} (not 'success').\n"
            "Complete a clean zero-error flash before relocking!"
        )
    if data.get("relocked") is True or data.get("rebooted") is not False:
        return (
            f"RELOCK BLOCKED ({label}): This flash receipt was already consumed "
            f"(relocked={data.get('relocked')}, rebooted={data.get('rebooted')}).\n"
            "Re-flash cleanly without rebooting before attempting to relock again."
        )
    if data.get("serial") and data["serial"] != serial:
        return (
            f"DEVICE SERIAL MISMATCH ({label}): Receipt belongs to {data['serial']!r}, "
            f"but connected Fastboot device is {serial!r}."
        )
    log_file = Path(data.get("log_file", "")) if data.get("log_file") else None
    if log_file and log_file.is_file():
        log_text = log_file.read_text(encoding="utf-8", errors="replace")
        if re.search(r"FAILED|fastboot:\s*error", log_text, re.IGNORECASE):
            return f"Detected error markers inside flash log ({log_file}). Refusing to relock!"
    return None


def cmd_relock(args: argparse.Namespace) -> int:
    tools = DeviceTools(Path(args.tools_dir) if args.tools_dir else None)

    # Guard against accidental Android boot between `flash` and `relock`
    if not tools.list_fastboot_devices():
        adb_devs = tools.list_adb_devices()
        if adb_devs:
            for entry in adb_devs:
                adb_serial = entry.split()[0]
                st = load_device_state(adb_serial)
                if st and st.get("status") == "success" and st.get("rebooted") is False:
                    st["rebooted"] = True
                    st["relock_allowed"] = False
                    save_device_state(adb_serial, st)
            print(
                "[CRITICAL] Detected phone booted into Android (ADB mode) instead of Fastboot!\n"
                "           If you intend to relock the bootloader, you MUST NEVER boot into\n"
                "           Android after flashing. Relocking after booting can trigger Verified\n"
                "           Boot failure ('No OS found') or a hard brick.\n"
                "           Saved flash receipt has been invalidated. Re-run `moto_flasher.py flash`\n"
                "           cleanly WITHOUT rebooting first, then run `relock` immediately in Fastboot."
            )
            return 1

    serial = tools.require_single_fastboot_serial()

    # Always consult per-serial global state first so users cannot bypass downgrade/failure bans
    global_state = load_device_state(serial)
    explicit_receipt_path: Optional[Path] = None
    active_record: Optional[Dict] = None

    if global_state is not None:
        # Hard block if this device's latest recorded flash was a downgrade or failed/in_progress
        if (
            global_state.get("downgrade") is True
            or global_state.get("relock_allowed") is False
            or global_state.get("anti_rollback_status") == "danger_downgrade"
            or global_state.get("status") in ("in_progress", "failed")
        ):
            err = _validate_receipt_record(global_state, serial, "latest device state")
            print(f"[ERROR] {err}")
            return 1

    if args.receipt:
        explicit_receipt_path = Path(args.receipt).expanduser().resolve()
        if not explicit_receipt_path.is_file():
            print(f"[ERROR] Flash receipt not found: {explicit_receipt_path}")
            return 1
        active_record = json.loads(explicit_receipt_path.read_text(encoding="utf-8"))
        err = _validate_receipt_record(active_record, serial, str(explicit_receipt_path))
        if err:
            print(f"[ERROR] {err}")
            return 1
    elif global_state is not None:
        err = _validate_receipt_record(global_state, serial, "saved device state")
        if err:
            print(f"[ERROR] {err}")
            return 1
        active_record = global_state
    else:
        if not getattr(args, "ignore_receipt", False):
            print(
                f"[ERROR] No flash receipt or saved state found for device {serial}.\n"
                "        Flash cleanly with `moto_flasher.py flash` first (auto-recorded per serial),\n"
                "        or pass --receipt <path>. Only pass --ignore-receipt if you are 100% sure\n"
                "        every partition flashed with zero errors, no downgrade occurred, and the\n"
                "        phone has NEVER booted into Android since flashing."
            )
            return 1
        print(
            "[WARN] --ignore-receipt specified: proceeding without a verified flash receipt!\n"
            "       Make 100% sure ALL partitions flashed cleanly, no downgrade, and NOT rebooted."
        )

    if active_record is not None:
        if active_record.get("fb_mode_clear_executed") is False:
            print("[WARN] Receipt indicates flashfile.xml did not execute fb_mode_clear.")
        # Warn if receipt is older than 2 hours
        ts = active_record.get("completed_at_utc")
        if isinstance(ts, str):
            try:
                completed_dt = datetime.datetime.fromisoformat(ts.replace("Z", "+00:00"))
                age_hours = (
                    datetime.datetime.now(datetime.timezone.utc) - completed_dt
                ).total_seconds() / 3600.0
                if age_hours > 2.0:
                    print(
                        f"[WARN] This flash receipt is {age_hours:.1f} hours old! "
                        "Confirm the phone has NEVER rebooted into Android during this time."
                    )
            except ValueError:
                pass
        print(
            f"[OK] Verified clean flash state for device {serial}: "
            f"{active_record.get('software_version')} "
            f"({active_record.get('steps_executed')} steps, 0 errors)."
        )

    carrier = args.carrier.strip().lower()
    if not re.fullmatch(r"[a-z0-9_]+", carrier):
        print(f"[ERROR] Invalid carrier channel name: {carrier!r}")
        return 1

    print(
        "\n====================================================================\n"
        "[PRE-RELOCK SAFETY GATE — NO DEVICE CHANGES MADE YET]\n"
        f"  - Connected device : {serial}\n"
        f"  - Target carrier   : {carrier}\n"
        "  - Planned actions  : (1) Set carrier UTAG -> (2) Wipe userdata/metadata/cache\n"
        "                       -> (3) Execute `fastboot oem lock`\n"
        "  - Verify carefully : ALL flash steps had ZERO errors, version >= previous,\n"
        "                       and phone has NOT booted into Android since flashing.\n"
        "====================================================================\n"
        "Watch your phone screen: after typing RELOCK, confirm on the phone with\n"
        "Volume + Power keys within ~45 seconds."
    )
    if not args.yes:
        ans = input("Type RELOCK to configure carrier, wipe userdata, and lock bootloader: ").strip()
        if ans != "RELOCK":
            print("Aborted cleanly. No carrier change, wipe, or lock was performed.")
            return 1

    print(f"\n[STEP 1/3] Setting software channel (`fastboot oem config carrier {carrier}`)...")
    tools.run([tools.fastboot, "oem", "config", "carrier", carrier], stream=True)

    _, utag_raw = tools.run([tools.fastboot, "oem", "config", "carrier"])
    actual_carrier = parse_utag_value(utag_raw, "carrier")
    if actual_carrier != carrier:
        print(
            f"[ERROR] Carrier UTAG readback mismatch: expected {carrier!r}, got {actual_carrier!r}.\n"
            "        Aborting before wipe and relock!"
        )
        return 1
    print(f"[OK] Confirmed carrier UTAG persisted as: {actual_carrier}")

    print("\n[STEP 2/3] Wiping userdata, metadata, and cache...")
    tools.run([tools.fastboot, "erase", "userdata"], stream=True)
    tools.run([tools.fastboot, "erase", "metadata"], stream=True)
    code, _ = tools.run([tools.fastboot, "erase", "cache"], stream=True, check=False)
    if code != 0:
        print("[INFO] `fastboot erase cache` returned non-zero (normal on some A/B devices).")

    print("\n[STEP 3/3] Sending `fastboot oem lock`... Watch your phone screen NOW!")
    code, out = tools.run([tools.fastboot, "oem", "lock"], stream=True, check=False)
    if code != 0 and "re-run" in out.lower():
        print("[FASTBOOT] Bootloader requested second confirmation; sending `fastboot oem lock` again...")
        tools.run([tools.fastboot, "oem", "lock"], stream=True)
    elif code != 0:
        print(f"[ERROR] `fastboot oem lock` failed (exit {code}).")
        return code

    did_reboot = False
    if tools.list_fastboot_devices():
        state = tools.fastboot_getvar("securestate")
        print(f"\n[FASTBOOT] Final securestate: {state}")
        should_reboot = args.reboot or (
            not args.no_reboot
            and input("Reboot into the new Global ROM now? [Y/n]: ").strip().lower()
            in ("", "y", "yes")
        )
        if should_reboot:
            tools.run([tools.fastboot, "reboot"], stream=True)
            did_reboot = True
            print("[OK] Rebooting into your new Global ROM! First boot takes 1-3 minutes.")
    else:
        did_reboot = True
        print("[OK] Device is already rebooting into your new Global ROM!")

    # Mark receipt & global state as consumed so this receipt cannot be reused later
    consumed = dict(
        active_record or {"serial": serial, "status": "success"},
        relocked=True,
        relocked_at_utc=datetime.datetime.now(datetime.timezone.utc).isoformat(),
        carrier=actual_carrier,
        rebooted=did_reboot,
    )
    save_device_state(serial, consumed, receipt_path=explicit_receipt_path)
    return 0


def cmd_post_check(args: argparse.Namespace) -> int:
    tools = DeviceTools(Path(args.tools_dir) if args.tools_dir else None)
    adb_dev = tools.require_single_adb_device()

    keys = (
        "ro.product.device",
        "ro.product.model",
        "ro.build.version.release",
        "ro.build.version.security_patch",
        "ro.build.display.id",
        "ro.build.fingerprint",
        "ro.carrier",
        "ro.boot.verifiedbootstate",
        "ro.boot.flash.locked",
        "ro.boot.vbmeta.device_state",
        "gsm.version.baseband",
    )
    props = {k: tools.adb_getprop(k) for k in keys}
    items = evaluate_post_check(props, expected_carrier=args.expected_carrier)

    print(f"\n=== POST-FLASH VERIFICATION REPORT ({adb_dev}) ===")
    has_fail = False
    for it in items:
        if it.status == "FAIL":
            has_fail = True
        print(f"  [{it.status:4s}] {it.name:30s}: {it.value}")
        print(f"         -> {it.detail}")

    print("\nNote: 'OEM Unlocking' being greyed out after relocking is normal; it re-enables after 7-10 days online.")
    return 1 if has_fail else 0


def cmd_wizard(args: argparse.Namespace) -> int:
    print(f"=== moto-global-flasher v{__version__} Interactive Wizard ===\n")
    print("[PRE-CHECK] Verifying adb, fastboot, and local environment...")
    doc_rc = cmd_doctor(
        argparse.Namespace(
            tools_dir=args.tools_dir,
            work_dir=None,
            no_device_probe=True,
        )
    )
    if doc_rc != 0:
        return doc_rc

    print("\nGuided workflow:")
    print("  1) Read-only device inspection & Motorola unlock data extraction")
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

    # Smart check before Step 2: skip unlock automatically if bootloader is already unlocked
    already_unlocked = False
    try:
        tools = DeviceTools(Path(args.tools_dir) if args.tools_dir else None)
        if tools.list_fastboot_devices():
            st = tools.fastboot_getvar("securestate")
            already_unlocked = "unlocked" in st.lower()
    except Exception:
        pass

    if already_unlocked:
        print("\n[INFO] Bootloader is already UNLOCKED — skipping Step 2.")
    else:
        print(
            "\n[STEP 2] Unlock Bootloader:\n"
            "  Submit the single-line unlock data on Motorola's portal and wait for the email.\n"
            "  Paste your 20-character unlock code below (input hidden), press Enter to skip, or type 'q' to exit."
        )
        code = getpass.getpass("Unlock code (hidden; Enter to skip / 'q' to quit): ").strip()
        if code.lower() == "q":
            print("Exiting wizard. Re-run `wizard` once you receive your unlock code.")
            return 0
        if code:
            rc = cmd_unlock(argparse.Namespace(tools_dir=args.tools_dir, code=code, yes=False))
            if rc != 0:
                return rc

    receipt_path: Optional[str] = None
    relock_forbidden = False
    if input("\nRun Step 3 (verify & flash firmware WITHOUT reboot)? [Y/n]: ").strip().lower() in (
        "",
        "y",
        "yes",
    ):
        fw = input("Path to firmware .zip or extracted folder: ").strip().strip('"').strip("'")
        rc, generated_receipt = run_flash(
            argparse.Namespace(
                tools_dir=args.tools_dir,
                firmware=fw,
                extract_dir=None,
                dry_run=False,
                allow_downgrade=False,
                force=False,
                allow_low_battery=False,
                yes=False,
            )
        )
        if rc != 0:
            return rc
        if generated_receipt and generated_receipt.is_file():
            receipt_path = str(generated_receipt)
            rdata = json.loads(generated_receipt.read_text(encoding="utf-8"))
            if rdata.get("downgrade") is True or rdata.get("relock_allowed") is False:
                relock_forbidden = True

    if relock_forbidden:
        print(
            "\n[BLOCKED] Step 4 (relock bootloader) has been SKIPPED because Step 3 flashed a\n"
            "          DOWNGRADE firmware. Keep the bootloader UNLOCKED to avoid a hard brick!"
        )
        if input(
            "Configure carrier channel and reboot into Android (UNLOCKED) now? [Y/n]: "
        ).strip().lower() in ("", "y", "yes"):
            carrier = input("Target carrier channel [teleu]: ").strip().lower() or "teleu"
            tools = DeviceTools(Path(args.tools_dir) if args.tools_dir else None)
            serial = tools.require_single_fastboot_serial()
            tools.run([tools.fastboot, "oem", "config", "carrier", carrier], stream=True)
            tools.run([tools.fastboot, "reboot"], stream=True)
            st = load_device_state(serial) or {"serial": serial, "downgrade": True, "relock_allowed": False}
            st["rebooted"] = True
            st["carrier"] = carrier
            save_device_state(
                serial,
                st,
                receipt_path=Path(receipt_path) if receipt_path else None,
            )
            print("[OK] Carrier set and rebooting into Android (bootloader remains unlocked).")
        return 0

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
                ignore_receipt=False,
                reboot=False,
                no_reboot=False,
                yes=False,
            )
        )
    return 0
