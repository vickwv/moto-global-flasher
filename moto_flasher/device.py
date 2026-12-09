"""Cross-platform ADB and Fastboot wrapper with OS-specific USB diagnostics."""

from __future__ import annotations

import os
import platform
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple


class DeviceTools:
    """Manages adb/fastboot discovery, execution, and OS-specific connection workarounds."""

    def __init__(self, tools_dir: Optional[Path] = None) -> None:
        self.adb = self._find_binary("adb", tools_dir)
        self.fastboot = self._find_binary("fastboot", tools_dir)
        self.env = os.environ.copy()

    @staticmethod
    def _find_binary(name: str, tools_dir: Optional[Path]) -> str:
        exe_names = [f"{name}.exe", name] if platform.system() == "Windows" else [name]
        if tools_dir is not None:
            for candidate in exe_names:
                p = tools_dir / candidate
                if p.is_file():
                    return str(p)
            raise FileNotFoundError(f"Could not find {name} inside {tools_dir}")
        for candidate in exe_names:
            found = shutil.which(candidate)
            if found:
                return found
        raise FileNotFoundError(
            f"'{name}' not found in PATH. Install Android Platform Tools "
            "(https://developer.android.com/tools/releases/platform-tools) or pass --tools-dir."
        )

    def run(
        self,
        cmd: Sequence[str],
        cwd: Optional[Path] = None,
        env_extra: Optional[Dict[str, str]] = None,
        stream: bool = False,
        check: bool = True,
    ) -> Tuple[int, str]:
        run_env = self.env.copy()
        if env_extra:
            run_env.update(env_extra)

        if not stream:
            proc = subprocess.run(
                list(cmd),
                cwd=str(cwd) if cwd else None,
                env=run_env,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                errors="replace",
            )
            if check and proc.returncode != 0:
                raise RuntimeError(
                    f"Command failed (exit {proc.returncode}): {' '.join(cmd)}\n{proc.stdout}"
                )
            return proc.returncode, proc.stdout

        output_chunks: List[str] = []
        with subprocess.Popen(
            list(cmd),
            cwd=str(cwd) if cwd else None,
            env=run_env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            errors="replace",
            bufsize=1,
        ) as proc:
            assert proc.stdout is not None
            for line in proc.stdout:
                sys.stdout.write(line)
                sys.stdout.flush()
                output_chunks.append(line)
            returncode = proc.wait()

        combined = "".join(output_chunks)
        if check and returncode != 0:
            raise RuntimeError(f"Command failed (exit {returncode}): {' '.join(cmd)}")
        return returncode, combined

    def list_adb_devices(self) -> List[str]:
        _, out = self.run([self.adb, "devices", "-l"], check=False)
        devices = self._parse_adb_lines(out)

        # macOS fallback: recent macOS versions often hit usb_osx.cpp e00002c7 without ADB_LIBUSB=1
        if not devices and platform.system() == "Darwin":
            print(
                "[ADB] No device detected with default macOS USB backend. "
                "Retrying with ADB_LIBUSB=1..."
            )
            self.run([self.adb, "kill-server"], check=False)
            self.env["ADB_LIBUSB"] = "1"
            _, out = self.run([self.adb, "devices", "-l"], check=False)
            devices = self._parse_adb_lines(out)

        if any("no permissions" in line.lower() for line in devices) and platform.system() == "Linux":
            self.print_linux_udev_hint()
        return devices

    @staticmethod
    def _parse_adb_lines(raw: str) -> List[str]:
        lines = raw.splitlines()
        start = 0
        for idx, line in enumerate(lines):
            if line.strip().startswith("List of devices attached"):
                start = idx + 1
                break
        return [
            line.strip()
            for line in lines[start:]
            if line.strip() and not line.strip().startswith("*")
        ]

    def list_fastboot_devices(self) -> List[Tuple[str, str]]:
        """Returns list of (serial, mode) tuples from `fastboot devices`."""
        _, out = self.run([self.fastboot, "devices"], check=False)
        results: List[Tuple[str, str]] = []
        for raw_line in out.splitlines():
            line = raw_line.strip()
            if not line:
                continue
            parts = line.split()
            if len(parts) >= 2:
                results.append((parts[0], " ".join(parts[1:])))
        if any("no permissions" in mode.lower() for _, mode in results) and platform.system() == "Linux":
            self.print_linux_udev_hint()
        return results

    def require_single_fastboot_serial(self) -> str:
        devs = self.list_fastboot_devices()
        if not devs:
            self.print_os_connection_help(mode="fastboot")
            raise RuntimeError("No Fastboot device connected.")
        if len(devs) > 1:
            raise RuntimeError(
                f"Multiple Fastboot devices detected ({[d[0] for d in devs]}). "
                "Disconnect other Android devices so you cannot flash/lock the wrong phone!"
            )
        return devs[0][0]

    def fastboot_getvar(self, var: str) -> str:
        _, out = self.run([self.fastboot, "getvar", var], check=False)
        for line in out.splitlines():
            s = line.strip()
            prefix = f"{var}:"
            if s.lower().startswith(prefix.lower()):
                return s[len(prefix) :].strip()
        return ""

    def adb_getprop(self, prop: str) -> str:
        code, out = self.run([self.adb, "shell", "getprop", prop], check=False)
        return out.strip() if code == 0 else ""

    @staticmethod
    def print_linux_udev_hint() -> None:
        print(
            "\n[LINUX UDEV HINT] Device lacks USB permissions. Add Motorola (22b8) & Lenovo (17ef) rules:\n"
            '  echo \'SUBSYSTEM=="usb", ATTR{idVendor}=="22b8", MODE="0666", GROUP="plugdev"\' | sudo tee /etc/udev/rules.d/51-motorola.rules\n'
            '  echo \'SUBSYSTEM=="usb", ATTR{idVendor}=="17ef", MODE="0666", GROUP="plugdev"\' | sudo tee -a /etc/udev/rules.d/51-motorola.rules\n'
            "  sudo udevadm control --reload-rules && sudo udevadm trigger\n"
            "  # Then replug your USB cable."
        )

    @staticmethod
    def print_os_connection_help(mode: str = "adb") -> None:
        os_name = platform.system()
        print(f"\n[TROUBLESHOOTING] No {mode.upper()} device detected ({os_name}):")
        if mode == "adb":
            print("  1. On phone: Settings -> About Phone -> tap Build Number 8 times.")
            print("  2. Developer Options -> enable BOTH 'OEM Unlocking' and 'USB Debugging'.")
            print("  3. Switch USB mode from 'Charging only' to 'File transfer' and accept the RSA prompt.")
        else:
            print("  1. Power off phone, then hold Power + Volume Down to enter Fastboot mode.")
            print("  2. Use a quality data USB cable plugged directly into the computer.")

        if os_name == "Windows":
            print("  4. [Windows] Install Motorola USB / Fastboot drivers (check Device Manager for 'Android' with yellow icon).")
        elif os_name == "Darwin":
            print("  4. [macOS] Plug directly into a built-in USB-C port (or try a simple USB-A adapter if Apple Silicon USB-C stalls).")
            print("  5. [macOS] For ADB issues, this tool automatically tries ADB_LIBUSB=1.")
        elif os_name == "Linux":
            DeviceTools.print_linux_udev_hint()
