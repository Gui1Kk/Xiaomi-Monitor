"""Independent read-only API collectors; absent metrics remain ``None``."""

from __future__ import annotations

import asyncio
import logging
import math
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from miwifi import MiWifiClient

_MISSING = object()
logger = logging.getLogger("xiaomi_mesh_monitor.api")


def _extract_metric_with_path(
    payload: Mapping[str, Any], paths: Sequence[str]
) -> tuple[Any | None, str | None]:
    for path in paths:
        current: Any = payload
        for part in path.split("."):
            if not isinstance(current, Mapping) or part not in current:
                current = _MISSING
                break
            current = current[part]
        if current is not _MISSING and current is not None:
            return current, path
    return None, None


def extract_metric(payload: Mapping[str, Any], paths: Sequence[str]) -> Any | None:
    """Return the first present value; importantly, zero is a present value."""
    value, _path = _extract_metric_with_path(payload, paths)
    return value


def normalize_cpu_load_percent(value: Any, *, unit: str = "auto") -> float | None:
    """Normalize a CPU load ratio/percentage to the canonical 0..100 unit."""
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(number) or number < 0:
        return None
    if unit not in {"auto", "percent"}:
        raise ValueError(f"unsupported CPU load unit: {unit}")
    percent = number * 100 if unit == "auto" and number <= 1 else number
    return percent if percent <= 100 else None


@dataclass(frozen=True, slots=True)
class CollectorEndpoint:
    path: str
    authenticated: bool = True


EndpointSpec = str | CollectorEndpoint


@dataclass(frozen=True, slots=True)
class ApiCollector:
    name: str
    path: EndpointSpec | tuple[EndpointSpec, ...]
    fields: Mapping[str, tuple[str, ...]]
    interval_seconds: float = 5.0

    @property
    def paths(self) -> tuple[str, ...]:
        return tuple(endpoint.path for endpoint in self.endpoints)

    @property
    def endpoints(self) -> tuple[CollectorEndpoint, ...]:
        configured = self.path if isinstance(self.path, tuple) else (self.path,)
        return tuple(
            item if isinstance(item, CollectorEndpoint) else CollectorEndpoint(item)
            for item in configured
        )

    async def collect(self, client: MiWifiClient) -> tuple[dict[str, Any | None], str | None]:
        failures: list[str] = []
        payload: Mapping[str, Any] | None = None
        selected_path: str | None = None
        for endpoint in self.endpoints:
            path = endpoint.path
            try:
                if endpoint.authenticated:
                    payload = await client.get_json(path)
                else:
                    payload = await client.get_json(path, authenticated=False)
                selected_path = path
                break
            except Exception as exc:  # noqa: BLE001 - collector isolation boundary
                logger.warning(
                    "collector=%s path=%s failed=%s", self.name, path, type(exc).__name__
                )
                failures.append(f"{path}: {type(exc).__name__}: {exc}")
        if payload is None:
            return ({name: None for name in self.fields}, f"{self.name}: {' | '.join(failures)}")
        logger.info("collector=%s path=%s completed", self.name, selected_path)
        values: dict[str, Any | None] = {}
        for name, aliases in self.fields.items():
            value, source_path = _extract_metric_with_path(payload, aliases)
            if name == "cpu_load_percent":
                unit = "percent" if source_path and "percent" in source_path.casefold() else "auto"
                value = normalize_cpu_load_percent(value, unit=unit)
            values[name] = value
        return values, None


DEFAULT_COLLECTORS: tuple[ApiCollector, ...] = (
    ApiCollector(
        "system",
        ("/api/misystem/status", "/api/xqsystem/status"),
        {
            "uptime_s": ("uptime", "system.uptime", "data.uptime"),
            "cpu_load_percent": (
                "cpu_load_percent",
                "cpu.load",
                "cpu_load",
                "data.cpu.load",
            ),
            "cpu_frequency_hz": ("cpu.frequency", "cpu.freq", "data.cpu.frequency"),
            "memory_total_bytes": ("memory.total", "mem.total", "data.memory.total"),
            "memory_used_bytes": ("memory.used", "mem.used", "data.memory.used"),
            "memory_usage_percent": ("memory.usage", "mem.usage", "data.memory.usage"),
            "temperature_c": ("temperature", "thermal.temperature", "data.temperature"),
        },
        5.0,
    ),
    ApiCollector(
        "wan",
        "/api/xqnetwork/wan_info",
        {
            "wan_status": ("status", "wan.status", "data.status"),
            "wan_ip": ("ip", "wan.ip", "data.ip"),
            "wan_rx_bps": ("download", "rx_bps", "data.download"),
            "wan_tx_bps": ("upload", "tx_bps", "data.upload"),
            "wan_rx_bytes": ("download_total", "rx_bytes", "data.download_total"),
            "wan_tx_bytes": ("upload_total", "tx_bytes", "data.upload_total"),
        },
        5.0,
    ),
    # wifi_detail_all is deliberately not a default: some firmware responses
    # include Wi-Fi credentials. It may only be inspected through an explicit,
    # user-approved diagnostic path that never persists the raw response.
    ApiCollector(
        "mesh",
        (
            "/api/xqnetwork/topo_graph",
            "/api/misystem/topo_graph",
            CollectorEndpoint(
                "/cgi-bin/luci/api/misystem/topo_graph",
                authenticated=False,
            ),
        ),
        {
            "mesh_topology": ("topo", "graph", "data"),
            "mesh_nodes": ("mesh_nodes", "nodes", "data.nodes"),
        },
        10.0,
    ),
    ApiCollector(
        "devices",
        ("/api/misystem/devicelist", "/api/xqsystem/device_list"),
        {"devices": ("list", "devices", "data.list")},
        30.0,
    ),
)


async def collect_all(
    client: MiWifiClient,
    collectors: tuple[ApiCollector, ...] = DEFAULT_COLLECTORS,
    *,
    last_run: dict[str, float] | None = None,
    now: float | None = None,
) -> tuple[dict[str, Any | None], tuple[str, ...]]:
    observed = time.monotonic() if now is None else now
    schedule = last_run if last_run is not None else {}
    due = tuple(
        collector
        for collector in collectors
        if collector.name not in schedule
        or observed - schedule[collector.name] >= collector.interval_seconds
    )
    results = await asyncio.gather(*(collector.collect(client) for collector in due))
    metrics: dict[str, Any | None] = {}
    errors: list[str] = []
    for collector, (values, error) in zip(due, results, strict=True):
        # A failed endpoint is also rate-limited so an offline/unsupported API
        # cannot be hammered on every UI refresh.
        schedule[collector.name] = observed
        metrics.update(values)
        if error:
            errors.append(error)
    return metrics, tuple(errors)
