from dataclasses import dataclass

from xiaomi_mesh_monitor.app.thermal_experiments import ThermalExperimentStore


@dataclass
class Metrics:
    temperature_c: float | None
    ping_ms: float | None
    jitter_ms: float | None = None
    wan_rx_bps: float | None = None
    wan_tx_bps: float | None = None
    mesh_link_rate: float | None = None
    thermal_log: str | None = None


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
        store.add_state(
            "b",
            "B",
            State(
                (
                    Router(
                        Identity("192.0.2.1"),
                        Metrics(
                            60.0,
                            4.0,
                            jitter_ms=1.0,
                            wan_rx_bps=100.0,
                            wan_tx_bps=20.0,
                            mesh_link_rate=1200.0,
                            thermal_log="thermal event",
                        ),
                    ),
                )
            ),
        )
        result = store.compare("a", "b")
        assert result["test_a"]["192.0.2.1"]["temperature"] is None
        assert result["test_b"]["192.0.2.1"]["temperature"]["average"] == 60.0
        assert result["test_b"]["192.0.2.1"]["jitter"]["average"] == 1.0
        assert result["test_b"]["192.0.2.1"]["wan_rx"]["average"] == 100.0
        assert result["test_b"]["192.0.2.1"]["mesh_link_rate"]["average"] == 1200.0
        assert result["test_b"]["192.0.2.1"]["thermal_event_samples"] == 0
    finally:
        store.close()
