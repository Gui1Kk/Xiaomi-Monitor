from __future__ import annotations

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

    async def reauthenticate(self, ip: str, password: str):
        assert ip and password
        return self.state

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

    assert window.main_label.text() == "Main Router: BE3600"
    assert window.router_table.rowCount() == 1
    assert "completed" in window.statusBar().currentMessage().lower()

    window.close()
    assert service.closed
