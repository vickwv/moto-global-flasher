"""CLI argument parser and entry point for moto-global-flasher."""

from __future__ import annotations

import argparse
import sys
from typing import Optional, Sequence

from . import LOLINET_AVR_BASE_URL, __version__
from .workflows import (
    cmd_catalog,
    cmd_check,
    cmd_doctor,
    cmd_download,
    cmd_export_script,
    cmd_flash,
    cmd_post_check,
    cmd_relock,
    cmd_unlock,
    cmd_verify,
    cmd_wizard,
)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="moto-flasher",
        description=(
            "Cross-platform (Windows / macOS / Linux) Motorola & Lenovo stock firmware "
            "flasher, verifier, and safe bootloader relock assistant."
        ),
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    parser.add_argument(
        "--tools-dir",
        help="Optional directory containing adb and fastboot executables.",
    )

    sub = parser.add_subparsers(dest="command", required=True)

    p_doc = sub.add_parser(
        "doctor",
        help="Check Python, adb, fastboot versions, OS USB prerequisites, and free disk space.",
    )
    p_doc.add_argument(
        "--work-dir",
        help="Directory to check free disk space against (default: current directory).",
    )
    p_doc.add_argument(
        "--no-device-probe",
        action="store_true",
        help="Skip probing live ADB/Fastboot USB connections.",
    )
    p_doc.set_defaults(func=cmd_doctor)

    p_check = sub.add_parser(
        "check", help="Read-only device inspection and Motorola unlock data extraction."
    )
    p_check.add_argument(
        "--reboot-bootloader",
        action="store_true",
        help="Reboot device from ADB into Fastboot mode automatically.",
    )
    p_check.add_argument(
        "--get-unlock-data",
        action="store_true",
        help="Fetch and join `fastboot oem get_unlock_data` into one clean line.",
    )
    p_check.set_defaults(func=cmd_check)

    p_unlock = sub.add_parser(
        "unlock",
        help="Unlock bootloader using Motorola email unlock code (hidden prompt or MOTO_UNLOCK_CODE env var).",
    )
    p_unlock.add_argument(
        "--code",
        default=None,
        help="Optional unlock code (recommended: omit --code to enter via hidden prompt or set MOTO_UNLOCK_CODE).",
    )
    p_unlock.add_argument("-y", "--yes", action="store_true", help="Skip interactive confirmation.")
    p_unlock.set_defaults(func=cmd_unlock)

    p_cat = sub.add_parser(
        "catalog", help="List available firmware packages on an HTTP mirror (default: lolinet avr)."
    )
    p_cat.add_argument(
        "--url",
        default=LOLINET_AVR_BASE_URL,
        help=f"Base mirror index URL (default: {LOLINET_AVR_BASE_URL}).",
    )
    p_cat.add_argument(
        "--channel",
        help="Optional channel subdirectory to list (e.g. TELEU, RETEU, RETAIL, RETIN).",
    )
    p_cat.set_defaults(func=cmd_catalog)

    p_dl = sub.add_parser("download", help="Download firmware .zip with Range resume & disk check.")
    p_dl.add_argument("--url", required=True, help="Direct HTTP(S) URL to firmware .zip.")
    p_dl.add_argument("--output-dir", default=".", help="Directory to save downloaded firmware.")
    p_dl.add_argument("--filename", help="Optional custom output filename.")
    p_dl.add_argument(
        "--verify",
        action="store_true",
        help="Automatically extract and run CRC32 + MD5 verification after download.",
    )
    p_dl.add_argument("--extract-dir", help="Custom extraction directory when using --verify.")
    p_dl.set_defaults(func=cmd_download)

    p_verify = sub.add_parser(
        "verify", help="Verify .zip CRC32 and flashfile.xml MD5/SHA hashes offline."
    )
    p_verify.add_argument("--firmware", required=True, help="Path to firmware .zip or directory.")
    p_verify.add_argument("--extract-dir", help="Custom extraction directory for .zip input.")
    p_verify.set_defaults(func=cmd_verify)

    p_exp = sub.add_parser(
        "export-script",
        help="Export standalone zero-reboot .sh (macOS/Linux) and .bat (Windows) flash scripts.",
    )
    p_exp.add_argument("--firmware", required=True, help="Path to firmware .zip or directory.")
    p_exp.add_argument("--extract-dir", help="Custom extraction directory for .zip input.")
    p_exp.add_argument("--output-dir", help="Where to save exported scripts (default: firmware dir).")
    p_exp.add_argument(
        "--skip-hash",
        action="store_true",
        help="Skip MD5 hashing before exporting (faster when already verified).",
    )
    p_exp.set_defaults(func=cmd_export_script)

    p_flash = sub.add_parser(
        "flash", help="Verify firmware, check Anti-Rollback, and flash WITHOUT rebooting."
    )
    p_flash.add_argument("--firmware", required=True, help="Path to firmware .zip or directory.")
    p_flash.add_argument("--extract-dir", help="Custom extraction directory for .zip input.")
    p_flash.add_argument("--dry-run", action="store_true", help="Verify and print commands only.")
    p_flash.add_argument(
        "--allow-downgrade",
        action="store_true",
        help="Allow flashing an older firmware version in non-interactive mode (RELOCK WILL BE FORBIDDEN).",
    )
    p_flash.add_argument(
        "--force",
        action="store_true",
        help="Override device codename guard (DANGEROUS).",
    )
    p_flash.add_argument(
        "--allow-low-battery",
        action="store_true",
        help="Bypass the <3800 mV battery voltage safety guard.",
    )
    p_flash.add_argument("-y", "--yes", action="store_true", help="Skip interactive confirmation.")
    p_flash.set_defaults(func=cmd_flash)

    p_relock = sub.add_parser(
        "relock",
        help="Configure software carrier channel, wipe userdata, and safely relock bootloader.",
    )
    p_relock.add_argument(
        "--carrier",
        default="teleu",
        help="Software channel to persist via UTAG (default: teleu; use retcn for CN ROM).",
    )
    p_relock.add_argument(
        "--receipt",
        help=(
            "Optional path to .moto_flash_receipt.json. If omitted, automatically loads the "
            "latest state recorded for the connected device serial."
        ),
    )
    p_relock.add_argument(
        "--ignore-receipt",
        action="store_true",
        help=(
            "Allow relocking when no flash receipt exists for this device (DANGEROUS; "
            "still blocked if the device's last recorded flash was a downgrade or failed)."
        ),
    )
    p_relock.add_argument("--reboot", action="store_true", help="Reboot immediately after locking.")
    p_relock.add_argument("--no-reboot", action="store_true", help="Stay in Fastboot after locking.")
    p_relock.add_argument("-y", "--yes", action="store_true", help="Skip interactive confirmation.")
    p_relock.set_defaults(func=cmd_relock)

    p_post = sub.add_parser(
        "post-check",
        help="Inspect booted phone via ADB to confirm carrier, green verified boot, lock state, and modem.",
    )
    p_post.add_argument(
        "--expected-carrier",
        help="Fail if ro.carrier does not match this expected value (e.g. teleu).",
    )
    p_post.set_defaults(func=cmd_post_check)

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
