"""End-to-end workflows: check, unlock, catalog, download, verify, export, flash, relock, post-check, wizard."""

from __future__ import annotations

import argparse
import datetime
import json
import re
import sys
import time
import urllib.parse
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from . import LOLINET_AVR_BASE_URL, MOTO_UNLOCK_URL, RECEIPT_FILENAME, __version__
from .device import DeviceTools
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
from .verifier import resolve_firmware_dir, verify_firmware_hashes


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

    code = args.code.strip()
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
    rom_dir = resolve_firmware_dir(args.firmware, args.extract_dir)
    spec = parse_flashfile(rom_dir / "flashfile.xml")

    print("\n=== FIRMWARE METADATA ===")
    print(f"  rom_dir         : {spec.rom_dir}")
    print(f"  phone_model     : {spec.phone_model}")
    print(f"  software_version: {spec.software_version}")
    print(f"  total steps     : {len(spec.steps)} (skipped reboots: {len(spec.skipped_reboots)})")

    if spec.has_fb_mode_set and not spec.has_fb_mode_clear:
        print(
            "[WARN] flashfile.xml runs fb_mode_set WITHOUT fb_mode_clear! "
            "Device may loop back into Fastboot until fb_mode_clear is run."
        )

    verified_count, total_flash_bytes = verify_firmware_hashes(spec, verbose=True)

    if args.dry_run:
        print("\n[DRY-RUN] Integrity checks passed. Planned commands (NO reboot):")
        for i, step in enumerate(spec.steps, start=1):
            fb_args = step.to_fastboot_args()
            if fb_args:
                print(f"  [{i:02d}/{len(spec.steps):02d}] fastboot {' '.join(fb_args)}")
        return 0, None

    tools = DeviceTools(Path(args.tools_dir) if args.tools_dir else None)
    serial = tools.require_single_fastboot_serial()

    product = tools.fastboot_getvar("product")
    securestate = tools.fastboot_getvar("securestate")
    current_slot = tools.fastboot_getvar("current-slot")
    voltage_str = tools.fastboot_getvar("battery-voltage")
    current_fp = tools.fastboot_get_multiline_var("ro.build.fingerprint")

    arb = assess_anti_rollback(current_fp, spec.software_version)

    print("\n=== PRE-FLASH DEVICE SAFETY CHECK ===")
    print(f"  device serial   : {serial}")
    print(f"  device product  : {product}")
    print(f"  firmware model  : {spec.phone_model}")
    print(f"  current build   : {current_fp or '(unavailable in fastboot)'}")
    print(f"  target build    : {spec.software_version}")
    print(f"  anti-rollback   : [{arb.status.upper()}] {arb.reason}")
    print(f"  current slot    : {current_slot}")
    print(f"  securestate     : {securestate}")
    print(f"  battery-voltage : {voltage_str} mV")

    if "locked" in securestate.lower() and "unlocked" not in securestate.lower():
        print("[ERROR] Bootloader is LOCKED. Unlock the bootloader first!")
        return 1, None

    # Low battery guard (< 3800 mV is risky for a multi-minute 12GB flash)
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

    if not check_device_compatibility(product, spec.phone_model):
        print(
            f"[ERROR] Device codename ({product!r}) does not match firmware model "
            f"({spec.phone_model!r})! Refusing to flash."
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
                print("Aborted safely before flashing.")
                return 1, None
            print("[WARN] Downgrade confirmed by user. Relocking will be STRICTLY DISABLED.")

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
                print(
                    f"\n[ERROR] Step [{i:02d}/{total:02d}] FAILED (exit {code})!\n"
                    "        STOPPED IMMEDIATELY. DO NOT RELOCK THE BOOTLOADER!\n"
                    f"        Inspect full log: {log_path}"
                )
                return code, None

            flashed_bytes += step_bytes

    elapsed = time.time() - started_at
    receipt = {
        "version": __version__,
        "status": "success",
        "completed_at_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "serial": serial,
        "product": product,
        "current_slot": current_slot,
        "firmware_model": spec.phone_model,
        "software_version": spec.software_version,
        "verified_images": verified_count,
        "steps_executed": total,
        "fb_mode_clear_executed": spec.has_fb_mode_clear,
        "anti_rollback_status": arb.status,
        "downgrade": is_downgrade,
        "relock_allowed": not is_downgrade,
        "rebooted": False,
        "log_file": str(log_path),
    }
    receipt_path.write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")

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
            f'  python3 moto_flasher.py relock --carrier teleu --receipt "{receipt_path}"\n\n'
            "Option 2 — Try Global ROM unlocked first (safe preview):\n"
            "  fastboot oem config carrier teleu && fastboot reboot\n"
            "  (If you decide to relock later, re-run `flash` cleanly without rebooting first!)"
        )
    return 0, receipt_path


def cmd_flash(args: argparse.Namespace) -> int:
    rc, _ = run_flash(args)
    return rc


def cmd_relock(args: argparse.Namespace) -> int:
    tools = DeviceTools(Path(args.tools_dir) if args.tools_dir else None)
    serial = tools.require_single_fastboot_serial()

    if args.receipt:
        rp = Path(args.receipt).expanduser().resolve()
        if not rp.is_file():
            print(f"[ERROR] Flash receipt not found: {rp}")
            return 1
        data = json.loads(rp.read_text(encoding="utf-8"))
        if data.get("status") != "success" or data.get("rebooted") is not False:
            print(f"[ERROR] Flash receipt is NOT valid for safe relock: {data}")
            return 1
        if (
            data.get("downgrade") is True
            or data.get("relock_allowed") is False
            or data.get("anti_rollback_status") == "danger_downgrade"
        ):
            print(
                "[ERROR] RELOCK FORBIDDEN: The flash receipt records a DOWNGRADE from a newer "
                "firmware version!\n"
                "        Relocking the bootloader after a downgrade carries an extreme Anti-Rollback\n"
                "        hard-brick risk and is strictly blocked by moto-global-flasher.\n"
                "        Keep the bootloader unlocked or flash a firmware >= your previous version."
            )
            return 1
        if data.get("serial") and data["serial"] != serial:
            print(
                f"[ERROR] DEVICE SERIAL MISMATCH! Receipt belongs to {data['serial']!r}, "
                f"but currently connected Fastboot device is {serial!r}. Refusing to lock!"
            )
            return 1
        if data.get("fb_mode_clear_executed") is False:
            print("[WARN] Receipt indicates flashfile.xml did not execute fb_mode_clear.")
        # Also verify the flash log has zero FAILED/error lines if present
        log_file = Path(data.get("log_file", ""))
        if log_file.is_file():
            log_text = log_file.read_text(encoding="utf-8", errors="replace")
            if re.search(r"FAILED|fastboot:\s*error", log_text, re.IGNORECASE):
                print(
                    f"[ERROR] Detected error markers inside flash log ({log_file}). "
                    "Refusing to relock!"
                )
                return 1
        print(
            f"[OK] Verified clean flash receipt for device {serial}: "
            f"{data.get('software_version')} ({data.get('steps_executed')} steps, 0 errors)."
        )
    else:
        print(
            "[WARN] No --receipt provided. Make 100% sure ALL flashfile.xml steps succeeded\n"
            "       with zero errors and the phone has NOT booted into Android yet!"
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
            print("[OK] Rebooting into your new Global ROM! First boot takes 1-3 minutes.")
    else:
        print("[OK] Device is already rebooting into your new Global ROM!")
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
    print("Guided workflow:")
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

    if input("\nRun Step 2 (unlock bootloader)? [y/N]: ").strip().lower() in ("y", "yes"):
        code = input("Paste the unlock code from Motorola email: ").strip()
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
            "          DOWNGRADE firmware. Keep the bootloader unlocked to avoid a hard brick!"
        )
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
                reboot=False,
                no_reboot=False,
                yes=False,
            )
        )
    return 0
