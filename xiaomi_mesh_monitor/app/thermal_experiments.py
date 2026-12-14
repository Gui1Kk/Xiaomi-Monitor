from __future__ import annotations

import json
import math
import sqlite3
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from pathlib import Path
from statistics import fmean
from typing import Any

_EXPERIMENT_METRIC_NAMES = (
    "temperature",
    "temperature_c",
    "cpu_load",
    "cpu_load_percent",
    "cpu_frequency_hz",
    "cpu_frequency",
    "cpu_frequency_mhz",
    "ping",
    "ping_ms",
    "jitter_ms",
    "packet_loss",
    "packet_loss_percent",
    "rssi",
    "mesh_rssi",
    "wan_rx_bps",
    "wan_tx_bps",
    "mesh_link_rate",
    "link_rate",
)
_THERMAL_STATUSES = {
    "NORMAL",
    "HOT",
    "POSSIBLE THROTTLING",
    "THERMAL THROTTLING CONFIRMED",
    "UNKNOWN / INSUFFICIENT DATA",
}
_MAX_SCALAR_JSON_BYTES = 64
_MAX_EXPERIMENT_PAYLOAD_BYTES = 4_096
_DEFAULT_RETENTION_DAYS = 30
_DEFAULT_MAX_SAMPLES_PER_SESSION = 1_000
_DEFAULT_MAX_SAMPLES_TOTAL = 10_000
_MISSING = object()
_EXPLICIT_THERMAL_TERMS = (
    "thrott",
    "overheat",
    "thermal limit",
    "critical temperature",
)


class ThermalExperimentStore:
    """Store passive A/B observations without generating router load."""

    def __init__(
        self,
        path: Path,
        *,
        retention_days: int = _DEFAULT_RETENTION_DAYS,
        max_samples_per_session: int = _DEFAULT_MAX_SAMPLES_PER_SESSION,
        max_samples_total: int = _DEFAULT_MAX_SAMPLES_TOTAL,
        max_compare_samples: int | None = None,
    ) -> None:
        if retention_days < 1:
            raise ValueError("retention_days must be at least one day")
        if max_samples_per_session < 1 or max_samples_total < 1:
            raise ValueError("sample limits must be positive")
        compare_limit = max_samples_per_session if max_compare_samples is None else max_compare_samples
        if compare_limit < 1:
            raise ValueError("max_compare_samples must be positive")
        self.path = path
        self._retention_days = retention_days
        self._max_samples_per_session = max_samples_per_session
        self._max_samples_total = max_samples_total
        self._max_compare_samples = min(compare_limit, max_samples_per_session)
        self._connection = sqlite3.connect(path)
        self._connection.execute(
            """
            CREATE TABLE IF NOT EXISTS thermal_test_samples (
                id INTEGER PRIMARY KEY,
                session TEXT NOT NULL,
                label TEXT NOT NULL,
                recorded_at TEXT NOT NULL,
                router_ip TEXT NOT NULL,
                payload TEXT NOT NULL
            )
            """
        )
        self._connection.execute(
            "CREATE INDEX IF NOT EXISTS idx_thermal_samples_session_recorded "
            "ON thermal_test_samples(session, recorded_at DESC, id DESC)"
        )
        self._prune(datetime.now(UTC))
        self._connection.commit()

    def add_state(self, session: str, label: str, state: Any) -> int:
        count = 0
        routers = getattr(state, "routers", ())
        recorded_at = datetime.now(UTC).isoformat()
        for router in routers:
            ip = str(self._pick(router, "ip", "identity.ip") or "unknown")
            payload = self._comparison_payload(router)
            self._connection.execute(
                "INSERT INTO thermal_test_samples(session,label,recorded_at,router_ip,payload) "
                "VALUES(?,?,?,?,?)",
                (
                    session,
                    label,
                    recorded_at,
                    ip,
                    json.dumps(payload, allow_nan=False, separators=(",", ":")),
                ),
            )
            count += 1
        self._prune(datetime.now(UTC))
        self._connection.commit()
        return count

    def compare(self, session_a: str, session_b: str) -> dict[str, Any]:
        return {
            "test_a": self._summarize(session_a),
            "test_b": self._summarize(session_b),
            "note": "Observational comparison only; no synthetic load was generated.",
        }

    def _summarize(self, session: str) -> dict[str, Any]:
        rows = self._connection.execute(
            "SELECT router_ip,payload FROM thermal_test_samples WHERE session=? "
            "ORDER BY recorded_at DESC, id DESC LIMIT ?",
            (session, self._max_compare_samples),
        ).fetchall()
        by_router: dict[str, list[dict[str, Any]]] = {}
        for ip, payload in rows:
            by_router.setdefault(ip, []).append(json.loads(payload))
        return {ip: self._router_summary(items) for ip, items in by_router.items()}

    def _router_summary(self, samples: list[dict[str, Any]]) -> dict[str, Any]:
        paths = {
            "temperature": ("metrics.temperature", "metrics.temperature_c"),
            "cpu_frequency": (
                "metrics.cpu_frequency_hz",
                "metrics.cpu_frequency",
                "metrics.cpu_frequency_mhz",
            ),
            "ping": ("metrics.ping", "metrics.ping_ms"),
            "jitter": ("metrics.jitter_ms",),
            "packet_loss": ("metrics.packet_loss", "metrics.packet_loss_percent"),
            "rssi": ("metrics.rssi", "metrics.mesh_rssi"),
            "wan_rx": ("metrics.wan_rx_bps",),
            "wan_tx": ("metrics.wan_tx_bps",),
            "mesh_link_rate": ("metrics.mesh_link_rate", "metrics.link_rate"),
        }
        result: dict[str, Any] = {"samples": len(samples)}
        for metric, candidates in paths.items():
            values = [self._pick(item, *candidates) for item in samples]
            numbers = [number for value in values if (number := self._finite_number(value)) is not None]
            result[metric] = (
                {"average": fmean(numbers), "minimum": min(numbers), "maximum": max(numbers)}
                if numbers
                else None
            )
        cpu_loads = [self._cpu_load_percent(item) for item in samples]
        cpu_numbers = [value for value in cpu_loads if value is not None]
        result["cpu_load"] = (
            {"average": fmean(cpu_numbers), "minimum": min(cpu_numbers), "maximum": max(cpu_numbers)}
            if cpu_numbers
            else None
        )
        result["thermal_event_samples"] = sum(self._thermal_event(item) for item in samples)
        result["thermal_statuses"] = sorted(
            {
                str(value)
                for item in samples
                if (value := self._pick(item, "thermal.status", "thermal_status")) is not None
            }
        )
        return result

    @classmethod
    def _comparison_payload(cls, router: Any) -> dict[str, Any]:
        metrics = cls._pick(router, "metrics")
        selected: dict[str, Any] = {}
        for name in _EXPERIMENT_METRIC_NAMES:
            if name in {"cpu_load", "cpu_load_percent"}:
                continue
            value = cls._member(metrics, name)
            if value is _MISSING:
                continue
            if value is not None and not isinstance(value, (int, float)):
                continue
            if isinstance(value, float) and not math.isfinite(value):
                continue
            try:
                encoded = json.dumps(value, allow_nan=False, separators=(",", ":"))
            except (TypeError, ValueError):
                continue
            if len(encoded.encode("utf-8")) <= _MAX_SCALAR_JSON_BYTES:
                selected[name] = value

        cpu_load_percent = cls._normalize_cpu_load_percent(
            cls._member(metrics, "cpu_load_percent")
        )
        if cpu_load_percent is None:
            cpu_load_percent = cls._normalize_cpu_load_percent(cls._member(metrics, "cpu_load"))
        if cpu_load_percent is not None:
            selected["cpu_load_percent"] = cpu_load_percent

        thermal_log = cls._member(metrics, "thermal_log")
        thermal_events = cls._member(metrics, "thermal_events")
        selected["thermal_event"] = cls._has_explicit_thermal_event(
            thermal_log
        ) or cls._event_flag(thermal_events)
        status = cls._pick(router, "thermal.status", "thermal_status")
        if hasattr(status, "value"):
            status = status.value
        safe_status = str(status) if status in _THERMAL_STATUSES else None
        payload = {"metrics": selected, "thermal_status": safe_status}
        encoded_payload = json.dumps(payload, allow_nan=False, separators=(",", ":"))
        if len(encoded_payload.encode("utf-8")) > _MAX_EXPERIMENT_PAYLOAD_BYTES:
            raise ValueError("thermal experiment payload exceeds safe storage bound")
        return payload

    def _prune(self, now: datetime) -> None:
        cutoff = (now - timedelta(days=self._retention_days)).isoformat()
        self._connection.execute(
            "DELETE FROM thermal_test_samples WHERE julianday(recorded_at) < julianday(?)",
            (cutoff,),
        )
        sessions = self._connection.execute(
            "SELECT DISTINCT session FROM thermal_test_samples"
        ).fetchall()
        for (session,) in sessions:
            self._connection.execute(
                "DELETE FROM thermal_test_samples WHERE id IN ("
                "SELECT id FROM thermal_test_samples WHERE session=? "
                "ORDER BY recorded_at DESC, id DESC LIMIT -1 OFFSET ?"
                ")",
                (session, self._max_samples_per_session),
            )
        self._connection.execute(
            "DELETE FROM thermal_test_samples WHERE id IN ("
            "SELECT id FROM thermal_test_samples ORDER BY recorded_at DESC, id DESC LIMIT -1 OFFSET ?"
            ")",
            (self._max_samples_total,),
        )

    @classmethod
    def _cpu_load_percent(cls, sample: Any) -> float | None:
        canonical = cls._pick(sample, "metrics.cpu_load_percent")
        normalized = cls._normalize_cpu_load_percent(canonical)
        if normalized is not None:
            return normalized
        return cls._normalize_cpu_load_percent(cls._pick(sample, "metrics.cpu_load"))

    @staticmethod
    def _normalize_cpu_load_percent(value: Any) -> float | None:
        number = ThermalExperimentStore._finite_number(value)
        if number is None or number < 0:
            return None
        percent = number * 100 if number <= 1 else number
        return percent if percent <= 100 else None

    @staticmethod
    def _finite_number(value: Any) -> float | None:
        if isinstance(value, bool):
            return None
        try:
            number = float(value)
        except (TypeError, ValueError, OverflowError):
            return None
        return number if math.isfinite(number) else None

    @classmethod
    def _thermal_event(cls, sample: Any) -> bool:
        explicit = cls._pick(sample, "metrics.thermal_event")
        if cls._event_flag(explicit):
            return True
        return cls._has_explicit_thermal_event(cls._pick(sample, "metrics.thermal_log")) or cls._event_flag(
            cls._pick(sample, "metrics.thermal_events")
        )

    @staticmethod
    def _has_explicit_thermal_event(value: Any) -> bool:
        return isinstance(value, str) and any(term in value.lower() for term in _EXPLICIT_THERMAL_TERMS)

    @staticmethod
    def _event_flag(value: Any) -> bool:
        return isinstance(value, bool) and value

    @staticmethod
    def _member(value: Any, name: str) -> Any:
        if isinstance(value, Mapping):
            return value.get(name, _MISSING)
        return getattr(value, name, _MISSING)

    @classmethod
    def _pick(cls, data: Any, *paths: str) -> Any:
        for path in paths:
            current: Any = data
            for part in path.split("."):
                current = cls._member(current, part)
                if current is _MISSING:
                    current = None
                    break
            if current is not None:
                return current
        return None

    def close(self) -> None:
        self._connection.close()
