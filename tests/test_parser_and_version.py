import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from moto_flasher.parser import (  # noqa: E402
    assess_anti_rollback,
    check_device_compatibility,
    extract_android_major,
    extract_moto_build_id,
    parse_build_numeric_tuple,
    parse_flashfile,
    parse_unlock_data,
    parse_utag_value,
)


class TestParserAndAntiRollback(unittest.TestCase):
    def test_parse_unlock_data_joins_cleanly(self):
        raw = """
(bootloader) Unlock data:
(bootloader) 1111222233334444#AAAA
(bootloader) BBBBCCCC#DDDDEEEEFFFF
(bootloader) 00001111#9999888877776666
OKAY [ 0.010s]
Finished. Total time: 0.010s
"""
        self.assertEqual(
            parse_unlock_data(raw),
            "1111222233334444#AAAABBBBCCCC#DDDDEEEEFFFF00001111#9999888877776666",
        )

    def test_parse_unlock_data_rejects_malformed_or_non_hex(self):
        with self.assertRaises(ValueError):
            parse_unlock_data("(bootloader) only_one_segment")
        with self.assertRaises(ValueError):
            parse_unlock_data("(bootloader) 1111#2222#ZZZZ#4444")

    def test_parse_utag_value(self):
        raw = """
(bootloader) <UTAG name="carrier" type="str" protected="FALSE">
(bootloader)   <value>
(bootloader)     teleu
(bootloader)   </value>
(bootloader) </UTAG>
OKAY [ 0.001s]
"""
        self.assertEqual(parse_utag_value(raw, "carrier"), "teleu")
        self.assertIsNone(parse_utag_value(raw, "other"))

    def test_extract_versions_and_numeric_tuples(self):
        self.assertEqual(
            extract_android_major("avr_g-user 16 W3WW36.65-64-4 74ded8-48cd7 release-keys"), 16
        )
        self.assertEqual(
            extract_android_major("Lenovo/avr_cn/avr:17/A171WWH.15-43/abc:user/release-keys"), 17
        )
        self.assertEqual(
            extract_moto_build_id("Lenovo/avr_cn/avr:16/W3WWL36.65-48-7/660f5:user/release-keys"),
            "W3WWL36.65-48-7",
        )
        self.assertEqual(parse_build_numeric_tuple("W3WWL36.65-48-7"), (36, 65, 48, 7))
        self.assertEqual(parse_build_numeric_tuple("W3WW36.65-64-4"), (36, 65, 64, 4))
        self.assertEqual(parse_build_numeric_tuple("W3WW36.65-25-3-4"), (36, 65, 25, 3, 4))

    def test_anti_rollback_assessment(self):
        cur_cn_a16 = "Lenovo/avr_cn/avr:16/W3WWL36.65-48-7/660f5-d1e8f0:user/release-keys"
        tgt_eu_a16_newer = "avr_g-user 16 W3WW36.65-64-4 74ded8-48cd7 release-keys"
        tgt_eu_a16_older = "avr_g-user 16 W3WW36.65-25-3-4 abcdef release-keys"
        tgt_eu_a17 = "avr_g-user 17 A171WWH.15-43 123456 release-keys"

        # Same Android 16, newer build -> safe
        res1 = assess_anti_rollback(cur_cn_a16, tgt_eu_a16_newer)
        self.assertEqual(res1.status, "safe_upgrade")

        # Same Android 16, older build -> DANGER downgrade!
        res2 = assess_anti_rollback(cur_cn_a16, tgt_eu_a16_older)
        self.assertEqual(res2.status, "danger_downgrade")

        # Android 16 -> Android 17 -> safe upgrade
        res3 = assess_anti_rollback(cur_cn_a16, tgt_eu_a17)
        self.assertEqual(res3.status, "safe_upgrade")

        # Android 17 -> Android 16 -> DANGER downgrade!
        res4 = assess_anti_rollback(tgt_eu_a17, tgt_eu_a16_newer)
        self.assertEqual(res4.status, "danger_downgrade")

        # Same Android 16, incompatible build prefix structure -> conservative unknown
        res5 = assess_anti_rollback(
            cur_cn_a16, "avr_g-user 16 A161WWH.15-43 abc release-keys"
        )
        self.assertEqual(res5.status, "unknown")

    def test_single_digit_android_version(self):
        self.assertEqual(extract_android_major("moto-user 9 PPW29.69-26 release-keys"), 9)
        self.assertEqual(
            extract_moto_build_id("motorola/lake/lake:9/PPW29.69-26/abc:user/release-keys"),
            "PPW29.69-26",
        )

    def test_device_compatibility(self):
        self.assertTrue(check_device_compatibility("avr", "avr_g"))
        self.assertTrue(check_device_compatibility("avr", "avr_cn"))
        self.assertTrue(check_device_compatibility("avr_cn", "avr_g"))
        self.assertFalse(check_device_compatibility("avr", "rtwo_g"))
        self.assertFalse(check_device_compatibility("", "avr_g"))

    def test_parse_flashfile_filters_reboots_and_flags_unsupported(self):
        xml = """<?xml version="1.0" ?>
<flashing>
  <header>
    <phone_model model="avr_g"/>
    <software_version version="avr_g-user 16 W3WW36.65-64-4 74ded8 release-keys"/>
    <cid_value value="0x0032"/>
    <sparsing enabled="true" max-sparse-size="536870912"/>
  </header>
  <steps interface="AP">
    <step operation="oem" var="fb_mode_set"/>
    <step operation="flash" partition="boot" filename="boot.img" MD5="abc"/>
    <step operation="oem" var="fb_mode_clear"/>
    <step operation="reboot"/>
    <step operation="reboot-bootloader"/>
    <step operation="reboot-fastboot"/>
    <step operation="reboot-recovery"/>
    <step operation="continue"/>
    <step operation="unknown_magic" var="foo"/>
  </steps>
</flashing>
"""
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "flashfile.xml"
            p.write_text(xml, encoding="utf-8")
            spec = parse_flashfile(p)
            self.assertEqual(spec.phone_model, "avr_g")
            self.assertEqual(spec.max_sparse_size, 536870912)
            self.assertEqual(len(spec.steps), 3)
            self.assertEqual(len(spec.skipped_reboots), 5)
            self.assertEqual(len(spec.unsupported_steps), 1)
            self.assertTrue(spec.has_fb_mode_set)
            self.assertTrue(spec.has_fb_mode_clear)


if __name__ == "__main__":
    unittest.main()
