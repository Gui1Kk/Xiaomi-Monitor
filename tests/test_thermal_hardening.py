from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from models import ThermalStatus
from thermal.analyzer import analyze_thermal
from xiaomi_mesh_monitor.app.thermal_experiments import ThermalExperimentStore


def _state(ip: str, metrics: dict[str, object]) -> SimpleNamespace:
    return SimpleNamespace(routers=(SimpleNamespace(ip=ip, metrics=metrics),))


def test_ab_cpu_uses_canonical_percent_and_normalizes_legacy_ratio(tmp_path) -> None:
    path = tmp_path / "thermal.db"
    store = ThermalExperimentStore(path)
    try:
        store.add_state(
            "current",
            "A",
            _state("192.0.2.1", {"cpu_load": 0.5, "cpu_load_percent": 82.0}),
        )
        store.close()

        connection = sqlite3.connect(path)
        connection.execute(
            "INSERT INTO thermal_test_samples(session,label,recorded_at,router_ip,payload) "
            "VALUES(?,?,?,?,?)",
            (
                "legacy",
                "B",
                datetime.now(UTC).isoformat(),
                "192.0.2.1",
                json.dumps({"metrics": {"cpu_load": 0.5}}),
            ),
        )
        connection.commit()
        connection.close()

        store = ThermalExperimentStore(path)
        current = store.compare("current", "missing")["test_a"]["192.0.2.1"]
        legacy = store.compare("legacy", "missing")["test_a"]["192.0.2.1"]

        assert current["cpu_load"]["average"] == 82.0
        assert legacy["cpu_load"]["average"] == 50.0
    finally:
        store.close()


def test_thermal_event_requires_explicit_conservative_evidence(tmp_path) -> None:
    store = ThermalExperimentStore(tmp_path / "thermal.db")
    try:
        store.add_state(
            "benign",
            "A",
            _state("192.0.2.2", {"thermal_log": "thermal sensor sampled normally"}),
        )
        store.add_state(
            "explicit",
            "B",
            _state("192.0.2.2", {"thermal_log": "kernel thermal throttling engaged"}),
        )

        assert store.compare("benign", "missing")["test_a"]["192.0.2.2"][
            "thermal_event_samples"
        ] == 0
        assert store.compare("explicit", "missing")["test_a"]["192.0.2.2"][
            "thermal_event_samples"
        ] == 1
    finally:
        store.close()


def test_store_prunes_expired_and_excess_samples_and_bounds_comparisons(tmp_path) -> None:
    path = tmp_path / "thermal.db"
    store = ThermalExperimentStore(
        path,
        retention_days=1,
        max_samples_per_session=2,
        max_samples_total=3,
        max_compare_samples=2,
    )
    try:
        store.close()
        connection = sqlite3.connect(path)
        connection.execute(
            "INSERT INTO thermal_test_samples(session,label,recorded_at,router_ip,payload) "
            "VALUES(?,?,?,?,?)",
            (
                "expired",
                "A",
                (datetime.now(UTC) - timedelta(days=2)).isoformat(),
                "192.0.2.3",
                json.dumps({"metrics": {"ping_ms": 999.0}}),
            ),
        )
        connection.commit()
        connection.close()

        store = ThermalExperimentStore(
            path,
            retention_days=1,
            max_samples_per_session=2,
            max_samples_total=3,
            max_compare_samples=2,
        )
        for _ in range(3):
            store.add_state("a", "A", _state("192.0.2.3", {"ping_ms": 1.0}))
        for _ in range(2):
            store.add_state("b", "B", _state("192.0.2.3", {"ping_ms": 2.0}))

        counts = dict(
            store._connection.execute(
                "SELECT session, COUNT(*) FROM thermal_test_samples GROUP BY session"
            ).fetchall()
        )
        assert "expired" not in counts
        assert counts == {"a": 1, "b": 2}
        assert store.compare("b", "missing")["test_a"]["192.0.2.3"]["samples"] == 2
    finally:
        store.close()


@pytest.mark.parametrize("invalid", [float("nan"), float("inf"), float("-inf")])
def test_thermal_analyzer_never_confirms_from_non_finite_values(invalid: float) -> None:
    assessment = analyze_thermal(
        {
            "temperature_c": invalid,
            "thermal_trip_points_c": [80.0],
            "cpu_load_percent": 80.0,
            "cpu_frequency_hz": 700.0,
            "cpu_max_frequency_hz": 1400.0,
            "cooling_states": [1],
        }
    )

    assert assessment.status is not ThermalStatus.CONFIRMED
    assert assessment.temperature_c is None


def test_thermal_analyzer_requires_matched_zone_temperature_and_trip() -> None:
    assessment = analyze_thermal(
        {
            "temperature_c": 79.0,
            "thermal_trip_points_c": [80.0, 110.0],
            "thermal_zones": (
                {"name": "cpu", "temperature_c": 60.0, "thermal_trip_points_c": [80.0]},
                {"name": "radio", "temperature_c": 79.0, "thermal_trip_points_c": [110.0]},
            ),
            "cpu_load_percent": 80.0,
            "cpu_frequency_hz": 700.0,
            "cpu_max_frequency_hz": 1400.0,
            "cooling_states": [1],
        }
    )

    assert assessment.status is not ThermalStatus.CONFIRMED
    assert assessment.temperature_c == 60.0
    assert assessment.trip_point_c == 80.0


def test_thermal_analyzer_confirms_from_a_matched_zone_pair() -> None:
    assessment = analyze_thermal(
        {
            "thermal_zones": (
                {"name": "cpu", "temperature_c": 78.0, "thermal_trip_points_c": [80.0]},
                {"name": "radio", "temperature_c": 65.0, "thermal_trip_points_c": [110.0]},
            ),
            "cpu_load_percent": 80.0,
            "cpu_frequency_hz": 700.0,
            "cpu_max_frequency_hz": 1400.0,
            "cooling_states": [1],
        }
    )

    assert assessment.status is ThermalStatus.CONFIRMED
