# Changelog

## v2.0.0

- Refactored into a clean zero-dependency Python package (`moto_flasher/`) while keeping direct root-script execution (`python3 moto_flasher.py`) and adding `pyproject.toml` (`moto-flasher` console script).
- Added **smart Anti-Rollback comparison** (`assess_anti_rollback`) detecting both major Android version downgrades and same-major Motorola build number downgrades (e.g. `W3WWL36.65-48-7` -> `W3WW36.65-25-3-4`).
- Added `catalog` (mirror directory browser) and resumable `download` (HTTP Range resume + live speed/ETA + disk space verification).
- Added `export-script` to generate standalone auditable zero-reboot `.sh` (macOS/Linux) and `.bat` (Windows) scripts.
- Added `post-check` to audit a booted phone (`ro.carrier`, `verifiedbootstate=green`, `flash.locked=1`, `vbmeta.device_state=locked`, active baseband).
- Strengthened `flash` & `relock` safety gates:
  - Disk space pre-check before extracting huge 12+ GB ROM archives
  - Battery voltage guard (`< 3800 mV` blocked by default)
  - Byte-accurate live progress percentage and ETA during flashing
  - Single-device Fastboot guard + serial-bound `.moto_flash_receipt.json` + log error audit before relocking
  - OS-specific USB diagnostics (macOS `ADB_LIBUSB=1`, Linux `udev` rules, Windows driver & path guidance)
- Added cross-platform GitHub Actions CI (Ubuntu, macOS, Windows) and 15 cross-platform unit tests.
- Added comprehensive bilingual documentation (`README.md`, `README_ZH.md`) and dedicated troubleshooting guides (`docs/SAFETY_AND_TROUBLESHOOTING*.md`).

## v1.0.0

- Initial single-file cross-platform Motorola stock flasher and bootloader relock CLI.
