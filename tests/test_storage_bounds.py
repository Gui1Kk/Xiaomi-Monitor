from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

from models import RouterRole, RouterSnapshot, ThermalAssessment, ThermalStatus
from storage import HistoryStore
from xiaomi_mesh_monitor.app.thermal_experiments import ThermalExperimentStore


def test_history_persists_only_bounded_scalar_time_series_metrics(tmp_path: Path) -> None:
    store = HistoryStore(tmp_path / "history.db")
    snapshot = RouterSnapshot(
        ip="192.0.2.1",
        role=RouterRole.MAIN,
        online=True,
        metrics={
            "cpu_load": 0.5,
            "temperature_c": 65.0,
            "memory_usage_percent": None,
            "ping_ms": 4.2,
            "mesh_topology": {"nodes": [{"password": "do-not-store"}] * 2_000},
            "devices": [{"name": "client", "token": "do-not-store"}] * 2_000,
            "thermal_log": "secret thermal output\n" * 20_000,
            "storage_df": "/dev/root 100%\n" * 20_000,
            "cpu_frequency_hz": {"raw": "not-a-scalar"},
            "stok": "do-not-store",
        },
    )
    try:
        store.record_snapshot(snapshot)
        raw_json = sqlite3.connect(store.path).execute(
            "SELECT metrics_json FROM snapshots"
        ).fetchone()[0]
        persisted = json.loads(raw_json)

        assert persisted == {
            "cpu_load": 0.5,
            "memory_usage_percent": None,
            "temperature_c": 65.0,
            "ping_ms": 4.2,
        }
        assert len(raw_json.encode("utf-8")) <= 4_096
        assert store.rows()[0]["metrics"] == persisted
    finally:
        store.close()


def test_thermal_ab_persists_only_sanitized_comparison_fields(tmp_path: Path) -> None:
    store = ThermalExperimentStore(tmp_path / "thermal.db")
    snapshot = RouterSnapshot(
        ip="192.0.2.2",
        role=RouterRole.NODE,
        metrics={
            "temperature_c": 72.0,
            "cpu_load": 0.75,
            "thermal_log": "thermal throttling token=do-not-store",
            "mesh_topology": {"password": "do-not-store"},
            "devices": [{"cookie": "do-not-store"}],
            "storage_df": "/dev/root secret-volume",
        },
        raw_info={"stok": "do-not-store", "payload": "do-not-store"},
        thermal=ThermalAssessment(status=ThermalStatus.POSSIBLE_THROTTLING),
    )
    try:
        assert store.add_state("session-a", "A", SimpleNamespace(routers=(snapshot,))) == 1
        router_ip, raw_payload = sqlite3.connect(store.path).execute(
            "SELECT router_ip,payload FROM thermal_test_samples"
        ).fetchone()
        payload = json.loads(raw_payload)

        assert router_ip == "192.0.2.2"
        assert payload == {
            "metrics": {
                "temperature_c": 72.0,
                "cpu_load_percent": 75.0,
                "thermal_event": True,
            },
            "thermal_status": "POSSIBLE THROTTLING",
        }
        assert len(raw_payload.encode("utf-8")) <= 4_096
        assert store.compare("session-a", "missing")["test_a"]["192.0.2.2"][
            "thermal_event_samples"
        ] == 1
    finally:
        store.close()


def test_existing_history_database_remains_readable(tmp_path: Path) -> None:
    path = tmp_path / "existing-history.db"
    seed = HistoryStore(path)
    seed.close()
    connection = sqlite3.connect(path)
    connection.execute(
        "INSERT INTO snapshots(observed_at,router_ip,role,online,metrics_json,"
        "thermal_status,errors_json) VALUES(?,?,?,?,?,?,?)",
        (
            datetime.now(UTC).isoformat(),
            "192.0.2.10",
            "MAIN",
            1,
            '{"cpu_load":0.25,"legacy_metric":"preserved"}',
            "NORMAL",
            "[]",
        ),
    )
    connection.commit()
    connection.close()

    store = HistoryStore(path)
    try:
        assert store.rows()[0]["metrics"] == {
            "cpu_load": 0.25,
            "legacy_metric": "preserved",
        }
    finally:
        store.close()


def test_existing_thermal_samples_remain_comparable(tmp_path: Path) -> None:
    path = tmp_path / "existing-thermal.db"
    seed = ThermalExperimentStore(path)
    seed.close()
    connection = sqlite3.connect(path)
    connection.execute(
        "INSERT INTO thermal_test_samples(session,label,recorded_at,router_ip,payload) "
        "VALUES(?,?,?,?,?)",
        (
            "legacy",
            "A",
            datetime.now(UTC).isoformat(),
            "192.0.2.20",
            json.dumps(
                {
                    "metrics": {
                        "temperature_c": 61.0,
                        "thermal_log": "old kernel thermal throttling representation",
                    },
                    "thermal": {"status": "HOT"},
                }
            ),
        ),
    )
    connection.commit()
    connection.close()

    store = ThermalExperimentStore(path)
    try:
        summary = store.compare("legacy", "missing")["test_a"]["192.0.2.20"]
        assert summary["temperature"]["average"] == 61.0
        assert summary["thermal_event_samples"] == 1
        assert summary["thermal_statuses"] == ["HOT"]
    finally:
        store.close()
