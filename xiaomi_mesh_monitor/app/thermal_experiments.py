from __future__ import annotations

import json
import sqlite3
from dataclasses import asdict, is_dataclass
from datetime import UTC, datetime
from pathlib import Path
from statistics import fmean
from typing import Any


class ThermalExperimentStore:
    """Store passive A/B observations without generating router load."""

    def __init__(self, path: Path) -> None:
        self.path = path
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
        self._connection.commit()

    def add_state(self, session: str, label: str, state: Any) -> int:
        count = 0
        routers = getattr(state, "routers", ())
        recorded_at = datetime.now(UTC).isoformat()
        for router in routers:
            payload = self._safe_dict(router)
            ip = str(self._pick(payload, "ip", "identity.ip") or "unknown")
            self._connection.execute(
                "INSERT INTO thermal_test_samples(session,label,recorded_at,router_ip,payload) "
                "VALUES(?,?,?,?,?)",
                (session, label, recorded_at, ip, json.dumps(payload, default=str)),
            )
            count += 1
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
            "SELECT router_ip,payload FROM thermal_test_samples WHERE session=?", (session,)
        ).fetchall()
        by_router: dict[str, list[dict[str, Any]]] = {}
        for ip, payload in rows:
            by_router.setdefault(ip, []).append(json.loads(payload))
        return {ip: self._router_summary(items) for ip, items in by_router.items()}

    def _router_summary(self, samples: list[dict[str, Any]]) -> dict[str, Any]:
        paths = {
            "temperature": ("metrics.temperature", "metrics.temperature_c"),
            "cpu_load": ("metrics.cpu_load", "metrics.cpu_load_percent"),
            "cpu_frequency": ("metrics.cpu_frequency", "metrics.cpu_frequency_mhz"),
            "ping": ("metrics.ping", "metrics.ping_ms"),
            "packet_loss": ("metrics.packet_loss", "metrics.packet_loss_percent"),
            "rssi": ("metrics.rssi", "metrics.mesh_rssi"),
        }
        result: dict[str, Any] = {"samples": len(samples)}
        for metric, candidates in paths.items():
            values = [self._pick(item, *candidates) for item in samples]
            numbers = [float(value) for value in values if isinstance(value, (int, float))]
            result[metric] = (
                {"average": fmean(numbers), "minimum": min(numbers), "maximum": max(numbers)}
                if numbers
                else None
            )
        return result

    @staticmethod
    def _safe_dict(value: Any) -> dict[str, Any]:
        if is_dataclass(value):
            return asdict(value)
        if hasattr(value, "model_dump"):
            return value.model_dump()
        if hasattr(value, "__dict__"):
            return {k: v for k, v in vars(value).items() if not k.startswith("_")}
        return {"value": str(value)}

    @staticmethod
    def _pick(data: dict[str, Any], *paths: str) -> Any:
        for path in paths:
            current: Any = data
            for part in path.split("."):
                if not isinstance(current, dict) or part not in current:
                    current = None
                    break
                current = current[part]
            if current is not None:
                return current
        return None

    def close(self) -> None:
        self._connection.close()
