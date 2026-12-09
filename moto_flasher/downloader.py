"""Resumable HTTP firmware downloader and lolinet mirror directory browser."""

from __future__ import annotations

import re
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import List, Optional

from .verifier import check_free_disk_space

USER_AGENT = "moto-global-flasher/2.0 (Python stdlib)"


def list_mirror_directory(url: str, timeout: int = 20) -> List[str]:
    """List firmware .zip files or subdirectories from an HTTP index page (e.g. lolinet)."""
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        html = resp.read().decode("utf-8", errors="replace")

    entries: List[str] = []
    for href in re.findall(r'href="([^"]+)"', html):
        if (
            href.startswith("?")
            or href.startswith("/_")
            or href.startswith("//")
            or href.startswith("http")
            or href in ("/", "../", "..")
        ):
            continue
        if href.endswith(".zip") or href.endswith("/"):
            entries.append(href)
    return sorted(set(entries))


def format_eta(seconds: float) -> str:
    if seconds <= 0 or seconds > 360000:
        return "--:--"
    mins, secs = divmod(int(seconds), 60)
    hours, mins = divmod(mins, 60)
    if hours > 0:
        return f"{hours:d}h{mins:02d}m{secs:02d}s"
    return f"{mins:02d}m{secs:02d}s"


def download_firmware(
    url: str,
    dest_path: Path,
    timeout: int = 30,
    max_retries: int = 5,
) -> Path:
    """
    Download a firmware file with HTTP Range resume support, disk space check,
    live speed/ETA progress, and exact Content-Length validation.
    """
    dest_path = dest_path.expanduser().resolve()
    dest_path.parent.mkdir(parents=True, exist_ok=True)

    # Probe total file size first
    head_req = urllib.request.Request(url, method="HEAD", headers={"User-Agent": USER_AGENT})
    total_size: Optional[int] = None
    accept_ranges = False
    try:
        with urllib.request.urlopen(head_req, timeout=timeout) as resp:
            cl = resp.headers.get("Content-Length")
            if cl and cl.isdigit():
                total_size = int(cl)
            accept_ranges = "bytes" in (resp.headers.get("Accept-Ranges") or "").lower()
    except urllib.error.URLError:
        pass

    existing = dest_path.stat().st_size if dest_path.is_file() else 0
    if total_size is not None and existing == total_size and total_size > 0:
        print(f"[DL] File already completely downloaded: {dest_path} ({total_size} bytes)")
        return dest_path

    if total_size is not None:
        needed = max(0, total_size - existing) + 512 * 1024 * 1024
        ok_space, free_bytes = check_free_disk_space(dest_path.parent, needed)
        if not ok_space:
            raise RuntimeError(
                f"Insufficient disk space for download: need ~{needed / (1024 ** 3):.1f} GiB, "
                f"only {free_bytes / (1024 ** 3):.1f} GiB free."
            )

    for attempt in range(1, max_retries + 1):
        existing = dest_path.stat().st_size if dest_path.is_file() else 0
        if total_size is not None and existing > total_size:
            print(
                f"[DL] Local file ({existing} bytes) is larger than remote ({total_size} bytes); "
                "restarting download cleanly..."
            )
            dest_path.unlink(missing_ok=True)
            existing = 0

        headers = {"User-Agent": USER_AGENT}
        mode = "wb"
        if existing > 0 and accept_ranges:
            headers["Range"] = f"bytes={existing}-"
            mode = "ab"
            print(f"[DL] Resuming download from {existing / (1024 ** 2):.1f} MB (attempt {attempt})...")
        else:
            existing = 0
            print(f"[DL] Starting download -> {dest_path} (attempt {attempt})...")

        req = urllib.request.Request(url, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                if mode == "ab" and resp.status != 206:
                    # Server ignored Range; restart cleanly
                    existing = 0
                    mode = "wb"
                if total_size is None:
                    cl = resp.headers.get("Content-Length")
                    if cl and cl.isdigit():
                        total_size = existing + int(cl)

                downloaded = existing
                t_start = time.time()
                t_last = 0.0
                bytes_this_session = 0

                with dest_path.open(mode) as f:
                    while True:
                        chunk = resp.read(1024 * 1024)
                        if not chunk:
                            break
                        f.write(chunk)
                        downloaded += len(chunk)
                        bytes_this_session += len(chunk)
                        now = time.time()
                        if now - t_last >= 0.5:
                            elapsed = max(0.001, now - t_start)
                            speed = bytes_this_session / elapsed
                            if total_size:
                                pct = downloaded * 100.0 / total_size
                                eta = format_eta((total_size - downloaded) / max(speed, 1.0))
                                sys.stdout.write(
                                    f"\r[DL] {pct:5.1f}%  {downloaded / (1024 ** 3):.2f}/"
                                    f"{total_size / (1024 ** 3):.2f} GiB  "
                                    f"{speed / (1024 ** 2):5.1f} MB/s  ETA {eta}   "
                                )
                            else:
                                sys.stdout.write(
                                    f"\r[DL] {downloaded / (1024 ** 2):.1f} MB  "
                                    f"{speed / (1024 ** 2):5.1f} MB/s   "
                                )
                            sys.stdout.flush()
                            t_last = now
                sys.stdout.write("\n")
                sys.stdout.flush()

            final_size = dest_path.stat().st_size
            if total_size is not None and final_size != total_size:
                raise RuntimeError(
                    f"Incomplete download: got {final_size} bytes, expected {total_size} bytes."
                )
            print(f"[DL] Complete: {dest_path} ({final_size / (1024 ** 3):.2f} GiB)")
            return dest_path
        except urllib.error.HTTPError as exc:
            sys.stdout.write("\n")
            if exc.code == 416 and dest_path.is_file():
                print("[DL] HTTP 416 Range Not Satisfiable; removing stale partial file and restarting...")
                dest_path.unlink(missing_ok=True)
                accept_ranges = False
                if attempt < max_retries:
                    continue
            if attempt >= max_retries:
                raise RuntimeError(f"Download failed after {max_retries} attempts: {exc}") from exc
            wait_s = attempt * 3
            print(f"[DL] Transient HTTP error ({exc}); retrying in {wait_s}s...")
            time.sleep(wait_s)
        except (urllib.error.URLError, TimeoutError, OSError, RuntimeError) as exc:
            sys.stdout.write("\n")
            if attempt >= max_retries:
                raise RuntimeError(f"Download failed after {max_retries} attempts: {exc}") from exc
            wait_s = attempt * 3
            print(f"[DL] Transient error ({exc}); retrying in {wait_s}s...")
            time.sleep(wait_s)

    raise RuntimeError("Download did not complete.")
