"""Per-device persistent flash state store to close relock bypass & stale-receipt gaps."""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any, Dict, Optional


def get_state_dir() -> Path:
    override = os.environ.get("MOTO_FLASHER_STATE_DIR", "").strip()
    if override:
        p = Path(override).expanduser().resolve()
    else:
        p = Path.home() / ".moto-global-flasher"
    p.mkdir(parents=True, exist_ok=True)
    return p


def state_file_for_serial(serial: str) -> Path:
    safe_serial = re.sub(r"[^A-Za-z0-9._-]", "_", serial.strip() or "unknown")
    return get_state_dir() / f"state_{safe_serial}.json"


def save_device_state(
    serial: str,
    payload: Dict[str, Any],
    receipt_path: Optional[Path] = None,
) -> Path:
    """Persist flash/relock state both per-serial (global) and optionally to receipt_path."""
    text = json.dumps(payload, indent=2) + "\n"
    state_path = state_file_for_serial(serial)
    state_path.write_text(text, encoding="utf-8")
    if receipt_path is not None:
        receipt_path.parent.mkdir(parents=True, exist_ok=True)
        receipt_path.write_text(text, encoding="utf-8")
    return state_path


def load_device_state(serial: str) -> Optional[Dict[str, Any]]:
    path = state_file_for_serial(serial)
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None
