from __future__ import annotations

import sys

import pytest
from conftest import MemoryCredentialStore

import xiaomi_mesh_monitor.ui.main_window as main_window_module
from miwifi import AuthenticationRejected
from models import MonitorState, NetworkContext, PortStatus, RouterRole, RouterSnapshot
from xiaomi_mesh_monitor.app.credentials import CredentialStore
from xiaomi_mesh_monitor.app.thermal_experiments import ThermalExperimentStore
from xiaomi_mesh_monitor.ui.main_window import MainWindow

MAIN_MAC = "00:00:00:00:00:01"
NODE_MAC = "00:00:00:00:00:02"


def test_credential_store_rejects_non_private_or_invalid_ips() -> None:
    store = CredentialStore()
    for bad in ("8.8.8.8", "169.254.1.10", "not-an-ip", ""):
        with pytest.raises(ValueError):
            store.get_password(bad, MAIN_MAC)
        with pytest.raises(ValueError):
            store.set_password(bad, MAIN_MAC, "secret")
        with pytest.raises(ValueError):
            store.delete_password(bad)


@pytest.mark.skipif(sys.platform != "win32", reason="Windows Credential Manager test")
def test_windows_credential_store_round_trip() -> None:
    store = CredentialStore()
    assert store.available is True
    test_ip = "10.255.254.253"
    secret = "AuditTest!çÇ123"
    try:
        assert store.set_password(test_ip, None, secret) is False
        assert store.set_password(test_ip, "00-00-00-00-00-01", secret) is True
        assert store.get_password(test_ip, MAIN_MAC) == secret
        assert store.get_password(test_ip, NODE_MAC) is None
        assert store.get_password(test_ip, None) is None
        assert store.delete_password(test_ip) is True
        assert store.get_password(test_ip, MAIN_MAC) is None
    finally:
        store.delete_password(test_ip)


def test_remember_checkbox_saves_only_when_auth_succeeds(qtbot, tmp_path, monkeypatch) -> None:
    creds = MemoryCredentialStore()

    class AuthSvc:
        def __init__(self) -> None:
            self.fail_next = False
            self.state = MonitorState(
                network=NetworkContext(ipv4="192.168.31.100", subnet="192.168.31.0/24"),
                routers=(
                    RouterSnapshot(
                        ip="192.168.31.1",
                        mac=MAIN_MAC,
                        model="xiaomi.router.rd15",
                        role=RouterRole.MAIN,
                        ports={80: PortStatus.OPEN},
                        online=True,
                    ),
                ),
            )

        async def startup(self, manual_hosts=()):
            return self.state

        async def refresh(self, passwords=None):
            return self.state

        async def reauthenticate(self, ip: str, password: str):
            if self.fail_next:
                raise RuntimeError("rejected")

        def history_rows(self, *, hours=24):
            return []

        def diagnostic_details(self):
            return {}

        def close(self) -> None:
            pass

    svc = AuthSvc()
    win = MainWindow(svc, ThermalExperimentStore(tmp_path / "ab.db"), credential_store=creds)  # type: ignore[arg-type]
    qtbot.addWidget(win)
    win.show()
    qtbot.waitUntil(lambda: win.state is not None and not win.busy, timeout=3_000)

    # Failed auth must NOT persist password.
    svc.fail_next = True
    monkeypatch.setattr(win, "_prompt_router_password", lambda _ip: ("wrong-pass", True, True))
    win.authenticate("192.168.31.1")
    qtbot.waitUntil(lambda: not win.busy, timeout=3_000)
    assert creds.get_password("192.168.31.1", MAIN_MAC) is None
    assert win.auto_login_enabled.isChecked() is False

    # Successful auth with remember=True saves password and enables auto-login.
    svc.fail_next = False
    monkeypatch.setattr(win, "_prompt_router_password", lambda _ip: ("right-pass", True, True))
    win.authenticate("192.168.31.1")
    qtbot.waitUntil(lambda: creds.get_password("192.168.31.1", MAIN_MAC) == "right-pass", timeout=3_000)
    qtbot.waitUntil(lambda: not win.busy, timeout=3_000)
    assert win.auto_login_enabled.isChecked() is True

    # A later login without "remember" removes the older saved password.
    monkeypatch.setattr(win, "_prompt_router_password", lambda _ip: ("newer", False, True))
    win.authenticate("192.168.31.1")
    qtbot.waitUntil(
        lambda: creds.get_password("192.168.31.1", MAIN_MAC) is None, timeout=3_000
    )

    win.close()


@pytest.mark.parametrize("main_mac", [MAIN_MAC, "00:00:00:00:00:99", None])
def test_startup_auto_login_runs_once_handles_failures_and_can_forget(
    qtbot, tmp_path, main_mac
) -> None:
    creds = MemoryCredentialStore(
        {
            "192.168.31.1": (MAIN_MAC, "good-secret-1"),
            "192.168.31.238": (NODE_MAC, "stale-secret-2"),
        }
    )

    class AutoLoginSvc:
        def __init__(self) -> None:
            self.auth_calls: list[str] = []
            self.authed_ips: set[str] = set()
            self.refresh_count = 0

        def _state(self) -> MonitorState:
            return MonitorState(
                network=NetworkContext(ipv4="192.168.31.100", subnet="192.168.31.0/24"),
                routers=(
                    RouterSnapshot(
                        ip="192.168.31.1",
                        mac=main_mac,
                        role=RouterRole.MAIN,
                        online=True,
                        authenticated="192.168.31.1" in self.authed_ips,
                    ),
                    RouterSnapshot(
                        ip="192.168.31.238",
                        mac=NODE_MAC,
                        role=RouterRole.NODE,
                        online=True,
                        authenticated="192.168.31.238" in self.authed_ips,
                    ),
                ),
            )

        async def startup(self, manual_hosts=()):
            return self._state()

        async def refresh(self, passwords=None):
            self.refresh_count += 1
            return self._state()

        async def reauthenticate(self, ip: str, password: str):
            self.auth_calls.append(ip)
            if ip == "192.168.31.238":
                raise AuthenticationRejected("wrong password")
            self.authed_ips.add(ip)

        def history_rows(self, *, hours=24):
            return []

        def diagnostic_details(self):
            return {}

        def close(self) -> None:
            pass

    # Pre-enable auto-login in isolated settings before constructing MainWindow.
    settings = main_window_module.QSettings()
    settings.setValue("auth/auto_login", True)
    settings.sync()

    svc = AutoLoginSvc()
    win = MainWindow(svc, ThermalExperimentStore(tmp_path / "ab2.db"), credential_store=creds)  # type: ignore[arg-type]
    qtbot.addWidget(win)
    win.show()

    qtbot.waitUntil(lambda: svc.refresh_count >= 1 and not win.busy, timeout=4_000)
    # The same IP with another (or unknown) MAC must never receive the password.
    expected = ["192.168.31.1", "192.168.31.238"] if main_mac == MAIN_MAC else ["192.168.31.238"]
    assert svc.auth_calls == expected
    assert ("192.168.31.1" in svc.authed_ips) is (main_mac == MAIN_MAC)
    assert creds.get_password("192.168.31.238", NODE_MAC) is None  # refused, so removed
    assert "192.168.31.238" not in svc.authed_ips
    assert "stale-secret-2" not in win.diagnostics_text.toPlainText()
    assert "192.168.31.238" in win.diagnostics_text.toPlainText()
    assert "192.168.31.238" in win.statusBar().currentMessage()

    # Calling _maybe_start_auto_login again does not retry already attempted routers.
    win._maybe_start_auto_login()
    assert svc.auth_calls == expected

    # Forget clears stored passwords and disables auto-login.
    win._forget_saved_passwords()
    assert creds.clear_all() == 0
    assert win.auto_login_enabled.isChecked() is False
    assert win._is_auto_login_enabled() is False

    win.close()
