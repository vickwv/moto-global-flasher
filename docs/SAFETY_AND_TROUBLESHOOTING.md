# Safety & Troubleshooting Guide

This guide covers every real-world edge case encountered when converting Motorola / Lenovo CN phones (such as **Lenovo Legion Y70 2026 / `avr`**) to official Global ROM and relocking the bootloader.

---

## 1. Why Booting Before Relocking Causes a Hard Brick

When you flash a cross-region stock firmware (e.g. `RETCN` → `RETEU`/`TELEU`) while unlocked and let Android boot up first, the OS writes region/provisioning/AVB metadata onto persistent partitions. If you then lock the bootloader afterward, Verified Boot detects the mismatch and refuses to boot (`No OS found` / `Your device is corrupt`), often locking you out of fastboot recovery.

- **Rule:** If you want a locked bootloader, **never boot into Android after `flash` finishes**. Stay in Fastboot, set the carrier UTAG (`fastboot oem config carrier teleu`), wipe `userdata`/`metadata`/`cache`, and run `fastboot oem lock` directly.
- **If you accidentally booted into Android:** Do **not** run `relock`. Re-enter Fastboot and re-run `moto_flasher.py flash` cleanly from start to finish (zero reboot), then run `relock`.

---

## 2. Understanding Anti-Rollback (ARB) Version Numbers

Motorola enforces Anti-Rollback across both major Android releases and build increments:

| Current Device Build | Candidate Target Firmware | Verdict |
| --- | --- | --- |
| `W3WWL36.65-48-7` (Android 16) | `W3WW36.65-25-3-4` (Android 16) | ❌ **DANGER (downgrade `-25` < `-48`)** |
| `W3WWL36.65-48-7` (Android 16) | `W3WW36.65-64-4` (Android 16) | ✅ **SAFE (upgrade `-64` > `-48`)** |
| `W3WWL36.65-48-7` (Android 16) | `A171WWH.15-43` (Android 17) | ✅ **SAFE (major upgrade 17 > 16)** |
| `A171WWH.15-43` (Android 17) | `W3WW36.65-64-4` (Android 16) | ❌ **DANGER (major downgrade 16 < 17)** |

> **Tip for brand-new phones:** Do NOT accept pending CN system updates before checking which Global ROM builds are currently published.

---

## 3. OEM Unlocking Toggle Is Greyed Out

- **On a brand-new phone** or **immediately after relocking**: Motorola's server-side activation check often keeps the **OEM Unlocking** switch greyed out.
- **Fix:** Insert a SIM or stay connected to stable Wi-Fi, keep the phone powered on and used normally for **7–10 days**. Changing the phone's system clock does not bypass this server-side timer.

---

## 4. Motorola Unlock Portal: "Can my device be unlocked?" Button Does Not Activate

Common causes:
1. Extra spaces, newlines, or leftover `(bootloader)` prefixes in the pasted string — always copy the exact single line printed by `moto_flasher.py check --get-unlock-data`.
2. Not signed into a Motorola account on the portal page, or regional browser/cookie blockers interfering with the form.
3. Carrier-locked hardware (e.g. certain US carrier variants) that Motorola permanently excludes from bootloader unlocking.

---

## 5. OS-Specific USB Connection Issues

### macOS (`usb_osx.cpp:168 Unable to create an interface plug-in (e00002c7)`)
- Recent macOS releases (e.g. Apple Silicon) frequently hit an IOKit plugin error in `adb`'s default USB backend even when the phone exposes `ADB Interface@0`.
- **Fix:** `moto_flasher.py` automatically detects this and restarts `adb` with `ADB_LIBUSB=1`. Manually:
  ```bash
  adb kill-server && ADB_LIBUSB=1 adb devices -l
  ```
- **Cable / Port tip:** Plug a good data cable directly into a built-in USB-C port. If `fastboot` stalls on an Apple Silicon Mac, try a simple USB-A adapter + USB-A-to-C cable.

### Windows (`waiting for device` or "Super-Fast Fake Flash")
- **`waiting for device` in Fastboot:** Install official Motorola USB Drivers, open Device Manager while in Fastboot, and update the driver for any `Android` / `Fastboot` device with a yellow warning icon.
- **Fake "super-fast flash" in GUI tools:** Occurs when firmware is extracted deep inside nested/non-ASCII folders or spaces. `moto_flasher.py` avoids this by running `fastboot` directly with strict exit-code checks; still prefer short ASCII paths like `C:\moto_rom`.

### Linux (`no permissions` in `adb` or `fastboot`)
<a id="linux-udev-rules"></a>
Add udev rules for Motorola (`22b8`) and Lenovo (`17ef`):

```bash
echo 'SUBSYSTEM=="usb", ATTR{idVendor}=="22b8", MODE="0666", GROUP="plugdev"' | sudo tee /etc/udev/rules.d/51-motorola.rules
echo 'SUBSYSTEM=="usb", ATTR{idVendor}=="17ef", MODE="0666", GROUP="plugdev"' | sudo tee -a /etc/udev/rules.d/51-motorola.rules
sudo udevadm control --reload-rules && sudo udevadm trigger
```

Unplug and replug the USB cable afterward.

---

## 6. Why `fastboot getvar ro.carrier` Still Shows the Old Channel Right After `oem config carrier`

When you run `fastboot oem config carrier teleu`, Motorola writes `teleu` into the persistent **UTAG** partition, whereas `getvar ro.carrier` reflects the value loaded when the current Fastboot session booted.

- Verify persistence with `fastboot oem config carrier` (read-only) and confirm `<value>teleu</value>`.
- Do **not** reboot just to see `getvar ro.carrier` update before relocking — lock first, and `ro.carrier` will show `teleu` once booted into Android!

---

## 7. Returning to China ROM (`retcn`) Later

1. Wait 7–10 days online until **OEM Unlocking** becomes available again.
2. Unlock the bootloader again using your Motorola unlock code.
3. Obtain an official CN (`RETCN`) fastboot firmware package whose version is **equal to or newer than** your current Global ROM (never downgrade!).
4. Run `moto_flasher.py flash --firmware <cn_rom>` (zero reboot).
5. Run `moto_flasher.py relock --carrier retcn --receipt <receipt_path>`.
