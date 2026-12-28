from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from pathlib import Path

from models import MonitorState, NetworkContext, PortStatus, RouterRole, RouterSnapshot
from xiaomi_mesh_monitor.app.thermal_experiments import ThermalExperimentStore
from xiaomi_mesh_monitor.ui.main_window import MainWindow


class FakeService:
    def __init__(self) -> None:
        self.closed = False
        self.state = MonitorState(
            network=NetworkContext(
                adapter_name="Ethernet 2",
                ipv4="192.168.31.100",
                prefix_length=24,
                subnet="192.168.31.0/24",
                gateway="192.168.31.1",
                internet_probe_host="1.1.1.1",
                internet_metrics={"available": True, "ping_ms": 20.0},
            ),
            routers=(
                RouterSnapshot(
                    ip="192.168.31.1",
                    model="BE3600",
                    hardware="RD15",
                    firmware="1.0.87",
                    role=RouterRole.MAIN,
                    ports={80: PortStatus.OPEN, 22: PortStatus.UNKNOWN},
                    metrics={"ping_ms": 3.1, "temperature_c": None},
                    online=True,
                ),
            ),
            diagnostics=("read-only smoke state",),
        )

    async def startup(self, manual_hosts=()):
        assert manual_hosts == ()
        return self.state

    async def refresh(self, passwords=None):
        assert passwords is None
        return self.state

    async def reauthenticate(self, ip: str, password: str, **_kwargs):
        assert ip and password
        return self.state

    async def test_read_only_endpoints(self):
        return {"192.168.31.1": {"status": "AUTHENTICATION REQUIRED"}}

    def history_rows(self, *, hours=24):
        assert hours == 24
        return [
            {
                "observed_at": (datetime.now(UTC) - timedelta(minutes=1)).isoformat(),
                "router_ip": "192.168.31.1",
                "metrics": {"ping_ms": 4.2, "memory_usage_percent": 25.0},
            }
        ]

    def diagnostic_details(self):
        return {"routers": {"192.168.31.1": {"authenticated": False}}}

    def export(self, path: Path, format: str = "json") -> None:
        path.write_text(format, encoding="utf-8")

    def close(self) -> None:
        self.closed = True


def test_main_window_starts_and_renders_unavailable_as_na(qtbot, tmp_path):
    service = FakeService()
    store = ThermalExperimentStore(tmp_path / "thermal.db")
    window = MainWindow(service, store)
    qtbot.addWidget(window)
    window.show()

    qtbot.waitUntil(lambda: window.state is not None, timeout=3_000)

    assert window.cards["192.168.31.1"].title.text() == "BE3600"
    assert window.internet_tile.value.text() == "Conectada"
    assert window.router_table.rowCount() == 1
    assert "192.168.31.1 ping" in window.history
    assert "192.168.31.1 ram_usage" in window.history
    assert window.statusBar().currentMessage().startswith("Atualizado às")

    window.test_read_only_endpoints()
    qtbot.waitUntil(
        lambda: "AUTHENTICATION REQUIRED" in window.diagnostics_text.toPlainText(),
        timeout=3_000,
    )

    manual_calls = []
    window.startup = lambda hosts=(): manual_calls.append(hosts)
    window.manual_host_input.setText("192.168.31.238")
    window._startup_manual()
    assert manual_calls == [("192.168.31.238",)]

    window.close()
    assert service.closed


def test_close_cancels_pending_background_startup(qtbot, tmp_path):
    class SlowService(FakeService):
        async def startup(self, manual_hosts=()):
            await asyncio.sleep(5)
            return self.state

    service = SlowService()
    store = ThermalExperimentStore(tmp_path / "slow-thermal.db")
    window = MainWindow(service, store)
    qtbot.addWidget(window)
    window.show()
    qtbot.wait(150)
    window.close()
    assert service.closed
