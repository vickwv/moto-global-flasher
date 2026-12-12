"""Pure parsers for Motorola flashfile.xml, unlock data, UTAG output, and build versions."""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import List, Optional, Tuple

from .models import BuildVersionInfo, FirmwareSpec, FlashStep, RollbackAssessment


def parse_unlock_data(raw_output: str) -> str:
    """Extract and join Motorola `fastboot oem get_unlock_data` lines into one single-line string."""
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
      'avr_g-user 16 W3WW36.65-64-4 74ded8-48cd7 release-keys'
      'Lenovo/avr_cn/avr:16/W3WWL36.65-48-7/660f5-d1e8f0:user/release-keys'
      'XT2611-3_AVR_RETEU_17_A171WWH.15-43_...'
      '16'
    """
    if not version_text:
        return None
    s = version_text.strip()
    if s.isdigit():
        return int(s)
    m = re.search(r"-user(?:debug)?\s+(\d{1,2})\b", s)
    if m:
        return int(m.group(1))
    m = re.search(r":(\d{1,2})/", s)
    if m:
        return int(m.group(1))
    m = re.search(r"_(?:RETEU|TELEU|RETAIL|RETIN|RETCN)_(\d{1,2})_", s, re.IGNORECASE)
    if m:
        return int(m.group(1))
    return None


def extract_moto_build_id(version_text: str) -> str:
    """
    Extract Motorola build identifier from fingerprint / software_version / display_id.
    Examples:
      'Lenovo/avr_cn/avr:16/W3WWL36.65-48-7/660f5:user/release-keys' -> 'W3WWL36.65-48-7'
      'avr_g-user 16 W3WW36.65-64-4 74ded8-48cd7 release-keys'       -> 'W3WW36.65-64-4'
      'avr_g-user 17 A171WWH.15-43 ...'                              -> 'A171WWH.15-43'
    """
    if not version_text:
        return ""
    s = version_text.strip()
    m = re.search(r":\d{1,2}/([A-Za-z0-9._-]+)/", s)
    if m:
        return m.group(1)
    m = re.search(r"-user(?:debug)?\s+\d{1,2}\s+([A-Za-z0-9._-]+)", s)
    if m:
        return m.group(1)
    m = re.search(r"\b([A-Z][A-Z0-9]{2,}\d*\.\d+(?:-\d+)*)\b", s)
    if m:
        return m.group(1)
    return s


def parse_build_numeric_tuple(build_id: str) -> Optional[Tuple[int, ...]]:
    """
    Extract comparable numeric version tuple from Motorola build IDs:
      'W3WWL36.65-48-7'  -> (36, 65, 48, 7)
      'W3WW36.65-64-4'   -> (36, 65, 64, 4)
      'W3WW36.65-25-3-4' -> (36, 65, 25, 3, 4)
      'A171WWH.15-43'    -> (15, 43)
    """
    if not build_id:
        return None
    # Match optional digits right before dot + dot + hyphen-separated numeric segments
    m = re.search(r"(\d*)\.(\d+(?:-\d+)*)", build_id)
    if not m:
        return None
    nums: List[int] = []
    if m.group(1):
        nums.append(int(m.group(1)))
    for part in m.group(2).split("-"):
        if part.isdigit():
            nums.append(int(part))
    return tuple(nums) if nums else None


def parse_build_version(version_text: str) -> BuildVersionInfo:
    major = extract_android_major(version_text)
    build_id = extract_moto_build_id(version_text)
    num_tuple = parse_build_numeric_tuple(build_id)
    return BuildVersionInfo(
        raw=version_text,
        android_major=major,
        build_id=build_id,
        numeric_tuple=num_tuple,
    )


def _has_pre_dot_digits(build_id: str) -> Optional[bool]:
    m = re.search(r"(\d*)\.(\d+(?:-\d+)*)", build_id or "")
    if not m:
        return None
    return bool(m.group(1))


def assess_anti_rollback(current_text: str, target_text: str) -> RollbackAssessment:
    """
    Compare current device firmware version against target flashfile.xml software_version
    to detect both major Android downgrades AND same-major build-number downgrades
    (e.g. W3WWL36.65-48-7 -> W3WW36.65-25-3-4).
    """
    cur = parse_build_version(current_text)
    tgt = parse_build_version(target_text)

    if cur.android_major is None or tgt.android_major is None:
        return RollbackAssessment(
            status="unknown",
            reason="Could not determine both Android major versions; verify manually.",
            current=cur,
            target=tgt,
        )

    if tgt.android_major < cur.android_major:
        return RollbackAssessment(
            status="danger_downgrade",
            reason=(
                f"Target Android {tgt.android_major} is OLDER than current "
                f"Android {cur.android_major}. Flashing may trigger Anti-Rollback HARD BRICK!"
            ),
            current=cur,
            target=tgt,
        )

    if tgt.android_major > cur.android_major:
        return RollbackAssessment(
            status="safe_upgrade",
            reason=(
                f"Major upgrade from Android {cur.android_major} to Android {tgt.android_major}."
            ),
            current=cur,
            target=tgt,
        )

    # Same Android major version: compare build numeric tuples only when structure matches
    cur_pre = _has_pre_dot_digits(cur.build_id)
    tgt_pre = _has_pre_dot_digits(tgt.build_id)
    comparable = (
        cur.numeric_tuple is not None
        and tgt.numeric_tuple is not None
        and cur_pre == tgt_pre
        and (not cur_pre or cur.numeric_tuple[0] == tgt.numeric_tuple[0])
    )
    if comparable:
        assert cur.numeric_tuple is not None and tgt.numeric_tuple is not None
        if tgt.numeric_tuple < cur.numeric_tuple:
            return RollbackAssessment(
                status="danger_downgrade",
                reason=(
                    f"Same Android {cur.android_major}, but target build {tgt.build_id} "
                    f"{tgt.numeric_tuple} is OLDER than current build {cur.build_id} "
                    f"{cur.numeric_tuple}. High Anti-Rollback brick risk!"
                ),
                current=cur,
                target=tgt,
            )
        if tgt.numeric_tuple == cur.numeric_tuple:
            return RollbackAssessment(
                status="same",
                reason=f"Same Android {cur.android_major} and build number {tgt.numeric_tuple}.",
                current=cur,
                target=tgt,
            )
        return RollbackAssessment(
            status="safe_upgrade",
            reason=(
                f"Same Android {cur.android_major}, target build {tgt.build_id} "
                f"{tgt.numeric_tuple} is NEWER than current {cur.build_id} {cur.numeric_tuple}."
            ),
            current=cur,
            target=tgt,
        )

    return RollbackAssessment(
        status="unknown",
        reason=(
            f"Both are Android {cur.android_major}, but build numbers "
            f"({cur.build_id!r} vs {tgt.build_id!r}) could not be compared numerically. "
            "Verify security patch / build dates manually."
        ),
        current=cur,
        target=tgt,
    )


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


def parse_flashfile_bytes(xml_bytes: bytes, xml_path: Path, rom_dir: Path) -> FirmwareSpec:
    """Parse Motorola flashfile.xml content from raw bytes (works inside zip without extracting)."""
    root = ET.fromstring(xml_bytes)
    return _build_firmware_spec(root, xml_path=xml_path, rom_dir=rom_dir)


def parse_flashfile(xml_path: Path) -> FirmwareSpec:
    """Parse Motorola flashfile.xml into a structured FirmwareSpec."""
    xml_path = xml_path.resolve()
    if not xml_path.is_file():
        raise FileNotFoundError(f"flashfile.xml not found: {xml_path}")
    tree = ET.parse(xml_path)
    return _build_firmware_spec(tree.getroot(), xml_path=xml_path, rom_dir=xml_path.parent)


def _build_firmware_spec(root: ET.Element, xml_path: Path, rom_dir: Path) -> FirmwareSpec:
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
        if step.operation in (
            "reboot",
            "reboot-bootloader",
            "reboot-fastboot",
            "reboot-recovery",
            "continue",
        ):
            skipped_reboots.append(step)
        elif step.operation in ("getvar", "oem", "flash", "erase"):
            steps.append(step)
        else:
            unsupported_steps.append(step)

    return FirmwareSpec(
        xml_path=xml_path,
        rom_dir=rom_dir,
        phone_model=phone_model,
        software_version=software_version,
        cid_value=cid_value,
        max_sparse_size=max_sparse_size,
        steps=tuple(steps),
        skipped_reboots=tuple(skipped_reboots),
        unsupported_steps=tuple(unsupported_steps),
    )
