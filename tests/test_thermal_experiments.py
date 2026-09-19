from dataclasses import dataclass

from xiaomi_mesh_monitor.app.thermal_experiments import ThermalExperimentStore


@dataclass
class Metrics:
    temperature_c: float | None
    ping_ms: float | None


@dataclass
class Identity:
    ip: str


@dataclass
class Router:
    identity: Identity
    metrics: Metrics


@dataclass
class State:
    routers: tuple[Router, ...]


def test_thermal_ab_preserves_unavailable_and_compares_numbers(tmp_path):
    store = ThermalExperimentStore(tmp_path / "ab.db")
    try:
        store.add_state("a", "A", State((Router(Identity("192.0.2.1"), Metrics(None, 5.0)),)))
        store.add_state("b", "B", State((Router(Identity("192.0.2.1"), Metrics(60.0, 4.0)),)))
        result = store.compare("a", "b")
        assert result["test_a"]["192.0.2.1"]["temperature"] is None
        assert result["test_b"]["192.0.2.1"]["temperature"]["average"] == 60.0
    finally:
        store.close()
