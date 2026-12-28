from __future__ import annotations

import pytest
from PySide6.QtCore import QSettings

import xiaomi_mesh_monitor.ui.main_window as main_window_module


class MemoryCredentialStore:
    """In-memory stand-in with the same MAC binding as the real store."""

    available = True

    def __init__(self, initial: dict[str, tuple[str, str]] | None = None) -> None:
        self._items = dict(initial or {})

    def get_password(self, ip: str, mac: str | None) -> str | None:
        saved_mac, password = self._items.get(ip, (None, None))
        return password if mac is not None and mac == saved_mac else None

    def set_password(self, ip: str, mac: str | None, password: str) -> bool:
        if not password or mac is None:
            return False
        self._items[ip] = (mac, password)
        return True

    def delete_password(self, ip: str) -> bool:
        return self._items.pop(ip, None) is not None

    def clear_all(self) -> int:
        count = len(self._items)
        self._items.clear()
        return count


@pytest.fixture(autouse=True)
def isolate_user_data(monkeypatch, tmp_path):
    """No test may read or change the developer's real settings or saved passwords."""
    ini_path = str(tmp_path / "ui-settings.ini")
    monkeypatch.setattr(
        main_window_module,
        "QSettings",
        lambda *_args, **_kwargs: QSettings(ini_path, QSettings.Format.IniFormat),
    )
    monkeypatch.setattr(main_window_module, "CredentialStore", MemoryCredentialStore)
