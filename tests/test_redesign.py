"""Behaviour the redesigned window promises: fast login, early routers, honest data."""

from __future__ import annotations

import asyncio
import math
from datetime import UTC, datetime, timedelta

import pytest

from models import MonitorState, NetworkContext, RouterRole, RouterSnapshot
from xiaomi_mesh_monitor.app.thermal_experiments import ThermalExperimentStore
from xiaomi_mesh_monitor.ui.formatting import (
    CPU,
    client_rows,
    field_text,
    format_bytes,
    format_uptime,
)
from xiaomi_mesh_monitor.ui.main_window import MainWindow

MAIN = RouterSnapshot(
    ip="192.168.31.1",
    mac="00:00:00:00:00:01",
    display_name="Sala",
    role=RouterRole.MAIN,
    online=True,
)
NODE = RouterSnapshot(
    ip="192.168.31.238",
    mac="00:00:00:00:00:02",
    display_name="<b>Quarto</b>",
    role=RouterRole.NODE,
    online=True,
)


class Service:
    def __init__(self) -> None:
        self.on_progress = None
        self.release: asyncio.Event | None = None
        self.logins: list[tuple[str, str]] = []
        self.rows: list[dict] = []
        self.state = MonitorState(network=NetworkContext(), routers=(MAIN, NODE))

    async def startup(self, manual_hosts=()):
        self.on_progress(self.state)
        self.release = asyncio.Event()
        await self.release.wait()
        return self.state

    async def refresh(self, passwords=None):
        return self.state

    async def reauthenticate(self, ip, password, **_kwargs):
        self.logins.append((ip, password))

    def history_rows(self, *, hours=24):
        return self.rows

    def close(self) -> None:
        pass


@pytest.fixture
def service() -> Service:
    return Service()


@pytest.fixture
def window(qtbot, tmp_path, service):
    win = MainWindow(service, ThermalExperimentStore(tmp_path / "ab.db"))
    qtbot.addWidget(win)
    win.show()
    qtbot.waitUntil(lambda: bool(win.cards), timeout=3_000)
    yield win
    win.close()


def _finish_startup(win: MainWindow, service: Service) -> None:
    win.bridge.loop.call_soon_threadsafe(service.release.set)


def test_routers_and_login_are_available_before_startup_ends(
    qtbot, window, service, monkeypatch
) -> None:
    assert window.busy
    assert list(window.cards) == ["192.168.31.1", "192.168.31.238"]
    prompts = []

    def prompt(ip):
        prompts.append(ip)
        return f"value-{ip}", False, True

    monkeypatch.setattr(window, "_prompt_router_password", prompt)
    window.authenticate("192.168.31.1")
    window.authenticate("192.168.31.238")
    assert prompts == ["192.168.31.1", "192.168.31.238"]  # asked at once, not after the scan
    assert service.logins == []

    _finish_startup(window, service)
    # Neither queued login replaces the other.
    qtbot.waitUntil(lambda: len(service.logins) == 2, timeout=3_000)
    qtbot.waitUntil(lambda: not window._pending_logins, timeout=3_000)


def test_refresh_updates_cards_in_place(qtbot, window, service) -> None:
    card = window.cards["192.168.31.238"]
    assert card.title.text() == "<b>Quarto</b>"
    _finish_startup(window, service)
    qtbot.waitUntil(lambda: not window.busy, timeout=3_000)
    window.refresh()
    qtbot.waitUntil(lambda: not window.busy, timeout=3_000)
    assert window.cards["192.168.31.238"] is card


def test_refused_login_says_so_and_keeps_nothing(window) -> None:
    window._pending_logins["192.168.31.1"] = ("value", True)
    window._operation_failed("authenticate 192.168.31.1", "AuthenticationRejected: refused")
    assert window._pending_logins == {}
    assert "value" not in window.diagnostics_text.toPlainText()


def test_history_shows_a_gap_and_drops_old_samples(window) -> None:
    now = datetime.now(UTC).timestamp()
    window.history = {"192.168.31.1 ping": [(now - 90_000, 1.0), (now - 200, 2.0)]}
    window._append_history("192.168.31.1 ping", now, 3.0)
    assert window.history["192.168.31.1 ping"] == [(now - 200, 2.0), (now, 3.0)]
    window._draw_history()
    _xs, ys = window.plot.listDataItems()[0].getOriginalDataset()
    assert ys[0] == 2.0 and math.isnan(ys[1]) and ys[2] == 3.0


def test_a_full_day_of_history_loads_quickly(qtbot, tmp_path, service) -> None:
    start = datetime.now(UTC) - timedelta(hours=23)
    service.rows = [
        {
            "observed_at": (start + timedelta(seconds=5 * index)).isoformat(),
            "router_ip": "192.168.31.1",
            "metrics": {"ping_ms": 1.0, "packet_loss_percent": 0.0},
        }
        for index in range(16_000)
    ]
    began = datetime.now(UTC)
    win = MainWindow(service, ThermalExperimentStore(tmp_path / "day.db"))
    qtbot.addWidget(win)
    assert (datetime.now(UTC) - began).total_seconds() < 5  # was quadratic: minutes
    assert len(win.history["192.168.31.1 ping"]) == 16_000
    win.close()


def test_client_rows_merge_routers_and_skip_offline_and_mesh_nodes() -> None:
    devices = [
        {
            "name": "TV",
            "mac": "00:00:00:00:01:01",
            "type": 0,
            "parent": "00:00:00:00:00:02",
            "ip": [{"ip": "192.168.31.20", "downspeed": "2048"}],
        },
        {"name": "Antigo", "mac": "00:00:00:00:01:02", "online": 0, "ip": "192.168.31.21"},
        {"name": "Nó", "mac": "00:00:00:00:00:02", "ip": "192.168.31.238"},
        "malformed",
    ]
    main = {"ip": "192.168.31.1", "role": "MAIN", "metrics": {"devices": devices}}
    node = {
        "ip": "192.168.31.238",
        "mac": "00:00:00:00:00:02",
        "display_name": "Quarto",
        "metrics": {"devices": devices[:1]},
    }
    rows = client_rows([node, main])
    assert [(row["name"], row["router"], row["connection"], row["down"]) for row in rows] == [
        ("TV", "Quarto", "Cabo", 2048.0)
    ]


def test_missing_values_are_never_invented() -> None:
    _label, reader, needs_login = CPU
    assert field_text({"metrics": {}}, reader, needs_login) == ("Entre para ver", False)
    assert field_text({"metrics": {}, "authenticated": True}, reader, needs_login) == (
        "Não informado pelo roteador",
        False,
    )
    assert field_text({"metrics": {"cpu_load_percent": 0}}, reader, needs_login) == ("0 %", True)
    assert format_bytes(1536) == "1,5 KB"
    assert format_bytes(None) is None
    assert format_uptime(93_784) == "1 d 2 h"
