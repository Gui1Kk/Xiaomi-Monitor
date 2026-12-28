"""Behaviour the redesigned window promises: fast login, early routers, honest data."""

from __future__ import annotations

import asyncio
import math
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import QLabel
from qfluentwidgets import InfoBar, qrouter

from models import (
    MonitorState,
    NetworkContext,
    RouterRole,
    RouterSnapshot,
    ThermalAssessment,
    ThermalStatus,
)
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
    # The library's back-button history is global and keeps windows of earlier tests.
    qrouter.history.clear()
    qrouter.stackHistories.clear()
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
    win = MainWindow(service, ThermalExperimentStore(tmp_path / "day.db"))
    qtbot.addWidget(win)
    # Loaded in the background; it was quadratic and took minutes.
    qtbot.waitUntil(lambda: bool(win.history), timeout=5_000)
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


def test_a_router_name_with_html_never_loads_files(qtbot, tmp_path, window, service) -> None:
    image = QPixmap(300, 200)
    image.fill()
    path = tmp_path / "x.png"
    assert image.save(str(path))
    evil = f'<img src="{path.as_uri()}">'
    service.state = replace(
        service.state,
        routers=(
            replace(
                MAIN,
                display_name=evil,
                metrics={"ping_ms": 1.0, "mesh_backhaul": evil},
                thermal=ThermalAssessment(status=ThermalStatus.CONFIRMED),
            ),
        ),
    )
    _finish_startup(window, service)
    qtbot.waitUntil(lambda: not window.busy, timeout=3_000)
    window.refresh()
    qtbot.waitUntil(lambda: evil in window.cards["192.168.31.1"].title.text(), timeout=3_000)
    window._notify("warning", evil, evil)

    assert window.alert_text.text().startswith("<img") or evil in window.alert_text.text()
    for label in window.findChildren(QLabel):
        if evil in label.text():
            assert label.textFormat() == Qt.TextFormat.PlainText, label.objectName()
    bar = window.findChildren(InfoBar)[-1]
    assert bar.titleLabel.isVisible()
    assert bar.titleLabel.text().replace("\n", "").startswith("<img")
    for _sample, label in window.plot.plotItem.legend.items:
        assert "&lt;img" in label.text and label.height() < 100


def test_read_test_report_survives_refreshes(qtbot, window, service) -> None:
    _finish_startup(window, service)
    qtbot.waitUntil(lambda: not window.busy, timeout=3_000)
    window._operation_complete("test_endpoints", {"probe": "report-marker"})
    window.refresh()
    qtbot.waitUntil(lambda: not window.busy, timeout=3_000)
    assert "report-marker" in window.diagnostics_text.toPlainText()


def test_auto_login_retries_after_a_timeout_but_not_after_a_refusal(window) -> None:
    window._auto_login_complete({"192.168.31.1": "ConnectTimeout"})
    assert window._auto_login_retry_at.get("192.168.31.1") != math.inf
    window._auto_login_complete({"192.168.31.1": "AuthenticationRejected"})
    assert window._auto_login_retry_at["192.168.31.1"] == math.inf


def test_new_search_keeps_values_and_the_typed_address(window) -> None:
    complete = replace(window.state, routers=(replace(MAIN, metrics={"ping_ms": 1.0}), NODE))
    window.state = complete
    window._show_partial(replace(complete, routers=(MAIN, NODE)))
    assert window.state is complete
    window.startup(("192.168.31.50",))
    window.startup()
    assert window._manual_hosts == ("192.168.31.50",)


def test_many_routers_do_not_widen_the_details_page(window) -> None:
    window.state = replace(
        window.state,
        routers=tuple(
            replace(NODE, ip=f"192.168.31.{n}", display_name=f"Roteador do quarto {n}")
            for n in range(2, 8)
        ),
    )
    window._render_state()
    assert len(window.detail_tabs.items) == 6
    assert window.detail_tabs.sizeHint().width() > 1000
    # The strip scrolls by itself, so the page does not have to.
    assert window.detail_strip.minimumSizeHint().width() < 200


def test_window_opens_centered_on_the_screen(window) -> None:
    area = window.screen().availableGeometry()
    offset = window.geometry().center() - area.center()
    assert abs(offset.x()) <= 1 and abs(offset.y()) <= 1
    assert window.width() <= max(area.width() - 40, window.minimumWidth())
    assert window.height() <= max(area.height() - 40, window.minimumHeight())
