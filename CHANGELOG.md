# Changelog

## v2.2.0

- Added standards-compliant root `SKILL.md` so anyone can install and use this repo as an AI Agent Skill (`npx skills add vickwv/moto-global-flasher`) in Claude Code, Codex, Cursor, Antigravity, OpenCode, etc.
- Added `llms.txt`, bilingual structured FAQs, and expanded package metadata for GEO (Generative Engine Optimization) and AI discoverability.
- Added `tests/test_skill_metadata.py` to validate `SKILL.md` frontmatter, local doc references, and `llms.txt` in CI.

## v2.1.0

- Added `doctor` pre-flight environment checker (Python, `adb`/`fastboot` discovery & version check `>= 33.0`, installation consistency, OS USB/Linux udev check, `>= 30 GiB` disk check, optional live USB probe) and integrated it automatically at the start of `wizard`.
- Closed end-to-end flash/relock state machine gaps via per-serial state store (`moto_flasher/state.py`):
  - Marks state `in_progress` BEFORE flashing begins (invalidating any stale `success` receipt) and `failed` immediately on error.
  - Auto-loads the connected device's latest state in `relock` so users cannot bypass downgrade or failure bans by omitting `--receipt` (or passing `--ignore-receipt`).
  - Marks receipts/states as consumed (`relocked: true`) once locked and warns when receipts are older than 2 hours.
- Fail-fast `flash` ordering: checks Fastboot connection, unlock status, battery voltage, device codename, and Anti-Rollback (peeking `flashfile.xml` directly inside `.zip` without extracting) BEFORE spending minutes extracting and hashing 12+ GB archives.
- Improved `wizard` flow: automatically skips Step 2 when already unlocked, pauses cleanly for Motorola unlock email, and offers to set carrier + reboot unlocked when Step 4 relock is blocked after a downgrade.

## v2.0.1

- Interactive downgrade confirmation & hard relock ban:
  - When `flash` detects a downgrade (major Android or same-major build number), it now explicitly warns and asks the user to type `DOWNGRADE` (or pass `--allow-downgrade` with `--yes`).
  - Records `downgrade: true` and `relock_allowed: false` in `.moto_flash_receipt.json`, skips Step 4 in `wizard`, and strictly blocks `relock` even when `--yes` is passed.
- Hardened code review fixes: Zip Slip protection during `.zip` extraction, `(bootloader)` prefix and multiline `[0..N]` `fastboot_getvar` support, pre-write `RELOCK` confirmation gate, no duplicate 12GB zip extraction in `wizard`, HTTP 416 recovery in `downloader`, custom mirror `urljoin` in `catalog`, Windows `.bat` escaping, and stricter Linux `no permissions` / multi-ADB-device checks.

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
