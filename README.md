# moto-global-flasher

[中文说明 (README_ZH.md)](README_ZH.md)

A **zero-dependency, cross-platform (Windows / macOS / Linux)** Python 3 CLI tool to safely flash official Motorola / Lenovo stock fastboot firmware (`flashfile.xml`), configure the software carrier channel (e.g. `teleu`), and relock the bootloader without bricking.

> **Real-device tested:** Lenovo Legion Y70 2026 (`avr` / `XT2611-1`, CN ROM) → Motorola Edge 70 Max Global ROM (`XT2611-3` / `TELEU` / `RETEU`) on macOS, with bootloader relocked (`flashing_locked`) and official OTA support.

---

## ⚠️ Read Before Flashing (Hard-Brick Rules)

1. **NEVER boot into Android between flashing and relocking.**
   - If you plan to relock the bootloader, the phone **must stay in Fastboot mode** right after flashing finishes.
   - This tool **intentionally strips all `reboot` commands** during `flash` while keeping `fb_mode_clear`.
   - If your device ever boots into Android before relocking, **do not relock directly** — re-flash cleanly without rebooting first.
2. **NEVER downgrade firmware (Anti-Rollback protection).**
   - Always choose a target firmware version **equal to or newer than** your phone's current Android version & build number.
3. **NEVER relock if any flash step failed.**
   - `moto_flasher.py` stops immediately on any error and writes a `.moto_flash_receipt.json` only when 100% of steps succeed with zero errors.
4. **Data wipe & disclaimer.**
   - Both unlocking and relocking wipe all user data. Back up everything first. You are responsible for any actions performed on your device.

---

## Features

- **Cross-platform, zero pip dependencies**: Works on Windows, macOS, and Linux with Python 3.8+ and official Android Platform Tools (`adb` + `fastboot`).
- **macOS USB fix built in**: Automatically retries with `ADB_LIBUSB=1` if macOS's default IOKit ADB backend fails to detect your device (`e00002c7`).
- **One-line unlock data extractor**: Automatically strips `(bootloader)` prefixes and newlines from `fastboot oem get_unlock_data`.
- **Double integrity verification**: Runs full `.zip` CRC32 testing plus per-image MD5/SHA verification against `flashfile.xml` before touching a single partition.
- **Anti-mistake safety gates**: Checks device codename compatibility, warns on Android major-version downgrades, persists & reads back the UTAG carrier channel (`teleu` / `retcn` / etc.), and verifies a clean flash receipt before `fastboot oem lock`.

---

## Prerequisites

1. **Python 3.8+**
2. **Android Platform Tools (`adb` & `fastboot`)**:
   - **macOS**: `brew install android-platform-tools`
   - **Linux (Debian/Ubuntu)**: `sudo apt install adb fastboot` (or download latest from Google)
   - **Windows**: Download [Android SDK Platform Tools](https://developer.android.com/tools/releases/platform-tools), extract to e.g. `C:\platform-tools`, and install Motorola USB drivers. Pass `--tools-dir C:\platform-tools` if not in `PATH`.
3. **On your phone**:
   - Settings → About Phone → tap **Build Number** 8 times to enable Developer Options.
   - Developer Options → enable **OEM Unlocking** and **USB Debugging**.
   - *(Note: On a brand-new phone or right after relocking, OEM Unlocking may be greyed out until the phone stays online for 7–10 days.)*
4. **Official stock fastboot firmware (`.zip`)** matching your device codename (e.g. `avr` → `TELEU` / `RETEU` from lolinet mirrors).

---

## Quick Start

### Option A: Interactive Wizard (Recommended for first-time users)

```bash
python3 moto_flasher.py wizard
```

### Option B: Step-by-Step Commands

#### 1. Read-only device inspection & get unlock data

```bash
python3 moto_flasher.py check --reboot-bootloader --get-unlock-data
```

Copy the printed single-line string into the [Motorola Official Bootloader Unlock Portal](https://en-us.support.motorola.com/app/standalone/bootloader/unlock-your-device-b) to receive your unlock code by email.

#### 2. Unlock the bootloader (wipes all data)

```bash
python3 moto_flasher.py unlock --code YOUR_UNLOCK_CODE
```

Watch the phone screen and confirm with **Volume + Power** keys when prompted. Keep the phone in Fastboot mode afterward.

#### 3. Verify firmware integrity only (optional, offline)

```bash
python3 moto_flasher.py verify --firmware /path/to/firmware.zip
```

#### 4. Flash firmware WITHOUT rebooting

```bash
python3 moto_flasher.py flash --firmware /path/to/firmware.zip
```

- Verifies zip CRC32 + every image's MD5 against `flashfile.xml`.
- Checks device codename and Android version before flashing.
- Streams live step-by-step progress (`[17/60] ...`) and writes a full log + `.moto_flash_receipt.json`.
- Leaves the device in Fastboot mode (no reboot).

#### 5. Set carrier channel & relock bootloader

```bash
python3 moto_flasher.py relock --carrier teleu --receipt /path/to/extracted/.moto_flash_receipt.json
```

- Persists `teleu` (or `retcn` when returning to CN ROM) and reads back the UTAG to confirm.
- Wipes `userdata`, `metadata`, and `cache`.
- Runs `fastboot oem lock` (confirm on the phone screen with **Volume + Power** keys), verifies `flashing_locked`, and offers to reboot into the new OS.

---

## Windows Usage Note

If `adb` / `fastboot` are not in your `PATH`, pass `--tools-dir`:

```powershell
python moto_flasher.py --tools-dir C:\platform-tools flash --firmware C:\Downloads\firmware.zip --extract-dir C:\moto_rom
```

Keep the extracted folder on a short, ASCII-only path (e.g. `C:\moto_rom`).

---

## Running Unit Tests

```bash
python3 -m unittest discover -s tests -v
```

---

## License

[MIT](LICENSE)
