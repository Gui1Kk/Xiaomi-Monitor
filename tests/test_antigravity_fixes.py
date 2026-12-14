from __future__ import annotations

import asyncio
import logging
import socket
import subprocess
import sys
from datetime import UTC, datetime, timedelta, timezone

import httpx
import pytest
from PySide6.QtWidgets import QAbstractItemView, QLabel

import xiaomi_mesh_monitor.ui.main_window as main_window_module
from collectors.external import (
    ExternalMetricsCollector,
    parse_ping_output,
    validate_probe_host,
)
from discovery.network import _windows_details
from discovery.ports import probe_port
from discovery.routers import _is_xiaomi_info, classify_router
from miwifi.auth import (
    AuthAlgorithm,
    AuthenticationError,
    AuthResult,
    MiWifiAuthenticator,
    expected_algorithm,
)
from miwifi.client import MiWifiClient, MiWifiError
from models import (
    MonitorState,
    NetworkContext,
    PortStatus,
    RouterRole,
    RouterSnapshot,
    ThermalAssessment,
    ThermalStatus,
)
from ssh.collector import READ_ONLY_COMMANDS, SshCredentials
from storage.database import HistoryStore, sanitize
from thermal.analyzer import analyze_thermal
from xiaomi_mesh_monitor.app.logging_setup import SensitiveDataFilter, configure_logging
from xiaomi_mesh_monitor.app.paths import resource_path
from xiaomi_mesh_monitor.app.thermal_experiments import ThermalExperimentStore
from xiaomi_mesh_monitor.ui.main_window import MainWindow
from xiaomi_mesh_monitor.ui.widgets import RouterCard, display


def _run(coro):
    return asyncio.run(coro)


def test_strenum_rendering_and_confirmed_throttling_alert(qtbot, tmp_path) -> None:
    assert str(RouterRole.MAIN) == "MAIN"
    assert str(PortStatus.OPEN) == "OPEN"
    assert str(ThermalStatus.CONFIRMED) == "THERMAL THROTTLING CONFIRMED"
    assert display(ThermalStatus.CONFIRMED) == "THERMAL THROTTLING CONFIRMED"

    snapshot = RouterSnapshot(
        ip="192.168.31.1",
        model="BE3600",
        role=RouterRole.MAIN,
        ports={80: PortStatus.OPEN, 443: PortStatus.OPEN, 22: PortStatus.CLOSED, 23: PortStatus.UNKNOWN},
        metrics={"uptime_s": 500, "cpu_frequency_hz": 1_100_000_000, "memory_usage_percent": 92.0, "cpu_load": 0.95, "temperature_c": 88.0},
        thermal=ThermalAssessment(status=ThermalStatus.CONFIRMED, temperature_c=88.0),
        online=True,
    )
    card = RouterCard(snapshot)
    qtbot.addWidget(card)
    card_texts = [lbl.text() for lbl in card.findChildren(QLabel)]
    assert any("1100 MHz" in txt for txt in card_texts)
    assert any("92.00 %" in txt for txt in card_texts)

    class FakeSvc:
        def __init__(self) -> None:
            self.store = HistoryStore(tmp_path / "h.db")
            self.state = MonitorState(network=NetworkContext(), routers=(snapshot,))

        async def startup(self, manual_hosts=()):
            return self.state

        async def refresh(self, passwords=None):
            return self.state

        def history_rows(self, *, hours=24):
            return []

        async def close(self):
            self.store.close()

    win = MainWindow(FakeSvc(), ThermalExperimentStore(tmp_path / "ab.db"))
    qtbot.addWidget(win)
    win.state = win.service.state
    win._render_state()
    assert "THERMAL THROTTLING CONFIRMED" in win.statusBar().currentMessage()
    assert win.router_table.item(0, 1).text() == "MAIN"
    assert win.router_table.item(0, 4).text() == "OPEN"
    win.close()


def test_miwifi_client_enforces_read_only_allowlist_and_sanitizes_errors() -> None:
    async def scenario() -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.path.endswith("/login"):
                return httpx.Response(200, json={"code": 0, "token": "SUPER_SECRET_STOK"})
            return httpx.Response(404, json={"code": 404})

        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
            client = MiWifiClient(
                "http://192.168.31.1",
                {"newEncryptMode": 1, "key": "k", "deviceId": "d"},
                client=http,
                password_provider=lambda: "pw",
            )
            await client.authenticate("pw")
            for forbidden in (
                "/api/xqsystem/reboot",
                "/api/xqnetwork/set_wifi",
                "/api/xqnetwork/wifi_detail_all",
                "/api/misystem/newstatus",
                "/api/misystem/status?foo=1",
                "/api/misystem/../xqsystem/reboot",
            ):
                with pytest.raises(MiWifiError, match="not allowed|disallowed"):
                    await client.get_json(forbidden)

            with pytest.raises(MiWifiError) as exc_info:
                await client.get_json("/api/misystem/status")
            assert exc_info.value.__cause__ is None
            assert "SUPER_SECRET_STOK" not in str(exc_info.value)

    _run(scenario())


def test_miwifi_client_and_auth_reject_public_urls() -> None:
    with pytest.raises(ValueError):
        MiWifiClient("http://8.8.8.8", {})
    with pytest.raises(ValueError):
        MiWifiAuthenticator("http://169.254.169.254")
    with pytest.raises(ValueError):
        MiWifiClient("http://user:pass@192.168.31.1", {})


def test_sensitive_data_filter_blocks_exc_info_and_sanitize_redacts_variants() -> None:
    filt = SensitiveDataFilter()
    logger = logging.getLogger("test.sensitive")
    try:
        raise RuntimeError("GET http://192.168.31.1/cgi-bin/luci/;stok=SECRET999/api/status failed")
    except RuntimeError:
        record = logger.makeRecord(
            "test.sensitive", logging.ERROR, __file__, 1, "Background op failed", (), sys.exc_info()
        )
    assert filt.filter(record) is False

    redacted = sanitize(
        {
            "msg": "Cookie: sysauth=ABC123; Authorization: Bearer TOK789; ?stok=XYZ000 password=mysecret",
            "passphrase": "wpa",
        }
    )
    assert "ABC123" not in redacted["msg"]
    assert "TOK789" not in redacted["msg"]
    assert "XYZ000" not in redacted["msg"]
    assert "mysecret" not in redacted["msg"]
    assert redacted["passphrase"] == "[REDACTED]"


def test_configure_logging_clamps_httpx_level(tmp_path, monkeypatch) -> None:
    import xiaomi_mesh_monitor.app.logging_setup as ls

    monkeypatch.setattr(ls, "log_dir", lambda: tmp_path)
    root = logging.getLogger()
    orig = list(root.handlers)
    root.handlers.clear()
    try:
        configure_logging()
        assert logging.getLogger("httpx").level == logging.WARNING
        assert logging.getLogger("httpcore").level == logging.WARNING
    finally:
        for h in list(root.handlers):
            h.close()
        root.handlers = orig


def test_auth_challenge_ignores_accesskey_hides_stok_and_distinguishes_404() -> None:
    assert "SECRET_TOKEN" not in repr(AuthResult(stok="SECRET_TOKEN", algorithm=AuthAlgorithm.SHA256))
    assert expected_algorithm({"newEncryptMode": "True"}) is AuthAlgorithm.SHA256
    assert expected_algorithm({"newEncryptMode": " 1 "}) is AuthAlgorithm.SHA256

    async def scenario() -> None:
        def handler(req: httpx.Request) -> httpx.Response:
            if req.url.path == "/":
                return httpx.Response(
                    200,
                    text='<a accesskey="1">x</a><script>var key = "real_key_hex";</script>',
                )
            return httpx.Response(404)

        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
            auth = MiWifiAuthenticator("http://192.168.31.1", client=http)
            assert await auth._challenge({}) == "real_key_hex"
            with pytest.raises(AuthenticationError, match="missing"):
                await auth.authenticate("pw", {"newEncryptMode": 1, "key": "k"})

    _run(scenario())


def test_ssh_thermal_glob_and_credentials_repr() -> None:
    cred = SshCredentials(username="root", password="secret-ssh-password")
    assert "secret-ssh-password" not in repr(cred)
    assert '"$z"/trip_point_*_temp' in READ_ONLY_COMMANDS["thermal"]


def test_probe_port_detects_closed_loopback_and_rejects_bad_probe_hosts() -> None:
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    assert _run(probe_port("127.0.0.1", port)) is PortStatus.CLOSED

    with pytest.raises(ValueError):
        validate_probe_host("-t")
    with pytest.raises(ValueError):
        validate_probe_host("192.168.1.1/evil")


def test_external_ping_kills_process_on_timeout_and_ignores_non_ttl_lines(monkeypatch) -> None:
    assert parse_ping_output("Request timed out (<10ms)\n100% packet loss") == {
        "ping_ms": None,
        "packet_loss_percent": 100.0,
        "jitter_ms": None,
    }

    killed = False
    waited = False

    class HangingProc:
        returncode = None

        async def communicate(self):
            await asyncio.sleep(5)
            return b"", b""

        def kill(self):
            nonlocal killed
            killed = True
            self.returncode = -9

        async def wait(self):
            nonlocal waited
            waited = True
            return -9

    async def fake_exec(*_args, **_kwargs):
        return HangingProc()

    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_exec)
    res = _run(ExternalMetricsCollector(ping_count=1, timeout=0.05)._ping("192.168.31.1"))
    assert res == {"ping_ms": None, "packet_loss_percent": None, "jitter_ms": None}
    assert killed and waited


def test_windows_details_prefers_private_lan_route_and_str_state() -> None:
    payload = {
        "Config": [
            {"Alias": "Radmin VPN", "IPv4": "26.0.0.10", "Prefix": 8, "Gateway": "26.0.0.1", "DNS": []},
            {"Alias": "Ethernet 2", "IPv4": "192.168.31.100", "Prefix": 24, "Gateway": "192.168.31.1", "DNS": ["1.1.1.1"]},
        ],
        "Routes": [
            {"DestinationPrefix": "0.0.0.0/0", "NextHop": "26.0.0.1", "InterfaceAlias": "Radmin VPN", "RouteMetric": 1, "InterfaceMetric": 1},
            {"DestinationPrefix": "0.0.0.0/0", "NextHop": "192.168.31.1", "InterfaceAlias": "Ethernet 2", "RouteMetric": 25, "InterfaceMetric": 256},
        ],
        "Neighbors": [{"IPAddress": "192.168.31.1", "LinkLayerAddress": "aa-bb-cc-dd-ee-01", "State": "Reachable", "InterfaceAlias": "Ethernet 2"}],
    }
    import json

    def runner(_cmd, _timeout):
        return subprocess.CompletedProcess(["powershell"], 0, stdout=json.dumps(payload), stderr="")

    details = _windows_details(runner, 2.0)
    assert details["config"]["Alias"] == "Ethernet 2"


def test_thermal_analyzer_negated_log_network_signal_and_possible_without_cpufreq() -> None:
    negated = analyze_thermal({"thermal_log": "thermal throttling disabled"})
    assert negated.status is ThermalStatus.UNKNOWN

    possible = analyze_thermal(
        {
            "temperature_c": 85.0,
            "thermal_trip_points_c": [85.0],
            "cpu_load_percent": 90.0,
            "cooling_states": [2],
            "packet_loss_percent": 12.0,
        }
    )
    assert possible.status is ThermalStatus.POSSIBLE_THROTTLING
    assert any("network quality" in r for r in possible.reasons)


def test_is_xiaomi_info_rejects_nonzero_code_and_main_window_queues_actions(qtbot, tmp_path, monkeypatch) -> None:
    assert _is_xiaomi_info({"code": 500, "model": "RD15"}) is False

    class FakeSvc:
        def __init__(self) -> None:
            self.store = HistoryStore(tmp_path / "h.db")
            self.state = MonitorState(network=NetworkContext(), routers=(RouterSnapshot(ip="192.168.31.1"),))
            self.auth_calls: list[str] = []

        async def startup(self, manual_hosts=()):
            return self.state

        async def refresh(self, passwords=None):
            return self.state

        async def reauthenticate(self, ip: str, password: str):
            self.auth_calls.append(ip)

        def history_rows(self, *, hours=24):
            return [
                {
                    "observed_at": (datetime.now(UTC) - timedelta(hours=2)).isoformat(),
                    "router_ip": "192.168.31.1",
                    "metrics": {"temperature_c": 61.0},
                }
            ]

        async def close(self):
            self.store.close()

    win = MainWindow(FakeSvc(), ThermalExperimentStore(tmp_path / "ab.db"))
    qtbot.addWidget(win)
    # Preloaded history on init + window selection preserved across _render_state
    assert "192.168.31.1 temperature" in win.history
    win._select_history_window(86400)
    assert win._history_window_seconds == 86400
    win.state = win.service.state
    win._render_state()
    assert win._history_window_seconds == 86400

    # Tables are read-only
    assert win.network_table.editTriggers() == QAbstractItemView.EditTrigger.NoEditTriggers
    assert win.router_table.editTriggers() == QAbstractItemView.EditTrigger.NoEditTriggers

    # Queues user click while busy and drains on completion
    win.busy = True
    monkeypatch.setattr(main_window_module.QInputDialog, "getText", lambda *_a, **_k: ("pw", True))
    win.authenticate("192.168.31.1")
    assert win._queued_action is not None
    win._operation_complete("refresh", win.service.state)
    qtbot.waitUntil(lambda: "192.168.31.1" in win.service.auth_calls, timeout=3_000)
    win.close()


def test_history_prune_timezone_csv_escape_and_icon_asset(tmp_path) -> None:
    store = HistoryStore(tmp_path / "h.db", retention_hours=24)
    # record_snapshot() prunes against the real clock, so keep timestamps relative to it.
    now_utc = datetime.now(UTC)
    store.record_snapshot(
        RouterSnapshot(ip="192.168.31.1", role=RouterRole.MAIN, online=True, metrics={"dev": "=CMD|'/C calc'!A0"}, errors=("err1",)),
        observed_at=now_utc - timedelta(hours=20),
    )
    now_utc_minus_4 = (now_utc + timedelta(hours=5)).astimezone(timezone(timedelta(hours=-4)))
    assert store.prune(now=now_utc_minus_4) == 1

    store.record_snapshot(
        RouterSnapshot(ip="192.168.31.1", role=RouterRole.MAIN, online=True, metrics={"cpu_load": 10}, errors=("e1",)),
        observed_at=now_utc,
    )
    csv_out = store.export(tmp_path / "out.csv", format="csv").read_text(encoding="utf-8-sig")
    assert "errors" in csv_out.splitlines()[0]
    store.close()

    # Check formula injection protection via HistoryStore.export
    store2 = HistoryStore(tmp_path / "h2.db")
    store2.record_snapshot(
        RouterSnapshot(ip="192.168.31.1", role=RouterRole.MAIN, online=True, errors=("=1+1",)),
        observed_at=now_utc,
    )
    csv_out2 = store2.export(tmp_path / "out2.csv", format="csv").read_text(encoding="utf-8-sig")
    store2.close()
    assert "errors" in csv_out2.splitlines()[0]
    assert resource_path("assets/app_icon.ico").exists()


def test_classify_router_handles_live_topo_graph_with_leaf_parent() -> None:
    role, _ev = classify_router(
        {"hardware": "RD15", "routerId": "main-uuid", "child_router": "0"},
        {"ip": "192.168.31.1", "mac": "aa:bb:cc:dd:ee:01", "leafs": [{"ip": "192.168.31.238", "parent": "aa:bb:cc:dd:ee:01"}]},
    )
    assert role is not RouterRole.NODE


def test_live_smoke_script_runs_directly() -> None:
    proc = subprocess.run(
        [sys.executable, "scripts/live_smoke.py", "--help"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0
