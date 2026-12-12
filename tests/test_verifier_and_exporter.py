import hashlib
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from moto_flasher.exporter import export_posix_script, export_windows_bat  # noqa: E402
from moto_flasher.parser import parse_flashfile  # noqa: E402
from moto_flasher.verifier import (  # noqa: E402
    extract_zip_firmware,
    verify_firmware_hashes,
    verify_zip_integrity,
)
from moto_flasher.workflows import evaluate_post_check  # noqa: E402


XML_TEMPLATE = """<?xml version="1.0" ?>
<flashing>
  <header>
    <phone_model model="avr_g"/>
    <software_version version="avr_g-user 16 W3WW36.65-64-4 74ded8 release-keys"/>
    <cid_value value="0x0032"/>
  </header>
  <steps interface="AP">
    <step operation="getvar" var="max-sparse-size"/>
    <step operation="oem" var="fb_mode_set"/>
    <step MD5="{boot_md5}" filename="boot.img" operation="flash" partition="boot"/>
    <step MD5="{super_md5}" filename="super.img_sparsechunk.0" operation="flash" partition="super"/>
    <step operation="erase" partition="userdata"/>
    <step operation="oem" var="fb_mode_clear"/>
    <step operation="reboot"/>
  </steps>
</flashing>
"""


def md5_hex(data: bytes) -> str:
    return hashlib.md5(data).hexdigest()


class TestVerifierExporterAndPostCheck(unittest.TestCase):
    def test_zip_crc_and_md5_verification(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            zip_path = base / "rom.zip"
            boot = b"boot-payload-123"
            sup = b"super-payload-456"
            xml = XML_TEMPLATE.format(boot_md5=md5_hex(boot), super_md5=md5_hex(sup))
            with zipfile.ZipFile(zip_path, "w") as zf:
                zf.writestr("boot.img", boot)
                zf.writestr("super.img_sparsechunk.0", sup)
                zf.writestr("flashfile.xml", xml)

            count, uncompressed = verify_zip_integrity(zip_path)
            self.assertEqual(count, 3)
            self.assertGreater(uncompressed, 0)

            rom_dir = extract_zip_firmware(zip_path, base / "out")
            spec = parse_flashfile(rom_dir / "flashfile.xml")
            verified, total_bytes = verify_firmware_hashes(spec, verbose=False)
            self.assertEqual(verified, 2)
            self.assertEqual(total_bytes, len(boot) + len(sup))

            # Tamper 1 byte -> must fail
            (rom_dir / "boot.img").write_bytes(boot + b"!")
            with self.assertRaises(RuntimeError) as ctx:
                verify_firmware_hashes(spec, verbose=False)
            self.assertIn("CHECKSUM MISMATCH", str(ctx.exception))

    def test_export_posix_and_windows_scripts_strip_reboot(self):
        with tempfile.TemporaryDirectory() as tmp:
            rom_dir = Path(tmp)
            boot = b"boot"
            sup = b"super"
            (rom_dir / "boot.img").write_bytes(boot)
            (rom_dir / "super.img_sparsechunk.0").write_bytes(sup)
            (rom_dir / "flashfile.xml").write_text(
                XML_TEMPLATE.format(boot_md5=md5_hex(boot), super_md5=md5_hex(sup)),
                encoding="utf-8",
            )
            spec = parse_flashfile(rom_dir / "flashfile.xml")

            sh_file = export_posix_script(spec, rom_dir / "flash_no_reboot.sh")
            sh_text = sh_file.read_text(encoding="utf-8")
            self.assertIn("set -euo pipefail", sh_text)
            self.assertIn("fastboot oem fb_mode_clear", sh_text)
            self.assertNotIn("\nfastboot reboot\n", sh_text)

            bat_file = export_windows_bat(spec, rom_dir / "flash_no_reboot.bat")
            bat_text = bat_file.read_text(encoding="utf-8")
            self.assertIn("if errorlevel 1 goto :fail", bat_text)
            self.assertIn("fastboot oem fb_mode_clear", bat_text)
            self.assertNotIn("enabledelayedexpansion", bat_text.lower())
            self.assertNotIn("\nfastboot reboot\n", bat_text.replace("\r\n", "\n"))

    def test_exporter_sanitizes_newlines_and_shell_metacharacters(self):
        from moto_flasher.models import FirmwareSpec, FlashStep

        with tempfile.TemporaryDirectory() as tmp:
            rom_dir = Path(tmp)
            spec = FirmwareSpec(
                xml_path=rom_dir / "flashfile.xml",
                rom_dir=rom_dir,
                phone_model="avr_g\nrm -rf /",
                software_version="16\r\ncalc.exe",
                cid_value="0x0032",
                max_sparse_size=None,
                steps=(
                    FlashStep(index=1, operation="oem", var="$(whoami)"),
                    FlashStep(index=2, operation="flash", partition="boot", filename="a&b%TEMP%.img"),
                ),
                skipped_reboots=(),
                unsupported_steps=(),
            )
            sh_text = export_posix_script(spec, rom_dir / "safe.sh").read_text(encoding="utf-8")
            # Newline in phone_model must not become a separate executable line
            self.assertNotIn("\nrm -rf /\n", sh_text)
            self.assertIn("# Firmware model:   avr_g rm -rf /", sh_text)
            # Display lines must use single-quoted printf, never double-quoted echo
            self.assertNotIn('echo "', sh_text)
            self.assertIn("printf '%s\\n'", sh_text)

            bat_text = export_windows_bat(spec, rom_dir / "safe.bat").read_text(encoding="utf-8")
            self.assertNotIn("\ncalc.exe\n", bat_text.replace("\r\n", "\n"))
            self.assertIn("REM Software version: 16 calc.exe", bat_text)
            self.assertIn('"a&b%%TEMP%%.img"', bat_text)

            # Newlines inside fastboot arguments must be rejected outright
            evil_spec = FirmwareSpec(
                xml_path=rom_dir / "flashfile.xml",
                rom_dir=rom_dir,
                phone_model="avr_g",
                software_version="16",
                cid_value="0x0032",
                max_sparse_size=None,
                steps=(FlashStep(index=1, operation="oem", var="fb_mode_set\nwhoami"),),
                skipped_reboots=(),
                unsupported_steps=(),
            )
            with self.assertRaises(ValueError):
                export_posix_script(evil_spec, rom_dir / "evil.sh")
            with self.assertRaises(ValueError):
                export_windows_bat(evil_spec, rom_dir / "evil.bat")

    def test_zip_slip_path_traversal_is_blocked(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            evil_zip = base / "evil.zip"
            with zipfile.ZipFile(evil_zip, "w") as zf:
                zf.writestr("../../escaped.txt", "pwned")
            with self.assertRaises(RuntimeError) as ctx:
                extract_zip_firmware(evil_zip, base / "extract")
            self.assertIn("Zip Slip", str(ctx.exception))
            self.assertFalse((base.parent / "escaped.txt").exists())

    def test_evaluate_post_check_states(self):
        good_props = {
            "ro.product.model": "motorola edge 70 max",
            "ro.build.version.release": "16",
            "ro.build.version.security_patch": "2026-08-01",
            "ro.build.display.id": "W3WW36.65-64-4",
            "ro.build.fingerprint": "motorola/avr_g/avr:16/W3WW36.65-64-4/74ded8:user/release-keys",
            "ro.carrier": "teleu",
            "ro.boot.verifiedbootstate": "green",
            "ro.boot.flash.locked": "1",
            "ro.boot.vbmeta.device_state": "locked",
            "gsm.version.baseband": "M8845_DE90_31.179.01.104.17R",
        }
        items = evaluate_post_check(good_props, expected_carrier="teleu")
        self.assertTrue(all(it.status == "PASS" for it in items))

        # Wrong carrier & missing baseband -> FAIL
        bad_props = dict(good_props, **{"ro.carrier": "cmcc", "gsm.version.baseband": ""})
        bad_items = evaluate_post_check(bad_props, expected_carrier="teleu")
        statuses = {it.name: it.status for it in bad_items}
        self.assertEqual(statuses["Software Channel (ro.carrier)"], "FAIL")
        self.assertEqual(statuses["Baseband / Modem"], "FAIL")


if __name__ == "__main__":
    unittest.main()
