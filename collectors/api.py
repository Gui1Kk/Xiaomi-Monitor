"""Independent read-only API collectors; absent metrics remain ``None``."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from miwifi import MiWifiClient

_MISSING = object()


def extract_metric(payload: Mapping[str, Any], paths: Sequence[str]) -> Any | None:
    """Return the first present value; importantly, zero is a present value."""
    for path in paths:
        current: Any = payload
        for part in path.split("."):
            if not isinstance(current, Mapping) or part not in current:
                current = _MISSING
                break
            current = current[part]
        if current is not _MISSING and current is not None:
            return current
    return None


@dataclass(frozen=True, slots=True)
class ApiCollector:
    name: str
    path: str
    fields: Mapping[str, tuple[str, ...]]
    interval_seconds: float = 5.0

    async def collect(self, client: MiWifiClient) -> tuple[dict[str, Any | None], str | None]:
        try:
            payload = await client.get_json(self.path)
        except Exception as exc:  # noqa: BLE001 - collector isolation boundary
            return ({name: None for name in self.fields}, f"{self.name}: {type(exc).__name__}: {exc}")
        return (
            {name: extract_metric(payload, aliases) for name, aliases in self.fields.items()},
            None,
        )


DEFAULT_COLLECTORS: tuple[ApiCollector, ...] = (
    ApiCollector(
        "system",
        "/api/misystem/status",
        {
            "uptime_s": ("uptime", "system.uptime", "data.uptime"),
            "cpu_load": ("cpu.load", "cpu_load", "data.cpu.load"),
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
        "/api/xqnetwork/topo_graph",
        {
            "mesh_topology": ("topo", "graph", "data"),
            "mesh_nodes": ("mesh_nodes", "nodes", "data.nodes"),
        },
        10.0,
    ),
    ApiCollector(
        "devices",
        "/api/misystem/devicelist",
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
