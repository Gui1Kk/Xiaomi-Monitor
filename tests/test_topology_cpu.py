from __future__ import annotations

import asyncio
from types import SimpleNamespace

from collectors.api import DEFAULT_COLLECTORS
from discovery.routers import classify_router
from models import RouterRole
from ssh.collector import normalize_ssh_metrics
from thermal.analyzer import analyze_thermal
from xiaomi_mesh_monitor.ui import main_window as main_window_module
from xiaomi_mesh_monitor.ui.main_window import MainWindow


def test_topology_classifies_only_the_current_router_record() -> None:
    topology = {
        "routers": [
            {"routerId": "controller-1", "mac": "AA:BB:CC:DD:EE:01", "role": "root"},
            {
                "routerId": "node-1",
                "mac": "AA:BB:CC:DD:EE:02",
                "role": "node",
                "parentId": "controller-1",
            },
        ]
    }

    role, evidence = classify_router(
        {"routerId": "controller-1", "mac": "aa-bb-cc-dd-ee-01"}, topology
    )

    assert role is RouterRole.MAIN
    assert any("root" in item for item in evidence)


def test_topology_accepts_explicit_controller_flag_on_own_device_record() -> None:
    topology = {
        "devices": [
            {"deviceId": "main-device", "controller": True},
            {"deviceId": "node-device", "parentId": "main-device"},
        ]
    }

    role, _evidence = classify_router({"deviceId": "main-device"}, topology)

    assert role is RouterRole.MAIN


def test_topology_uses_parent_only_when_it_belongs_to_current_device() -> None:
    topology = {
        "devices": [
            {"deviceId": "main-device", "role": "controller"},
            {"deviceId": "node-device", "parentId": "main-device"},
        ]
    }

    node_role, _evidence = classify_router({"deviceId": "node-device"}, topology)
    unmatched_role, _evidence = classify_router({"deviceId": "unknown-device"}, topology)

    assert node_role is RouterRole.NODE
    assert unmatched_role is RouterRole.UNKNOWN


def test_api_cpu_load_is_normalized_to_canonical_percent() -> None:
    class Client:
        async def get_json(self, _path: str):
            return {"cpu": {"load": 0.82}}

    system = next(collector for collector in DEFAULT_COLLECTORS if collector.name == "system")

    metrics, error = asyncio.run(system.collect(Client()))

    assert error is None
    assert metrics["cpu_load_percent"] == 82.0
    assert "cpu_load" not in metrics


def test_ssh_cpu_load_is_normalized_to_canonical_percent() -> None:
    metrics = normalize_ssh_metrics(
        {
            "cpuinfo": "processor : 0\nprocessor : 1\n",
            "loadavg": "1.00 0.80 0.60 1/100 42",
        }
    )

    assert metrics["cpu_load_percent"] == 50.0


def test_thermal_analyzer_uses_canonical_cpu_percent() -> None:
    assessment = analyze_thermal(
        {
            "temperature_c": 78,
            "thermal_trip_points_c": [80],
            "cpu_load_percent": 75,
            "cpu_frequency_hz": 700,
            "cpu_max_frequency_hz": 1400,
            "cooling_states": [1],
        }
    )

    assert assessment.status.value == "THERMAL THROTTLING CONFIRMED"


def test_history_records_cpu_load_in_percent_even_for_legacy_snapshots() -> None:
    class Recorder:
        def __init__(self) -> None:
            self.samples: list[tuple[str, float]] = []

        def _append_history(self, name: str, _timestamp: float, value: float) -> None:
            self.samples.append((name, value))

    recorder = Recorder()

    MainWindow._record_history(  # type: ignore[arg-type]
        recorder,
        {"ip": "192.168.31.1", "metrics": {"cpu_load": 0.5}},
    )

    assert ("192.168.31.1 cpu_load", 50.0) in recorder.samples


def test_ram_alert_uses_canonical_memory_usage_percent() -> None:
    class Enabled:
        @staticmethod
        def isChecked() -> bool:
            return True

    class Threshold:
        @staticmethod
        def value() -> float:
            return 90.0

    class Status:
        message = ""

        def showMessage(self, message: str) -> None:
            self.message = message

    class Window:
        def __init__(self) -> None:
            self.status = Status()
            self.alerts_enabled = Enabled()
            self.alert_controls = {
                key: Threshold()
                for key in (
                    "temperature_warning",
                    "temperature_critical",
                    "cpu_load",
                    "ram_usage",
                    "packet_loss",
                    "mesh_rssi",
                )
            }

        def statusBar(self) -> Status:
            return self.status

    window = Window()

    MainWindow._evaluate_alerts(  # type: ignore[arg-type]
        window,
        [{"ip": "192.168.31.1", "metrics": {"memory_usage_percent": 95.0}}],
    )

    assert "ram_usage=95.0" in window.status.message


def test_ssh_prompts_keep_window_busy_until_collection_is_submitted(monkeypatch) -> None:
    observed_busy: list[bool] = []
    submitted: list[str] = []

    class Bridge:
        def submit(self, operation: str, _function) -> None:
            observed_busy.append(window.busy)
            submitted.append(operation)

    class Window:
        def __init__(self) -> None:
            self.busy = True
            self.pending_ssh_ip = "192.168.31.1"
            self.bridge = Bridge()
            self.service = SimpleNamespace(collect_ssh=lambda *_args: None)

        def _set_busy(self, busy: bool, _message: str) -> None:
            self.busy = busy

    window = Window()

    def question(*_args, **_kwargs):
        observed_busy.append(window.busy)
        return main_window_module.QMessageBox.StandardButton.Yes

    credentials = iter((("root", True), ("secret", True)))

    def get_text(*_args, **_kwargs):
        observed_busy.append(window.busy)
        return next(credentials)

    monkeypatch.setattr(main_window_module.QMessageBox, "question", question)
    monkeypatch.setattr(main_window_module.QInputDialog, "getText", get_text)

    MainWindow._operation_complete(  # type: ignore[arg-type]
        window, "ssh_fingerprint", "SHA256:test"
    )

    assert observed_busy == [True, True, True, True]
    assert submitted == ["ssh_collect"]
    assert window.busy is True


def test_authenticate_does_not_prompt_while_an_operation_is_busy(monkeypatch) -> None:
    class Window:
        busy = True

    def unexpected_prompt(*_args, **_kwargs):
        raise AssertionError("authentication prompt must not open while busy")

    monkeypatch.setattr(main_window_module.QInputDialog, "getText", unexpected_prompt)

    MainWindow.authenticate(Window(), "192.168.31.1")  # type: ignore[arg-type]


def test_mesh_legacy_fallback_is_explicitly_unauthenticated() -> None:
    fallback = "/cgi-bin/luci/api/misystem/topo_graph"

    class Client:
        def __init__(self) -> None:
            self.calls: list[tuple[str, bool]] = []

        async def get_json(self, path: str, *, authenticated: bool = True):
            self.calls.append((path, authenticated))
            if path != fallback:
                raise RuntimeError("unsupported firmware variant")
            return {"topo": {"routers": []}}

    client = Client()
    mesh = next(collector for collector in DEFAULT_COLLECTORS if collector.name == "mesh")

    _metrics, error = asyncio.run(mesh.collect(client))

    assert error is None
    assert client.calls[-1] == (fallback, False)


def test_sensitive_wifi_endpoint_check_flattens_all_collector_paths() -> None:
    all_paths = {path for collector in DEFAULT_COLLECTORS for path in collector.paths}

    assert all(isinstance(path, str) for path in all_paths)
    assert "/api/xqnetwork/wifi_detail_all" not in all_paths
