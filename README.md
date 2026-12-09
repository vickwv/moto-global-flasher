# moto-global-flasher

[![Cross-Platform Tests](https://github.com/vickwv/moto-global-flasher/actions/workflows/ci.yml/badge.svg)](https://github.com/vickwv/moto-global-flasher/actions/workflows/ci.yml)
![Platform](https://img.shields.io/badge/platform-Windows%20%7C%20macOS%20%7C%20Linux-blue)
![Python](https://img.shields.io/badge/python-3.8%2B%20(zero%20deps)-green)
![License](https://img.shields.io/badge/license-MIT-lightgrey)

[中文完整指南 (README_ZH.md)](README_ZH.md) · [Safety & Troubleshooting Guide](docs/SAFETY_AND_TROUBLESHOOTING.md) · [防变砖与排错手册 (中文)](docs/SAFETY_AND_TROUBLESHOOTING_ZH.md)

## What Can This Tool Do?

`moto-global-flasher` is an all-in-one, **zero-dependency (Windows / macOS / Linux)** command-line tool that helps you safely convert China-version Motorola / Lenovo phones into **official Global ROM with a locked bootloader and working OTA updates** — without needing Windows-only GUI tools like Moto Flash Pro.

### Specifically, you can use it to:

1. **Convert China ROM → Official Global ROM (with Relocked Bootloader & OTA)**
   - **Real-device verified:** Lenovo Legion Y70 2026 (`avr` / `XT2611-1`, CN `W3WWL36.65-48-7`) → Motorola Edge 70 Max Global ROM (`XT2611-3` / `W3WW36.65-64-4`), configured to `ro.carrier=teleu`, relocked (`verifiedbootstate=green`, `flash.locked=1`, `vbmeta=locked`), and **verified receiving official OTA updates** (`W3WWS36.65-64-4-1` security patch).
   - Gives you multi-language UI, native Google Play & Play Protect certification (banking apps / Google Pay work), fixed notification delays, Android Auto, and preserved bypass charging.
2. **Automate the Entire Flashing Workflow Across Windows, macOS, and Linux**
   - **Environment check (`doctor`)**: Verifies Python, `adb` / `fastboot` versions, OS USB drivers / Linux `udev` rules, and disk space before you start.
   - **Unlock helper (`check` & `unlock`)**: Reads device info non-destructively, auto-joins `get_unlock_data` into one clean line for Motorola's portal, and unlocks the bootloader.
   - **Firmware browser & downloader (`catalog` & `download`)**: Lists official firmware mirrors and downloads 12+ GB packages with HTTP Range resume.
   - **Integrity & safety flashing (`verify`, `export-script`, `flash`)**: Runs full `.zip` CRC32 + per-image MD5/SHA checks, exports auditable `.sh`/`.bat` scripts, and flashes every partition in `flashfile.xml` **without rebooting**.
   - **Channel setup, relock & post-flash audit (`relock` & `post-check`)**: Persists the target software channel (`teleu` for Global OTA, or `retcn` to return to CN ROM), wipes userdata, safely relocks the bootloader, and audits the booted OS afterward.
3. **Prevent the Most Common Hard-Brick Mistakes Automatically**
   - **Zero-reboot flashing**: Strips all `reboot` commands so you never accidentally boot into Android before relocking.
   - **Anti-Rollback downgrade protection**: Detects both major Android and same-major build downgrades, requires typing `DOWNGRADE` to proceed, and **strictly forbids relocking after a downgrade** (tracked per device serial).
   - **Fail-fast & state-locked safety**: Checks phone connection, unlock status, battery voltage, codename, and version **before** extracting 12+ GB zips; invalidates stale receipts if a flash fails; marks receipts as consumed after relocking.
4. **Also Works For**
   - Trying Global ROM **unlocked first**, then cleanly re-flashing & relocking later.
   - Safely **returning to official China ROM (`--carrier retcn`)** and relocking.
   - Any other Motorola / Lenovo phone that uses official `flashfile.xml` fastboot stock firmware.

### What This Tool Does NOT Do
- Does **not** bypass carrier-locked or permanently non-unlockable bootloaders (requires an official Motorola unlock code).
- Does **not** bypass Motorola's 7–10 day online waiting period when `OEM Unlocking` is greyed out.
- Does **not** flash custom ROMs, TWRP, or root patches — it is strictly for official stock signed firmware.

---

## ⚠️ The 4 Hard-Brick Red Lines (Read Before Touching Your Phone)

1. **NEVER boot into Android between flashing and relocking.**
   - If you intend to relock the bootloader, the phone **must stay in Fastboot mode** after flashing completes.
   - `moto-global-flasher` **intentionally strips all `reboot` commands** during `flash` while preserving `oem fb_mode_clear`.
   - If the phone ever boots into Android before relocking, **do NOT relock directly** — re-flash cleanly without rebooting first.
2. **NEVER relock after a firmware downgrade (Anti-Rollback protection).**
   - Both major Android downgrades (e.g. Android 17 → 16) **and** same-major build downgrades (e.g. `W3WWL36.65-48-7` → `W3WW36.65-25-3-4`) can trigger Anti-Rollback and hard-brick your phone.
   - If a downgrade is detected, `moto-global-flasher` prompts for explicit confirmation (`DOWNGRADE`) before flashing, marks `relock_allowed: false` in the flash receipt, and **strictly blocks `relock` and `wizard` Step 4** so you cannot brick by locking over an older version.
3. **NEVER relock if any flash step failed or had a silent path error.**
   - Flashing halts on the very first non-zero exit code. A `.moto_flash_receipt.json` (bound to your device serial + log audit) is written only when 100% of steps succeed with zero errors.
4. **Full data wipe & disclaimer.**
   - Unlocking and relocking both wipe all user data. Back up everything first. You assume full responsibility for modifications performed on your device.

---

## Key Features

| Capability | What it protects you from |
| --- | --- |
| **Zero third-party dependencies** | Runs on Windows / macOS / Linux with Python 3.8+ standard library only |
| **macOS `ADB_LIBUSB=1` auto-fallback** | Fixes `usb_osx.cpp e00002c7` on newer macOS where default `adb` sees no devices |
| **Linux `udev` & Windows driver diagnostics** | Prints exact copy-paste fixes when OS USB permissions/drivers block connection |
| **Single-line `get_unlock_data` extractor** | Eliminates manual copy-paste space/prefix mistakes on Motorola's unlock portal |
| **Resumable `download` + mirror `catalog`** | Lists firmware channels and downloads 12+ GB ROMs with HTTP Range resume & disk check |
| **Double integrity check (`CRC32` + `MD5/SHA`)** | Rejects corrupted downloads before flashing a single partition |
| **Smart Anti-Rollback + codename + voltage guards** | Blocks wrong device codename, major/minor build downgrades, and `< 3800 mV` low battery |
| **Byte-accurate progress + ETA + full logs** | Real-time `[17/60 \| 24.3% \| ETA 4m12s]` progress instead of opaque GUI bars |
| **Standalone script export (`export-script`)** | Generates auditable zero-reboot `.sh` (macOS/Linux) and `.bat` (Windows) scripts |
| **Serial-locked `relock` + UTAG readback** | Verifies receipt serial matches plugged phone, confirms `carrier` UTAG persisted, handles 1-step & 2-step `oem lock` |
| **Post-flash `post-check` audit** | Confirms model, `release-keys`, `ro.carrier`, `green` verified boot, `locked` BL, and active modem |

---

## Prerequisites

### 1. Python 3.8+ and Android Platform Tools (`adb` & `fastboot`)

- **macOS**:
  ```bash
  brew install android-platform-tools
  ```
- **Linux (Debian / Ubuntu)**:
  ```bash
  sudo apt install adb fastboot
  ```
  *(If `adb` / `fastboot` shows `no permissions`, see [Linux udev setup](docs/SAFETY_AND_TROUBLESHOOTING.md#linux-udev-rules).)*
- **Windows**:
  1. Download official [Android SDK Platform Tools](https://developer.android.com/tools/releases/platform-tools) and extract to a short path such as `C:\platform-tools`.
  2. Install official Motorola USB Drivers so Device Manager recognizes the phone in Fastboot mode.
  3. Pass `--tools-dir C:\platform-tools` if not added to `PATH`.

### 2. Install or Run Directly

- **Zero-install (recommended)**:
  ```bash
  git clone https://github.com/vickwv/moto-global-flasher.git
  cd moto-global-flasher
  python3 moto_flasher.py --help
  ```
- **Or install as a global CLI command**:
  ```bash
  pip install .
  moto-flasher --help
  ```

### 3. Prepare Your Phone

1. **Do NOT install pending CN OTA updates** on a brand-new phone before checking target Global firmware versions.
2. Charge the phone above **60%** (`>= 3800 mV`).
3. Settings → About Phone → tap **Build Number** 8 times to enable Developer Options.
4. Developer Options → turn on **OEM Unlocking** and **USB Debugging**.
   - *If OEM Unlocking is greyed out on a new or freshly relocked phone, stay connected to Wi-Fi/cellular for **7–10 days** until Motorola's server unlocks the toggle.*

---

## Command Reference

| Command | Purpose | Modifies phone? |
| --- | --- | --- |
| `doctor` | Pre-flight environment check (`Python`, `adb`, `fastboot` versions, OS USB setup, free disk space) | No |
| `check` | Read-only device inspection + extract single-line unlock data | No |
| `catalog` | List available firmware `.zip` files on mirror (default: lolinet `avr`) | No |
| `download` | Download firmware `.zip` with HTTP Range resume & disk check | No |
| `verify` | Offline `.zip` CRC32 + per-image MD5/SHA verification | No |
| `export-script` | Export standalone zero-reboot `.sh` & `.bat` scripts | No |
| `unlock` | Unlock bootloader with Motorola email code | **Yes (wipes data)** |
| `flash` | Verify + Anti-Rollback check + flash all partitions **without reboot** | **Yes** |
| `relock` | Set software channel (`teleu`), wipe userdata, relock bootloader | **Yes (wipes data)** |
| `post-check` | Audit booted OS (`ro.carrier`, `green`, `locked`, baseband) | No |
| `wizard` | Interactive step-by-step guided workflow | Guided |

---

## Complete Step-by-Step Workflow

### Step 0: Check Prerequisites (`doctor`)

```bash
python3 moto_flasher.py doctor
```

Verifies Python, `adb`, `fastboot` versions (`>= 33.0` recommended), consistent Platform Tools installation, OS USB setup (macOS `ADB_LIBUSB=1`, Linux `udev` rules, Windows drivers), and `>= 30 GiB` free disk space.

### Step 1: Read-Only Check & Get Motorola Unlock Data

```bash
python3 moto_flasher.py check --reboot-bootloader --get-unlock-data
```

1. Record your current **Android version** and **Build ID** (e.g. `16 / W3WWL36.65-48-7`).
2. Copy the printed single-line string into the [Motorola Bootloader Unlock Portal](https://en-us.support.motorola.com/app/standalone/bootloader/unlock-your-device-b).
3. Verify eligibility and wait for Motorola's email containing your **20-character unlock code**.

### Step 2: Pick & Download Matching Firmware (Never Downgrade!)

List official `avr` packages (example for Legion Y70 2026 / Edge 70 Max):

```bash
python3 moto_flasher.py catalog --channel TELEU
```

Download a package **equal to or newer than** your current build:

```bash
python3 moto_flasher.py download \
  --url "https://mirrors.lolinet.com/firmware/lenomola/2026/avr/official/TELEU/XT2611-3_AVR_RETEU_16_W3WW36.65-64-4_subsidy-DEFAULT_regulatory-DEFAULT_cid50_CFC.xml.zip" \
  --output-dir ./rom
```

### Step 3: Unlock Bootloader (Wipes All Data)

```bash
python3 moto_flasher.py unlock --code YOUR_20_CHAR_CODE
```

Watch the phone screen! Use **Volume keys** to select *Unlock the bootloader* and press **Power** within ~45 seconds. Keep the phone in Fastboot mode afterward — you do **not** need to boot back into Android before flashing.

### Step 4: Verify & Flash Global ROM (Zero Reboot)

```bash
python3 moto_flasher.py flash --firmware ./rom/XT2611-3_AVR_RETEU_16_W3WW36.65-64-4_subsidy-DEFAULT_regulatory-DEFAULT_cid50_CFC.xml.zip
```

*(Windows users: add `--tools-dir C:\platform-tools --extract-dir C:\moto_rom`.)*

Wait 3–6 minutes without touching the phone or cable. When all steps finish with `0 errors`, the device stays in Fastboot and a receipt `.moto_flash_receipt.json` is saved.

> **Two routes after Step 4:**
> - **Route A (Direct Relock):** Proceed directly to Step 5 without rebooting.
> - **Route B (Try Unlocked First — Safest Preview):** Run `fastboot oem config carrier teleu && fastboot reboot` to test 5G/signal/apps first. When ready to relock later, re-enter Fastboot, re-run **Step 4** cleanly without rebooting, then run **Step 5**.

### Step 5: Set Software Channel (`teleu`) & Relock Bootloader

```bash
python3 moto_flasher.py relock --carrier teleu
```

*(Per-serial flash state is saved automatically to `~/.moto-global-flasher/` and consumed once locked; you can still pass `--receipt <path>` explicitly if desired. Relocking is strictly blocked if the device's last flash failed or was a downgrade.)*

Confirm on your phone screen with **Volume + Power** keys when prompted, then reboot into your new Global ROM!

### Step 6: Post-Flash Verification

After initial setup, enable USB Debugging and run:

```bash
python3 moto_flasher.py post-check --expected-carrier teleu
```

Expected output: every check `[PASS]` (`ro.carrier=teleu`, `verifiedbootstate=green`, `flash.locked=1`, `vbmeta=locked`, baseband active).

---

## Software Channels (`teleu` vs `reteu` vs `retcn`)

| Channel | Meaning | Recommendation |
| --- | --- | --- |
| `teleu` | European telecom/multi-carrier channel (shares `RETEU` images) | **Recommended for CN→Global (`avr`)** — confirmed working for official OTA updates |
| `reteu` | Retail Europe | Often fails to receive OTAs on cross-flashed CN hardware |
| `retail` | Generic Retail | Only use if flashing matching `RETAIL` firmware |
| `retcn` | Retail China | Use when returning to official CN ROM (`--carrier retcn`) |

---

## Development & Tests

```bash
python3 -W error::ResourceWarning -m unittest discover -s tests -v
```

CI automatically verifies the test suite across **Ubuntu, macOS, and Windows** on Python 3.11 / 3.12 / 3.13.

## Credits & Acknowledgements

Special thanks to **[Martheus](https://www.youtube.com/watch?v=dHgfbxHqV6E)** (`@cmartheus`) for his original video tutorial, real-device testing, `teleu` OTA verification, and detailed brick-prevention notes that inspired and guided this project:

- Original YouTube tutorial: **[How To Flash Global ROM on Legion Y70 2026 (Motorola Edge 70 Max) ANY Motorola](https://www.youtube.com/watch?v=dHgfbxHqV6E)**

Thanks also to the **lolinet** firmware mirror maintainers and the broader Motorola / XDA community.

## License

[MIT](LICENSE)
