from __future__ import annotations

import sys
from pathlib import Path

from platformdirs import user_data_dir, user_log_dir

APP_NAME = "XiaomiMeshMonitor"
APP_AUTHOR = "Gui1Kk"


def _writable_dir(path: str) -> Path:
    target = Path(path)
    target.mkdir(parents=True, exist_ok=True)
    return target


def data_dir() -> Path:
    """Return a per-user writable directory, including in a frozen build."""
    return _writable_dir(user_data_dir(APP_NAME, APP_AUTHOR))


def log_dir() -> Path:
    return _writable_dir(user_log_dir(APP_NAME, APP_AUTHOR))


def export_dir() -> Path:
    return _writable_dir(str(data_dir() / "exports"))


def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def resource_path(relative: str) -> Path:
    """Resolve bundled asset path in both development and PyInstaller builds."""
    if is_frozen():
        base = Path(getattr(sys, "_MEIPASS", Path(sys.executable).resolve().parent))
    else:
        base = Path(__file__).resolve().parents[2]
    return base / relative
