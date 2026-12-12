import hashlib
import json
import os
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from moto_flasher import RECEIPT_FILENAME  # noqa: E402
from moto_flasher.cli import main  # noqa: E402
from moto_flasher.device import DeviceTools, parse_platform_tools_version  # noqa: E402
from moto_flasher.state import load_device_state  # noqa: E402
from moto_flasher.workflows import run_doctor_checks  # noqa: E402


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
    def setUp(self):
        self._state_tmp = tempfile.TemporaryDirectory()
        self._old_state_env = os.environ.get("MOTO_FLASHER_STATE_DIR")
        os.environ["MOTO_FLASHER_STATE_DIR"] = self._state_tmp.name

    def tearDown(self):
        if self._old_state_env is None:
            os.environ.pop("MOTO_FLASHER_STATE_DIR", None)
        else:
            os.environ["MOTO_FLASHER_STATE_DIR"] = self._old_state_env
        self._state_tmp.cleanup()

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
            # Pre-seed a stale 'success' receipt to verify re-flash failure invalidates it!
            receipt = rom_dir / RECEIPT_FILENAME
            receipt.write_text(
                json.dumps({"status": "success", "serial": "MOCKSERIAL01", "rebooted": False}),
                encoding="utf-8",
            )
            fake = FakeDeviceTools(fail_on_partition="boot")

            with mock.patch("moto_flasher.workflows.DeviceTools", return_value=fake):
                rc = main(["flash", "--firmware", str(rom_dir), "--yes"])
                self.assertNotEqual(rc, 0)
                data = json.loads(receipt.read_text(encoding="utf-8"))
                self.assertEqual(data["status"], "failed")
                self.assertFalse(data["relock_allowed"])

                # Relock MUST be blocked both with receipt and without receipt
                fake_lock = FakeDeviceTools()
                with mock.patch("moto_flasher.workflows.DeviceTools", return_value=fake_lock):
                    self.assertEqual(main(["relock", "--carrier", "teleu", "--yes"]), 1)
                    self.assertEqual(
                        main(["relock", "--carrier", "teleu", "--ignore-receipt", "--yes"]), 1
                    )
                    self.assertEqual(fake_lock.calls, [])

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
            rc = main(["relock", "--carrier", "teleu", "--ignore-receipt", "--no-reboot"])
            self.assertEqual(rc, 1)
            self.assertEqual(fake.calls, [])

    def test_relock_auto_loads_state_blocks_bypass_and_consumes_receipt(self):
        with tempfile.TemporaryDirectory() as tmp:
            rom_dir = Path(tmp)
            self._make_rom(rom_dir)
            fake = FakeDeviceTools()
            with mock.patch("moto_flasher.workflows.DeviceTools", return_value=fake):
                self.assertEqual(main(["flash", "--firmware", str(rom_dir), "--yes"]), 0)
                # Relock WITHOUT passing --receipt automatically uses saved serial state
                self.assertEqual(
                    main(["relock", "--carrier", "teleu", "--no-reboot", "--yes"]), 0
                )
                saved = load_device_state("MOCKSERIAL01")
                self.assertIsNotNone(saved)
                self.assertTrue(saved["relocked"])

                # Second relock attempt reusing the consumed receipt MUST be blocked!
                fake2 = FakeDeviceTools()
                with mock.patch("moto_flasher.workflows.DeviceTools", return_value=fake2):
                    rc_again = main(["relock", "--carrier", "teleu", "--no-reboot", "--yes"])
                    self.assertEqual(rc_again, 1)
                    self.assertEqual(fake2.calls, [])

    def test_downgrade_cannot_be_bypassed_without_receipt_or_ignore_receipt(self):
        with tempfile.TemporaryDirectory() as tmp:
            rom_dir = Path(tmp)
            self._make_rom(rom_dir, software_version="avr_g-user 16 W3WW36.65-25-3-4 old release-keys")
            fake = FakeDeviceTools()
            with mock.patch("moto_flasher.workflows.DeviceTools", return_value=fake):
                rc = main(["flash", "--firmware", str(rom_dir), "--allow-downgrade", "--yes"])
                self.assertEqual(rc, 0)

                fake_lock = FakeDeviceTools()
                with mock.patch("moto_flasher.workflows.DeviceTools", return_value=fake_lock):
                    # Even without --receipt AND with --ignore-receipt, downgrade relock stays blocked
                    self.assertEqual(main(["relock", "--carrier", "teleu", "--yes"]), 1)
                    self.assertEqual(
                        main(["relock", "--carrier", "teleu", "--ignore-receipt", "--yes"]), 1
                    )
                    self.assertEqual(fake_lock.calls, [])

    def test_flash_fail_fast_peeks_zip_before_extracting(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            zip_path = base / "rom.zip"
            boot = b"boot-data"
            with zipfile.ZipFile(zip_path, "w") as zf:
                zf.writestr("boot.img", boot)
                zf.writestr(
                    "flashfile.xml",
                    XML_TEMPLATE.format(
                        software_version="avr_g-user 16 W3WW36.65-25-3-4 old release-keys",
                        boot_md5=md5_hex(boot),
                    ),
                )
            fake = FakeDeviceTools()
            with mock.patch("moto_flasher.workflows.DeviceTools", return_value=fake), mock.patch(
                "moto_flasher.workflows.resolve_firmware_dir"
            ) as mock_extract:
                # Downgrade in --yes mode without --allow-downgrade must abort BEFORE extracting zip!
                rc = main(["flash", "--firmware", str(zip_path), "--yes"])
                self.assertEqual(rc, 1)
                mock_extract.assert_not_called()

    def test_doctor_version_parsing_and_missing_tools(self):
        self.assertEqual(
            parse_platform_tools_version("fastboot version 37.0.1-15733141\nInstalled as /usr/bin/fastboot"),
            (37, 0, 1),
        )
        self.assertEqual(
            parse_platform_tools_version("Android Debug Bridge version 1.0.41\nVersion 35.0.2-12147458"),
            (35, 0, 2),
        )
        self.assertEqual(
            parse_platform_tools_version("fastboot version 28.0.2-debian"),
            (28, 0, 2),
        )

        # Missing adb/fastboot inside empty tools_dir must report FAIL
        with tempfile.TemporaryDirectory() as empty_dir:
            items = run_doctor_checks(tools_dir=Path(empty_dir))
            statuses = {it.name: it.status for it in items}
            self.assertEqual(statuses["adb"], "FAIL")
            self.assertEqual(statuses["fastboot"], "FAIL")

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

    def test_relock_blocks_and_invalidates_receipt_if_device_booted_to_adb(self):
        with tempfile.TemporaryDirectory() as tmp:
            state_dir = Path(tmp) / "state"
            serial = "BOOTED123"
            from moto_flasher.state import load_device_state, save_device_state

            with mock.patch.dict(os.environ, {"MOTO_FLASHER_STATE_DIR": str(state_dir)}):
                save_device_state(
                    serial,
                    {
                        "serial": serial,
                        "status": "success",
                        "downgrade": False,
                        "relock_allowed": True,
                        "rebooted": False,
                        "relocked": False,
                        "steps_executed": 3,
                    },
                )
                fake_tools = mock.MagicMock()
                fake_tools.list_fastboot_devices.return_value = []
                fake_tools.list_adb_devices.return_value = [f"{serial} device"]

                with mock.patch("moto_flasher.workflows.DeviceTools", return_value=fake_tools):
                    rc = main(["relock", "--carrier", "teleu", "--yes"])
                    self.assertEqual(rc, 1)

                updated = load_device_state(serial)
                self.assertIsNotNone(updated)
                self.assertTrue(updated["rebooted"])
                self.assertFalse(updated["relock_allowed"])

                # Even if user manually reboots back into fastboot afterward, relock stays blocked
                fake_tools.list_fastboot_devices.return_value = [(serial, "fastboot")]
                fake_tools.require_single_fastboot_serial.return_value = serial
                with mock.patch("moto_flasher.workflows.DeviceTools", return_value=fake_tools):
                    rc2 = main(["relock", "--carrier", "teleu", "--yes"])
                    self.assertEqual(rc2, 1)

    def test_unlock_reads_env_and_hidden_prompt_without_cli_code(self):
        fake_tools = mock.MagicMock()
        fake_tools.fastboot = "fastboot"
        fake_tools.require_single_fastboot_serial.return_value = "UNLOCK01"
        fake_tools.fastboot_getvar.side_effect = [
            "flashing_locked:SDP",
            "flashing_unlocked:SDP",
            "flashing_locked:SDP",
            "flashing_unlocked:SDP",
        ]
        fake_tools.run.return_value = (0, "OKAY")
        fake_tools.list_fastboot_devices.return_value = [("UNLOCK01", "fastboot")]

        with mock.patch("moto_flasher.workflows.DeviceTools", return_value=fake_tools):
            with mock.patch.dict(os.environ, {"MOTO_UNLOCK_CODE": "ABCDE12345FGHIJ67890"}):
                rc_env = main(["unlock", "--yes"])
                self.assertEqual(rc_env, 0)

            with mock.patch.dict(os.environ, {"MOTO_UNLOCK_CODE": ""}), mock.patch(
                "moto_flasher.workflows.getpass.getpass", return_value="ZZZZZ99999YYYYY88888"
            ):
                rc_prompt = main(["unlock", "--yes"])
                self.assertEqual(rc_prompt, 0)

        sent_cmds = [call.args[0] for call in fake_tools.run.call_args_list]
        self.assertIn(["fastboot", "oem", "unlock", "ABCDE12345FGHIJ67890"], sent_cmds)
        self.assertIn(["fastboot", "oem", "unlock", "ZZZZZ99999YYYYY88888"], sent_cmds)


if __name__ == "__main__":
    unittest.main()
