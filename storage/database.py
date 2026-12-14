"""Bounded SQLite history and credential-safe exports."""

from __future__ import annotations

import csv
import json
import math
import re
import sqlite3
import threading
from collections.abc import Mapping
from dataclasses import asdict, is_dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

_SENSITIVE_KEY = re.compile(
    r"password|passwd|(?:^|_)pwd(?:$|_)|wifipwd|passphrase|psk|credential|stok|token|cookie|sysauth|nonce|encrypt_?key|challenge|secret|authorization|private.?key",
    re.IGNORECASE,
)
_STOK_IN_TEXT = re.compile(r"(?i)([;/?&]stok=|\bstok=)[^/;?&\s\"'<>}]+")
_SYSAUTH_IN_TEXT = re.compile(r"(?i)(\bsysauth=)[^;?\s\"'<>}]+")
_AUTH_HEADER_IN_TEXT = re.compile(r"(?i)(authorization\s*:\s*bearer\s+)\S+")
_COOKIE_HEADER_IN_TEXT = re.compile(r"(?i)(cookie\s*:\s*)[^\r\n]+")
_KV_SECRET_IN_TEXT = re.compile(r"(?i)(\b(?:password|passwd|pwd|token)\s*[:=]\s*)[^\s;,&\"']+")


def _csv_safe(value: Any) -> Any:
    if isinstance(value, str) and value[:1] in {"=", "+", "-", "@", "\t", "\r"}:
        return "'" + value
    return value

# History feeds time-series charts and exports. Raw endpoint responses (topology,
# clients, SSH logs, and similar structures) belong only in the current in-memory
# state; repeating them in every sample makes the short history grow without bound.
_HISTORY_METRIC_NAMES = (
    "uptime_s",
    "cpu_load",
    "cpu_load_percent",
    "cpu_frequency_hz",
    "cpu_frequency",
    "cpu_frequency_mhz",
    "cpu_max_frequency_hz",
    "memory_total_bytes",
    "memory_used_bytes",
    "memory_usage_percent",
    "ram_usage_percent",
    "temperature",
    "temperature_c",
    "wan_rx_bps",
    "wan_tx_bps",
    "wan_rx_bytes",
    "wan_tx_bytes",
    "mesh_link_rate",
    "link_rate",
    "rssi",
    "mesh_rssi",
    "ping",
    "ping_ms",
    "packet_loss",
    "packet_loss_percent",
    "jitter_ms",
    "http_response_ms",
    "http_status",
    "ssh_available",
)
_MAX_HISTORY_METRICS_BYTES = 4_096
_MAX_SCALAR_JSON_BYTES = 64
_MISSING = object()


def _bounded_time_series_metrics(metrics: Mapping[str, Any]) -> dict[str, Any]:
    """Project arbitrary collector output into a small scalar-only history row."""
    result: dict[str, Any] = {}
    for name in _HISTORY_METRIC_NAMES:
        value = metrics.get(name, _MISSING)
        if value is _MISSING:
            continue
        if value is not None and not isinstance(value, (bool, int, float)):
            continue
        if isinstance(value, float) and not math.isfinite(value):
            continue
        try:
            encoded_value = json.dumps(value, allow_nan=False, separators=(",", ":"))
        except (TypeError, ValueError):
            continue
        if len(encoded_value.encode("utf-8")) > _MAX_SCALAR_JSON_BYTES:
            continue
        candidate = {**result, name: value}
        encoded_candidate = json.dumps(candidate, allow_nan=False, separators=(",", ":"))
        if len(encoded_candidate.encode("utf-8")) <= _MAX_HISTORY_METRICS_BYTES:
            result = candidate
    return result


def sanitize(value: Any) -> Any:
    """Recursively remove credential material before persistence or export."""
    if is_dataclass(value):
        value = asdict(value)
    if isinstance(value, Mapping):
        return {
            str(key): "[REDACTED]" if _SENSITIVE_KEY.search(str(key)) else sanitize(child)
            for key, child in value.items()
        }
    if isinstance(value, (list, tuple)):
        return [sanitize(child) for child in value]
    if isinstance(value, str):
        redacted = _STOK_IN_TEXT.sub(r"\1[REDACTED]", value)
        redacted = _SYSAUTH_IN_TEXT.sub(r"\1[REDACTED]", redacted)
        redacted = _AUTH_HEADER_IN_TEXT.sub(r"\1[REDACTED]", redacted)
        redacted = _COOKIE_HEADER_IN_TEXT.sub(r"\1[REDACTED]", redacted)
        return _KV_SECRET_IN_TEXT.sub(r"\1[REDACTED]", redacted)
    if isinstance(value, datetime):
        return value.astimezone(UTC).isoformat()
    if hasattr(value, "value") and isinstance(value.value, str):
        return value.value
    return value


class HistoryStore:
    def __init__(self, path: str | Path, *, retention_hours: int = 24 * 7) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.retention_hours = max(1, retention_hours)
        # The Qt facade constructs the service on the GUI thread and serializes
        # calls on one worker thread. SQLite therefore needs cross-thread access;
        # the lock also keeps the class safe if close/export race in the future.
        self._lock = threading.RLock()
        self._connection = self._open_connection()

    def _open_connection(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path, check_same_thread=False)
        try:
            self._init_schema(connection)
            return connection
        except sqlite3.DatabaseError:
            connection.close()
            if self.path.exists():
                backup = self.path.with_name(
                    f"{self.path.name}.corrupt.{datetime.now(UTC):%Y%m%d%H%M%S}"
                )
                self.path.replace(backup)
            recreated = sqlite3.connect(self.path, check_same_thread=False)
            self._init_schema(recreated)
            return recreated

    @staticmethod
    def _init_schema(connection: sqlite3.Connection) -> None:
        connection.execute("PRAGMA busy_timeout=5000")
        connection.execute("PRAGMA journal_mode=WAL")
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS snapshots (
                id INTEGER PRIMARY KEY,
                observed_at TEXT NOT NULL,
                router_ip TEXT NOT NULL,
                role TEXT NOT NULL,
                online INTEGER NOT NULL,
                metrics_json TEXT NOT NULL,
                thermal_status TEXT NOT NULL,
                errors_json TEXT NOT NULL
            )
            """
        )
        connection.execute(
            "CREATE INDEX IF NOT EXISTS idx_snapshots_time_ip ON snapshots(observed_at, router_ip)"
        )
        connection.commit()

    def record_snapshot(self, snapshot: Any, *, observed_at: datetime | None = None) -> None:
        observed = (observed_at or datetime.now(UTC)).astimezone(UTC).isoformat()
        safe_metrics = _bounded_time_series_metrics(snapshot.metrics)
        safe_errors = sanitize(list(snapshot.errors))
        with self._lock:
            self._connection.execute(
                "INSERT INTO snapshots(observed_at,router_ip,role,online,metrics_json,thermal_status,errors_json) "
                "VALUES(?,?,?,?,?,?,?)",
                (
                    observed,
                    snapshot.ip,
                    snapshot.role.value,
                    int(snapshot.online),
                    json.dumps(safe_metrics, ensure_ascii=False, separators=(",", ":")),
                    snapshot.thermal.status.value,
                    json.dumps(safe_errors, ensure_ascii=False, separators=(",", ":")),
                ),
            )
            self._connection.commit()
            self.prune()

    def prune(self, *, now: datetime | None = None) -> int:
        reference = (now or datetime.now(UTC)).astimezone(UTC)
        cutoff = (reference - timedelta(hours=self.retention_hours)).isoformat()
        with self._lock:
            cursor = self._connection.execute("DELETE FROM snapshots WHERE observed_at < ?", (cutoff,))
            self._connection.commit()
            return cursor.rowcount

    def rows(self, *, since: datetime | None = None) -> list[dict[str, Any]]:
        query = (
            "SELECT observed_at,router_ip,role,online,metrics_json,thermal_status,errors_json "
            "FROM snapshots"
        )
        parameters: tuple[Any, ...] = ()
        if since:
            query += " WHERE observed_at >= ?"
            parameters = (since.astimezone(UTC).isoformat(),)
        query += " ORDER BY observed_at, router_ip"
        with self._lock:
            selected = list(self._connection.execute(query, parameters))
        return [
            {
                "observed_at": observed,
                "router_ip": ip,
                "role": role,
                "online": bool(online),
                "metrics": json.loads(metrics),
                "thermal_status": thermal,
                "errors": json.loads(errors),
            }
            for observed, ip, role, online, metrics, thermal, errors in selected
        ]

    def export(self, path: str | Path, *, format: str = "json") -> Path:
        destination = Path(path)
        destination.parent.mkdir(parents=True, exist_ok=True)
        rows = sanitize(self.rows())
        normalized = format.lower()
        if normalized == "json":
            destination.write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")
        elif normalized == "txt":
            lines = [json.dumps(row, ensure_ascii=False, sort_keys=True) for row in rows]
            destination.write_text("\n".join(lines), encoding="utf-8")
        elif normalized == "csv":
            metric_names = sorted(
                {str(name) for row in rows for name in (row.get("metrics") or {})}
            )
            columns = [
                "observed_at",
                "router_ip",
                "role",
                "online",
                "thermal_status",
                "errors",
                *metric_names,
            ]
            with destination.open("w", encoding="utf-8-sig", newline="") as handle:
                writer = csv.DictWriter(handle, fieldnames=columns, extrasaction="ignore")
                writer.writeheader()
                for row in rows:
                    flat = {key: _csv_safe(row.get(key)) for key in columns[:5]}
                    flat["errors"] = _csv_safe(json.dumps(row.get("errors") or [], ensure_ascii=False))
                    for name in metric_names:
                        value = row.get("metrics", {}).get(name)
                        cell = json.dumps(value, ensure_ascii=False) if isinstance(value, (dict, list)) else value
                        flat[name] = _csv_safe(cell)
                    writer.writerow(flat)
        else:
            raise ValueError("format must be one of: json, csv, txt")
        return destination

    def close(self) -> None:
        with self._lock:
            self._connection.close()
