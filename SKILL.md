---
name: moto-global-flasher
description: >-
  Cross-platform (Windows / macOS / Linux) Moto Flash Pro alternative and AI agent skill
  for flashing official Motorola and Lenovo stock fastboot firmware (flashfile.xml),
  converting China ROM to Global / EU ROM (tested on Lenovo Legion Y70 2026 XT2611-1 to
  Motorola Edge 70 Max XT2611-3, codename avr), verifying ZIP CRC32 and MD5 hashes,
  enforcing Anti-Rollback downgrade protection, configuring OTA software channels
  (teleu / retcn), safely relocking the bootloader without hard-bricking, and running
  post-flash verification. Use when the user asks to flash Motorola/Lenovo Global ROM,
  unlock or relock a Motorola bootloader, fix no OTA on reteu by switching to teleu,
  flash on macOS/Linux without Moto Flash Pro, or verify a flashed device.
  支持拯救者 Y70 2026 / 摩托罗拉国行刷国际版、欧版固件校验、解锁与安全回锁 Bootloader、改 teleu 渠道收 OTA。
---

# Moto Global Flasher Skill

Run the bundled zero-dependency Python 3 CLI (`moto_flasher.py`, located in the same
directory as this `SKILL.md`) to guide the user through official stock fastboot flashing
and safe bootloader relocking.

Use `<skill_dir>` below to denote the directory containing this `SKILL.md`.

## Non-Negotiable Safety Rules (Hard-Brick Prevention)

1. **Never execute destructive or state-changing steps without explicit user confirmation.**
   Read-only commands (`doctor`, `check`, `catalog`, `verify`, `export-script`, `post-check`)
   are safe to run immediately. Always confirm with the user before running `unlock`, `flash`,
   or `relock`.
2. **Never boot into Android between `flash` and `relock`.**
   If the user wants a relocked bootloader, the phone MUST stay in Fastboot mode from the end
   of `flash` straight through `relock`. `moto_flasher.py flash` strips all `reboot` commands
   and preserves `fb_mode_clear`. If the device accidentally booted into Android, DO NOT
   relock directly — re-run a clean zero-reboot `flash` first.
3. **Never relock after a firmware downgrade (Anti-Rollback).**
   Always compare current build vs target build before downloading or flashing. If a downgrade
   is detected (major Android or same-major build number), warn the user explicitly and require
   confirmation (`DOWNGRADE` / `--allow-downgrade`); `moto_flasher.py` records
   `relock_allowed: false` per device serial and blocks `relock`. Never bypass that block.
4. **Never relock if any flash step failed or had errors.**
   Stop immediately on the first non-zero exit code and inspect the saved `.log` file.
5. **Coordinate on-screen confirmations in real time.**
   Modern Motorola bootloaders display an on-screen prompt for ~45 seconds during
   `fastboot oem unlock` and `fastboot oem lock`. Tell the user to watch the phone screen
   before sending the command, then instruct them to select Confirm with **Volume** keys and
   press **Power**.
6. **Protect user privacy.**
   Never commit or write a user's device serial number, `get_unlock_data` string, or Motorola
   unlock code into any repository or shared file.

## Recommended Agent Workflow

Follow these stages strictly in order:

### Stage 0 — Check Prerequisites (Read-Only)

```bash
python3 "<skill_dir>/moto_flasher.py" doctor
```

- Verifies Python 3.8+, `adb` & `fastboot` availability and versions (`>= 33.0` recommended),
  OS USB setup (macOS `ADB_LIBUSB=1` fallback, Linux `udev` rules for `22b8`/`17ef`, Windows
  Motorola USB drivers), and `>= 30 GiB` free disk space.
- On Windows without `adb`/`fastboot` in `PATH`, pass `--tools-dir C:\platform-tools`.

### Stage 1 — Read-Only Device Inspection & Unlock Data

Ask the user to enable **Developer Options** (tap Build Number 8 times), turn on **OEM
Unlocking** and **USB Debugging**, connect with a data USB cable, and accept the RSA prompt.
Remind users on brand-new phones **not** to install pending CN OTA updates first.

```bash
python3 "<skill_dir>/moto_flasher.py" check --reboot-bootloader --get-unlock-data
```

- Record the current device codename (e.g. `avr`), Android version, build ID (e.g.
  `W3WWL36.65-48-7`), and battery level/voltage.
- Give the user the joined single-line unlock string and Motorola's official portal:
  `https://en-us.support.motorola.com/app/standalone/bootloader/unlock-your-device-b`
- Wait for the user to confirm they received the 20-character unlock code by email before
  wiping or downloading.

### Stage 2 — Select & Download Firmware (No Downgrade)

List available official packages (defaulting to lolinet `avr`, or pass `--url` for other
devices/mirrors):

```bash
python3 "<skill_dir>/moto_flasher.py" catalog --channel TELEU
```

Help the user pick a version **equal to or newer than** the current build, then download with
HTTP Range resume:

```bash
python3 "<skill_dir>/moto_flasher.py" download --url "<FIRMWARE_ZIP_URL>" --output-dir "<OUT_DIR>"
```

*(Optionally run offline integrity verification first with `verify --firmware "<ZIP>"` or
export auditable standalone scripts with `export-script --firmware "<ZIP>"`.)*

### Stage 3 — Unlock Bootloader (Wipes All User Data)

Confirm the user has backed up data and is watching the phone screen, then run:

```bash
python3 "<skill_dir>/moto_flasher.py" unlock --code "<UNLOCK_CODE>" --yes
```

- Prompt the user immediately to press **Volume + Power** on the phone screen to confirm.
- Once unlocked (`flashing_unlocked`), keep the phone in Fastboot mode — there is no need to
  boot back into Android before flashing.

### Stage 4 — Verify & Flash Without Rebooting

```bash
python3 "<skill_dir>/moto_flasher.py" flash --firmware "<ZIP_OR_DIR>" --yes
```

- Fail-fast checks run before 12+ GB extraction: Fastboot connection, unlock state, battery
  voltage (`>= 3800 mV`), codename compatibility, and Anti-Rollback (peeking `flashfile.xml`
  directly inside `.zip`).
- Runs full `.zip` CRC32 + Zip Slip check + per-image MD5/SHA verification.
- Streams live progress (`[17/60 | 24.3% | ETA 4m12s]`) and writes per-serial state under
  `~/.moto-global-flasher/state_<serial>.json` plus `.moto_flash_receipt.json`.
- Leaves the phone in Fastboot mode (**no reboot**).

### Stage 5 — Set Carrier Channel & Relock Bootloader

Only proceed if Stage 4 completed with **zero errors**, was **not a downgrade**, and the phone
**never booted into Android**.

- For EU Global ROM OTA on `avr` (Legion Y70 2026 / Edge 70 Max), use **`teleu`** (not
  `reteu`, which frequently fails to receive OTAs on converted CN hardware).
- When returning to China ROM, use **`retcn`**.

Confirm the user is watching the phone screen, then run:

```bash
python3 "<skill_dir>/moto_flasher.py" relock --carrier teleu --reboot --yes
```

- Automatically loads and verifies the connected device's saved state (serial match, zero
  errors, not downgraded, not already consumed), writes and reads back the UTAG carrier,
  wipes `userdata`/`metadata`/`cache`, runs `fastboot oem lock`, verifies `flashing_locked`,
  and reboots into the new OS.

### Stage 6 — Post-Flash Verification (Read-Only)

After initial Android setup (with USB Debugging re-enabled), verify everything is green:

```bash
python3 "<skill_dir>/moto_flasher.py" post-check --expected-carrier teleu
```

Expected `[PASS]` checks: `release-keys` fingerprint, `ro.carrier=teleu`,
`ro.boot.verifiedbootstate=green`, `flash.locked=1`, `vbmeta.device_state=locked`, and active
baseband.

Remind the user that `OEM Unlocking` being greyed out after relocking is normal (it re-enables
after 7–10 days online), and offer to clean up the ~28 GB temporary firmware archive/extracted
files once they confirm the new OS works properly.

## References (Read Only When Needed)

- Detailed brick-prevention rules, Anti-Rollback examples, OS USB fixes (`e00002c7`, Linux
  `udev`, Windows drivers), and returning to CN ROM:
  - English: [docs/SAFETY_AND_TROUBLESHOOTING.md](./docs/SAFETY_AND_TROUBLESHOOTING.md)
  - Chinese: [docs/SAFETY_AND_TROUBLESHOOTING_ZH.md](./docs/SAFETY_AND_TROUBLESHOOTING_ZH.md)
- Full CLI reference and tested device notes:
  - English: [README.md](./README.md)
  - Chinese: [README_ZH.md](./README_ZH.md)
