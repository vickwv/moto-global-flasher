import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from moto_flasher import RECEIPT_FILENAME  # noqa: E402
from moto_flasher.cli import main  # noqa: E402
from moto_flasher.device import DeviceTools  # noqa: E402


XML_TEMPLATE = """<?xml version="1.0" ?>
<flashing>
  <header>
    <phone_model model="avr_g"/>
    <software_version version="{software_version}"/>
    <cid_value value="0x0032"/>
  </header>
  <steps interface="AP">
    <step operation="getvar" var="max-sparse-size"/>
    <step operation="oem" var="fb_mode_set"/>
    <step MD5="{boot_md5}" filename="boot.img" operation="flash" partition="boot"/>
    <step operation="erase" partition="userdata"/>
    <step operation="oem" var="fb_mode_clear"/>
    <step operation="reboot"/>
  </steps>
</flashing>
"""


def md5_hex(data: bytes) -> str:
    return hashlib.md5(data).hexdigest()


class FakeDeviceTools:
    """Cross-platform in-memory mock of DeviceTools (runs identically on Win/macOS/Linux)."""

    def __init__(
        self,
        serial="MOCKSERIAL01",
        product="avr",
        securestate="flashing_unlocked:SDP",
        voltage="4300",
        fp0="Lenovo/avr_cn/avr:16/W3WWL36.65-48",
        fp1="-7/abc:user/release-keys",
        fail_on_partition=None,
        carrier="teleu",
    ):
        self.adb = "adb"
        self.fastboot = "fastboot"
        self.serial = serial
        self.product = product
        self.securestate = securestate
        self.voltage = voltage
        self.fp0 = fp0
        self.fp1 = fp1
        self.fail_on_partition = fail_on_partition
        self.carrier = carrier
        self.calls = []
        self.adb_props = {
            "ro.product.device": "avr",
            "ro.product.model": "motorola edge 70 max",
            "ro.build.version.release": "16",
            "ro.build.version.security_patch": "2026-08-01",
            "ro.build.display.id": "W3WW36.65-64-4",
            "ro.build.fingerprint": "motorola/avr_g/avr:16/W3WW36.65-64-4/74ded8:user/release-keys",
            "ro.carrier": "teleu",
            "ro.boot.verifiedbootstate": "green",
            "ro.boot.flash.locked": "1",
            "ro.boot.vbmeta.device_state": "locked",
            "gsm.version.baseband": "M8845_DE90_17R",
        }

    def list_adb_devices(self):
        return [f"{self.serial} device product:avr_g"]

    def require_single_adb_device(self):
        return f"{self.serial} device product:avr_g"

    def list_fastboot_devices(self):
        return [(self.serial, "fastboot")]

    def require_single_fastboot_serial(self):
        return self.serial

    def fastboot_get_multiline_var(self, base_var):
        if base_var == "ro.build.fingerprint":
            return self.fp0 + self.fp1
        return self.fastboot_getvar(base_var)

    def fastboot_getvar(self, var):
        mapping = {
            "product": self.product,
            "securestate": self.securestate,
            "current-slot": "a",
            "battery-voltage": self.voltage,
            "max-sparse-size": "268435456",
            "ro.build.fingerprint[0]": self.fp0,
            "ro.build.fingerprint[1]": self.fp1,
        }
        return mapping.get(var, "")

    def adb_getprop(self, prop):
        return self.adb_props.get(prop, "")

    def run(self, cmd, cwd=None, env_extra=None, stream=False, check=True):
        args = list(cmd)[1:]
        self.calls.append(args)
        if args[:1] == ["flash"] and self.fail_on_partition and args[1] == self.fail_on_partition:
            out = f"FAILED (remote: 'write error on {args[1]}')\n"
            if check:
                raise RuntimeError(out)
            return 1, out
        if args[:3] == ["oem", "config", "carrier"]:
            if len(args) == 4:
                self.carrier = args[3]
            out = (
                '(bootloader) <UTAG name="carrier" type="str" protected="FALSE">\n'
                f"(bootloader)   <value>\n(bootloader)     {self.carrier}\n(bootloader)   </value>\n"
                "(bootloader) </UTAG>\nOKAY [ 0.001s]\n"
            )
            return 0, out
        if args[:2] == ["oem", "lock"]:
            self.securestate = "flashing_locked:SDP"
            return 0, "(bootloader) Bootloader is now locked\nOKAY [ 1.000s]\n"
        return 0, "OKAY [ 0.001s]\n"

    @staticmethod
    def print_os_connection_help(mode="adb"):
        pass


class TestWorkflowsE2E(unittest.TestCase):
    def _make_rom(self, rom_dir: Path, software_version="avr_g-user 16 W3WW36.65-64-4 74ded8 release-keys"):
        boot = b"fake-boot-image"
        (rom_dir / "boot.img").write_bytes(boot)
        (rom_dir / "flashfile.xml").write_text(
            XML_TEMPLATE.format(software_version=software_version, boot_md5=md5_hex(boot)),
            encoding="utf-8",
        )

    def test_full_flash_then_relock_and_post_check(self):
        with tempfile.TemporaryDirectory() as tmp:
            rom_dir = Path(tmp)
            self._make_rom(rom_dir)
            fake = FakeDeviceTools()

            with mock.patch("moto_flasher.workflows.DeviceTools", return_value=fake):
                rc_flash = main(["flash", "--firmware", str(rom_dir), "--yes"])
                self.assertEqual(rc_flash, 0)

                # Must NOT have issued reboot during flash
                self.assertFalse(any(c == ["reboot"] for c in fake.calls))
                receipt = rom_dir / RECEIPT_FILENAME
                self.assertTrue(receipt.is_file())
                data = json.loads(receipt.read_text(encoding="utf-8"))
                self.assertEqual(data["serial"], "MOCKSERIAL01")
                self.assertFalse(data["rebooted"])

                rc_relock = main(
                    [
                        "relock",
                        "--carrier",
                        "teleu",
                        "--receipt",
                        str(receipt),
                        "--no-reboot",
                        "--yes",
                    ]
                )
                self.assertEqual(rc_relock, 0)
                self.assertIn(["oem", "config", "carrier", "teleu"], fake.calls)
                self.assertIn(["oem", "lock"], fake.calls)
                self.assertEqual(fake.securestate, "flashing_locked:SDP")

                rc_post = main(["post-check", "--expected-carrier", "teleu"])
                self.assertEqual(rc_post, 0)

    def test_flash_stops_on_error_and_writes_no_receipt(self):
        with tempfile.TemporaryDirectory() as tmp:
            rom_dir = Path(tmp)
            self._make_rom(rom_dir)
            fake = FakeDeviceTools(fail_on_partition="boot")

            with mock.patch("moto_flasher.workflows.DeviceTools", return_value=fake):
                rc = main(["flash", "--firmware", str(rom_dir), "--yes"])
                self.assertNotEqual(rc, 0)
                self.assertFalse((rom_dir / RECEIPT_FILENAME).exists())

    def test_anti_rollback_blocks_same_major_downgrade(self):
        with tempfile.TemporaryDirectory() as tmp:
            rom_dir = Path(tmp)
            # Current is -48-7, target is older -25-3-4
            self._make_rom(rom_dir, software_version="avr_g-user 16 W3WW36.65-25-3-4 old release-keys")
            fake = FakeDeviceTools()

            with mock.patch("moto_flasher.workflows.DeviceTools", return_value=fake):
                # Non-interactive --yes without --allow-downgrade must block
                rc = main(["flash", "--firmware", str(rom_dir), "--yes"])
                self.assertEqual(rc, 1)
                self.assertEqual(fake.calls, [])

    def test_downgrade_interactive_decline_and_confirm_then_forbid_relock(self):
        with tempfile.TemporaryDirectory() as tmp:
            rom_dir = Path(tmp)
            self._make_rom(rom_dir, software_version="avr_g-user 16 W3WW36.65-25-3-4 old release-keys")

            # 1) User declines downgrade prompt -> zero fastboot calls
            fake_decline = FakeDeviceTools()
            with mock.patch("moto_flasher.workflows.DeviceTools", return_value=fake_decline), mock.patch(
                "builtins.input", side_effect=["no"]
            ):
                rc_abort = main(["flash", "--firmware", str(rom_dir)])
                self.assertEqual(rc_abort, 1)
                self.assertEqual(fake_decline.calls, [])

            # 2) User explicitly confirms DOWNGRADE + FLASH -> succeeds, marks relock_allowed=False
            fake_ok = FakeDeviceTools()
            with mock.patch("moto_flasher.workflows.DeviceTools", return_value=fake_ok), mock.patch(
                "builtins.input", side_effect=["DOWNGRADE", "FLASH"]
            ):
                rc_flash = main(["flash", "--firmware", str(rom_dir)])
                self.assertEqual(rc_flash, 0)

            receipt = rom_dir / RECEIPT_FILENAME
            self.assertTrue(receipt.is_file())
            data = json.loads(receipt.read_text(encoding="utf-8"))
            self.assertTrue(data["downgrade"])
            self.assertFalse(data["relock_allowed"])
            self.assertEqual(data["anti_rollback_status"], "danger_downgrade")

            # 3) Attempting relock with downgrade receipt MUST be blocked even with --yes!
            fake_relock = FakeDeviceTools()
            with mock.patch("moto_flasher.workflows.DeviceTools", return_value=fake_relock):
                rc_relock = main(
                    [
                        "relock",
                        "--carrier",
                        "teleu",
                        "--receipt",
                        str(receipt),
                        "--no-reboot",
                        "--yes",
                    ]
                )
                self.assertEqual(rc_relock, 1)
                self.assertEqual(fake_relock.calls, [])

    def test_low_battery_voltage_blocks_flash(self):
        with tempfile.TemporaryDirectory() as tmp:
            rom_dir = Path(tmp)
            self._make_rom(rom_dir)
            fake = FakeDeviceTools(voltage="3500")

            with mock.patch("moto_flasher.workflows.DeviceTools", return_value=fake):
                rc = main(["flash", "--firmware", str(rom_dir), "--yes"])
                self.assertEqual(rc, 1)
                self.assertEqual(fake.calls, [])

    def test_relock_blocks_on_device_serial_mismatch(self):
        with tempfile.TemporaryDirectory() as tmp:
            rom_dir = Path(tmp)
            receipt = rom_dir / RECEIPT_FILENAME
            receipt.write_text(
                json.dumps(
                    {
                        "status": "success",
                        "serial": "PHONE_A",
                        "rebooted": False,
                        "steps_executed": 5,
                    }
                ),
                encoding="utf-8",
            )
            fake = FakeDeviceTools(serial="PHONE_B")

            with mock.patch("moto_flasher.workflows.DeviceTools", return_value=fake):
                rc = main(
                    [
                        "relock",
                        "--carrier",
                        "teleu",
                        "--receipt",
                        str(receipt),
                        "--no-reboot",
                        "--yes",
                    ]
                )
                self.assertEqual(rc, 1)
                self.assertNotIn(["oem", "lock"], fake.calls)

    def test_relock_abort_performs_zero_device_writes(self):
        fake = FakeDeviceTools()
        with mock.patch("moto_flasher.workflows.DeviceTools", return_value=fake), mock.patch(
            "builtins.input", return_value="no"
        ):
            rc = main(["relock", "--carrier", "teleu", "--no-reboot"])
            self.assertEqual(rc, 1)
            self.assertEqual(fake.calls, [])

    def test_device_tools_bootloader_prefix_multiline_and_permissions(self):
        dt = object.__new__(DeviceTools)
        dt.adb = "adb"
        dt.fastboot = "fastboot"
        dt.env = {}

        # (bootloader) prefix in fastboot_getvar
        dt.run = lambda cmd, **kw: (0, "(bootloader) product: avr\nFinished. Total time: 0.001s\n")
        self.assertEqual(dt.fastboot_getvar("product"), "avr")

        # 3-segment multiline fingerprint via getvar all
        dt.run = lambda cmd, **kw: (
            0,
            "(bootloader) ro.build.fingerprint[0]: Lenovo/avr_cn/\n"
            "(bootloader) ro.build.fingerprint[1]: avr:16/W3WWL36.65-48-7/\n"
            "(bootloader) ro.build.fingerprint[2]: 660f5:user/release-keys\n",
        )
        self.assertEqual(
            dt.fastboot_get_multiline_var("ro.build.fingerprint"),
            "Lenovo/avr_cn/avr:16/W3WWL36.65-48-7/660f5:user/release-keys",
        )

        # Linux missing udev permissions must be rejected
        dt.list_fastboot_devices = lambda: [("????????????", "no permissions")]
        with self.assertRaises(RuntimeError):
            dt.require_single_fastboot_serial()

        # Multiple ADB devices or unauthorized must be rejected
        dt.list_adb_devices = lambda: ["SER1 device", "SER2 device"]
        with self.assertRaises(RuntimeError):
            dt.require_single_adb_device()

        dt.list_adb_devices = lambda: ["SER1 unauthorized"]
        with self.assertRaises(RuntimeError):
            dt.require_single_adb_device()

    def test_catalog_uses_custom_mirror_origin(self):
        with mock.patch(
            "moto_flasher.workflows.list_mirror_directory",
            return_value=["/roms/file.zip", "sub.zip"],
        ), mock.patch("builtins.print") as mock_print:
            rc = main(["catalog", "--url", "https://custom.mirror.example/dir/"])
            self.assertEqual(rc, 0)
            printed = "\n".join(" ".join(str(a) for a in c.args) for c in mock_print.call_args_list)
            self.assertIn("https://custom.mirror.example/roms/file.zip", printed)
            self.assertIn("https://custom.mirror.example/dir/sub.zip", printed)
            self.assertNotIn("lolinet.com", printed)


if __name__ == "__main__":
    unittest.main()
