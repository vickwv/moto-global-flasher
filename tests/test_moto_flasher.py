import hashlib
import json
import os
import stat
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import moto_flasher as mf  # noqa: E402


SAMPLE_FLASHFILE_XML = """<?xml version="1.0" ?>
<flashing>
  <header>
    <phone_model model="avr_g"/>
    <software_version version="avr_g-user 16 W3WW36.65-64-4 74ded8-48cd7 release-keys"/>
    <cid_value value="0x0032"/>
    <sparsing enabled="true" max-sparse-size="536870912"/>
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


def md5_bytes(data: bytes) -> str:
    return hashlib.md5(data).hexdigest()


class TestMotoFlasherCore(unittest.TestCase):
    def test_parse_unlock_data_joins_cleanly(self):
        raw = """
(bootloader) Unlock data:
(bootloader) 1111222233334444#AAAA
(bootloader) BBBBCCCC#DDDDEEEEFFFF
(bootloader) 00001111#9999888877776666
OKAY [ 0.010s]
Finished. Total time: 0.010s
"""
        joined = mf.parse_unlock_data(raw)
        self.assertEqual(
            joined,
            "1111222233334444#AAAABBBBCCCC#DDDDEEEEFFFF00001111#9999888877776666",
        )

    def test_parse_unlock_data_rejects_malformed(self):
        with self.assertRaises(ValueError):
            mf.parse_unlock_data("(bootloader) only_one_segment")

    def test_parse_utag_value(self):
        raw = """
(bootloader) <UTAG name="carrier" type="str" protected="FALSE">
(bootloader)   <value>
(bootloader)     teleu
(bootloader)   </value>
(bootloader) </UTAG>
OKAY [ 0.001s]
"""
        self.assertEqual(mf.parse_utag_value(raw, "carrier"), "teleu")
        self.assertIsNone(mf.parse_utag_value(raw, "other"))

    def test_extract_android_major(self):
        self.assertEqual(
            mf.extract_android_major("avr_g-user 16 W3WW36.65-64-4 74ded8 release-keys"), 16
        )
        self.assertEqual(
            mf.extract_android_major("Lenovo/avr_cn/avr:17/A171WWH.15-43/abc:user/release-keys"),
            17,
        )
        self.assertEqual(mf.extract_android_major("16"), 16)
        self.assertIsNone(mf.extract_android_major("unknown"))

    def test_check_device_compatibility(self):
        self.assertTrue(mf.check_device_compatibility("avr", "avr_g"))
        self.assertTrue(mf.check_device_compatibility("avr", "avr_cn"))
        self.assertTrue(mf.check_device_compatibility("avr_cn", "avr_g"))
        self.assertFalse(mf.check_device_compatibility("avr", "rtwo_g"))
        self.assertFalse(mf.check_device_compatibility("", "avr_g"))

    def test_parse_and_verify_firmware_hashes_and_reboot_filter(self):
        with tempfile.TemporaryDirectory() as tmp:
            rom_dir = Path(tmp)
            boot_data = b"fake-boot-image-content"
            super_data = b"fake-super-sparse-chunk"
            (rom_dir / "boot.img").write_bytes(boot_data)
            (rom_dir / "super.img_sparsechunk.0").write_bytes(super_data)
            xml_content = SAMPLE_FLASHFILE_XML.format(
                boot_md5=md5_bytes(boot_data),
                super_md5=md5_bytes(super_data),
            )
            xml_path = rom_dir / "flashfile.xml"
            xml_path.write_text(xml_content, encoding="utf-8")

            spec = mf.parse_flashfile(xml_path)
            self.assertEqual(spec.phone_model, "avr_g")
            self.assertEqual(len(spec.steps), 6)
            self.assertEqual(len(spec.skipped_reboots), 1)
            self.assertTrue(spec.has_fb_mode_set)
            self.assertTrue(spec.has_fb_mode_clear)

            count = mf.verify_firmware_hashes(spec, verbose=False)
            self.assertEqual(count, 2)

            # Corrupt 1 byte and verify hash check blocks flashing
            (rom_dir / "boot.img").write_bytes(boot_data + b"X")
            with self.assertRaises(RuntimeError) as ctx:
                mf.verify_firmware_hashes(spec, verbose=False)
            self.assertIn("CHECKSUM MISMATCH", str(ctx.exception))

    def test_zip_extract_and_dry_run_cli(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            zip_path = base / "fake_rom.zip"
            boot_data = b"boot-ok"
            super_data = b"super-ok"
            xml_content = SAMPLE_FLASHFILE_XML.format(
                boot_md5=md5_bytes(boot_data),
                super_md5=md5_bytes(super_data),
            )
            with zipfile.ZipFile(zip_path, "w") as zf:
                zf.writestr("boot.img", boot_data)
                zf.writestr("super.img_sparsechunk.0", super_data)
                zf.writestr("flashfile.xml", xml_content)

            rc = mf.main(["verify", "--firmware", str(zip_path)])
            self.assertEqual(rc, 0)

            rc_dry = mf.main(["flash", "--firmware", str(zip_path), "--dry-run"])
            self.assertEqual(rc_dry, 0)

    def test_mock_fastboot_flash_and_relock_flow(self):
        if os.name == "nt":
            self.skipTest("POSIX mock script test")
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            tools_dir = base / "tools"
            rom_dir = base / "rom"
            tools_dir.mkdir()
            rom_dir.mkdir()

            boot_data = b"boot-image"
            super_data = b"super-image"
            (rom_dir / "boot.img").write_bytes(boot_data)
            (rom_dir / "super.img_sparsechunk.0").write_bytes(super_data)
            (rom_dir / "flashfile.xml").write_text(
                SAMPLE_FLASHFILE_XML.format(
                    boot_md5=md5_bytes(boot_data),
                    super_md5=md5_bytes(super_data),
                ),
                encoding="utf-8",
            )

            log_file = base / "mock_calls.txt"
            adb_stub = tools_dir / "adb"
            adb_stub.write_text("#!/bin/sh\necho 'List of devices attached'\n", encoding="utf-8")
            adb_stub.chmod(adb_stub.stat().st_mode | stat.S_IEXEC)

            fb_stub = tools_dir / "fastboot"
            fb_stub.write_text(
                f"""#!/bin/sh
echo "$*" >> "{log_file}"
case "$1" in
  devices)
    echo "MOCKSERIAL\tfastboot"
    ;;
  getvar)
    case "$2" in
      product) echo "product: avr" ;;
      securestate) echo "securestate: flashing_unlocked:SDP" ;;
      current-slot) echo "current-slot: a" ;;
      battery-voltage) echo "battery-voltage: 4300" ;;
      max-sparse-size) echo "max-sparse-size: 268435456" ;;
      ro.build.fingerprint\\[0\\]) echo "ro.build.fingerprint[0]: Lenovo/avr_cn/avr:16/W3WWL36.65-48" ;;
      ro.build.fingerprint\\[1\\]) echo "ro.build.fingerprint[1]: -7/abc:user/release-keys" ;;
      *) echo "$2: " ;;
    esac
    ;;
  oem)
    if [ "$2" = "config" ] && [ "$3" = "carrier" ]; then
      echo '(bootloader) <UTAG name="carrier" type="str" protected="FALSE">'
      echo '(bootloader)   <value>'
      echo '(bootloader)     teleu'
      echo '(bootloader)   </value>'
      echo '(bootloader) </UTAG>'
      echo "OKAY [ 0.001s]"
    elif [ "$2" = "lock" ]; then
      echo "(bootloader) Bootloader is now locked"
      echo "OKAY [ 1.000s]"
    else
      echo "OKAY [ 0.001s]"
    fi
    ;;
  *)
    echo "OKAY [ 0.001s]"
    ;;
esac
""",
                encoding="utf-8",
            )
            fb_stub.chmod(fb_stub.stat().st_mode | stat.S_IEXEC)

            rc_flash = mf.main(
                ["--tools-dir", str(tools_dir), "flash", "--firmware", str(rom_dir), "--yes"]
            )
            self.assertEqual(rc_flash, 0)

            receipt_file = rom_dir / mf.RECEIPT_FILENAME
            self.assertTrue(receipt_file.is_file())
            receipt = json.loads(receipt_file.read_text(encoding="utf-8"))
            self.assertEqual(receipt["status"], "success")
            self.assertFalse(receipt["rebooted"])

            # Ensure NO reboot was issued during flash
            calls = log_file.read_text(encoding="utf-8").splitlines()
            self.assertFalse(any(c.strip().startswith("reboot") for c in calls))

            rc_relock = mf.main(
                [
                    "--tools-dir",
                    str(tools_dir),
                    "relock",
                    "--carrier",
                    "teleu",
                    "--receipt",
                    str(receipt_file),
                    "--no-reboot",
                    "--yes",
                ]
            )
            self.assertEqual(rc_relock, 0)

            calls_after = log_file.read_text(encoding="utf-8").splitlines()
            self.assertIn("oem config carrier teleu", calls_after)
            self.assertIn("oem lock", calls_after)


if __name__ == "__main__":
    unittest.main()
