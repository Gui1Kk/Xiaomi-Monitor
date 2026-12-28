"""Independent read-only API collectors; absent metrics remain ``None``."""

from __future__ import annotations

import asyncio
import logging
import math
import re
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from miwifi import MiWifiClient

_MISSING = object()
logger = logging.getLogger("xiaomi_mesh_monitor.api")

_FREQ_RE = re.compile(r"^\s*([0-9]+(?:\.[0-9]+)?)\s*(ghz|mhz|khz|hz)?\s*$", re.IGNORECASE)
_BYTES_RE = re.compile(r"^\s*([0-9]+(?:\.[0-9]+)?)\s*(tb|gb|mb|kb|b)?\s*$", re.IGNORECASE)


def _extract_metric_with_path(
    payload: Mapping[str, Any], paths: Sequence[str]
) -> tuple[Any | None, str | None]:
    for path in paths:
        current: Any = payload
        for part in path.split("."):
            if isinstance(current, Mapping):
                if part not in current:
                    current = _MISSING
                    break
                current = current[part]
            elif isinstance(current, list) and part.isdigit() and part.isascii():
                index = int(part)
                if 0 <= index < len(current):
                    current = current[index]
                else:
                    current = _MISSING
                    break
            else:
                current = _MISSING
                break
        if current is not _MISSING and current is not None:
            return current, path
    return None, None


def extract_metric(payload: Mapping[str, Any], paths: Sequence[str]) -> Any | None:
    """Return the first present value; importantly, zero is a present value."""
    value, _path = _extract_metric_with_path(payload, paths)
    return value


def _parse_number(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, str):
        value = value.strip()
        if not value:
            return None
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if math.isfinite(number) else None


def _parse_int(value: Any) -> int | None:
    number = _parse_number(value)
    if number is None or number < 0 or not number.is_integer():
        return None
    return int(number)


def normalize_percentage(value: Any, *, unit: str = "auto") -> float | None:
    """Normalize a ratio (0..1) or percentage (0..100) to canonical 0..100."""
    if unit not in {"auto", "percent"}:
        raise ValueError(f"unsupported percentage unit: {unit}")
    if isinstance(value, str):
        value = value.strip().rstrip("%").strip()
    number = _parse_number(value)
    if number is None or number < 0:
        return None
    percent = number * 100 if unit == "auto" and number <= 1 else number
    return percent if percent <= 100 else None


def normalize_cpu_load_percent(value: Any, *, unit: str = "auto") -> float | None:
    """Normalize a CPU load ratio/percentage to the canonical 0..100 unit."""
    return normalize_percentage(value, unit=unit)


def parse_frequency_hz(value: Any) -> float | None:
    """Parse numeric Hz or suffixed frequency strings ('1.1GHz', '1100MHz') to Hz."""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        number = _parse_number(value)
        return number if number is not None and number >= 0 else None
    if not isinstance(value, str):
        return None
    match = _FREQ_RE.fullmatch(value)
    if not match:
        return None
    number = float(match.group(1))
    if not math.isfinite(number) or number < 0:
        return None
    unit = (match.group(2) or "hz").lower()
    multipliers = {
        "ghz": 1_000_000_000.0,
        "mhz": 1_000_000.0,
        "khz": 1_000.0,
        "hz": 1.0,
    }
    hertz = number * multipliers[unit]
    return hertz if math.isfinite(hertz) else None


def parse_bytes(value: Any) -> int | None:
    """Parse numeric bytes or suffixed binary size strings ('256MB') to bytes."""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        number = _parse_number(value)
        return int(number) if number is not None and number >= 0 else None
    if not isinstance(value, str):
        return None
    match = _BYTES_RE.fullmatch(value)
    if not match:
        return None
    number = float(match.group(1))
    if not math.isfinite(number) or number < 0:
        return None
    unit = (match.group(2) or "b").lower()
    multipliers = {
        "tb": 1024**4,
        "gb": 1024**3,
        "mb": 1024**2,
        "kb": 1024,
        "b": 1,
    }
    size = number * multipliers[unit]
    return int(size) if math.isfinite(size) else None


def _normalize_api_temperature_c(value: Any) -> float | None:
    # Xiaomi 1.0.87 returns temperature: 0 on models without an API-exposed sensor.
    number = _parse_number(value)
    if number is None or number <= 0 or number > 150:
        return None
    return number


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
            elif name == "memory_usage_percent":
                unit = "percent" if source_path and "percent" in source_path.casefold() else "auto"
                value = normalize_percentage(value, unit=unit)
            elif name == "cpu_frequency_hz":
                value = parse_frequency_hz(value)
            elif name in {"memory_total_bytes", "memory_used_bytes"}:
                value = parse_bytes(value)
            elif name in {
                "uptime_s",
                "wan_uptime_s",
                "wan_rx_bps",
                "wan_tx_bps",
                "wan_rx_bytes",
                "wan_tx_bytes",
            }:
                value = _parse_number(value)
            elif name in {"cpu_cores", "online_clients"}:
                value = _parse_int(value)
            elif name == "temperature_c":
                value = _normalize_api_temperature_c(value)
            values[name] = value
        return values, None


DEFAULT_COLLECTORS: tuple[ApiCollector, ...] = (
    ApiCollector(
        "system",
        ("/api/misystem/status", "/api/xqsystem/status"),
        {
            "uptime_s": ("upTime", "uptime", "system.uptime", "data.upTime", "data.uptime"),
            "cpu_load_percent": (
                "cpu_load_percent",
                "cpu.load",
                "cpu_load",
                "data.cpu.load",
            ),
            "cpu_frequency_hz": (
                "cpu.frequency",
                "cpu.freq",
                "cpu.hz",
                "data.cpu.frequency",
                "data.cpu.hz",
            ),
            "cpu_cores": ("cpu.core", "cpu.cores", "data.cpu.core"),
            "memory_total_bytes": (
                "memory.total",
                "mem.total",
                "data.memory.total",
                "data.mem.total",
            ),
            "memory_used_bytes": (
                "memory.used",
                "mem.used",
                "data.memory.used",
                "data.mem.used",
            ),
            "memory_usage_percent": (
                "memory_usage_percent",
                "memory.usage",
                "mem.usage",
                "data.memory.usage",
                "data.mem.usage",
            ),
            "temperature_c": ("temperature", "thermal.temperature", "data.temperature"),
            "wan_rx_bps": ("wan.downspeed", "wan.rx_bps", "data.wan.downspeed"),
            "wan_tx_bps": ("wan.upspeed", "wan.tx_bps", "data.wan.upspeed"),
            "wan_rx_bytes": (
                "wan.download",
                "wan.download_total",
                "wan.rx_bytes",
                "data.wan.download",
            ),
            "wan_tx_bytes": (
                "wan.upload",
                "wan.upload_total",
                "wan.tx_bytes",
                "data.wan.upload",
            ),
            "online_clients": ("count.online", "data.count.online"),
        },
        5.0,
    ),
    ApiCollector(
        "wan",
        "/api/xqnetwork/wan_info",
        {
            "wan_status": ("info.status", "info.link", "status", "wan.status", "data.status"),
            "wan_ip": ("info.ipv4.0.ip", "ip", "wan.ip", "data.ip"),
            "wan_rx_bps": ("download", "rx_bps", "info.downspeed", "data.download"),
            "wan_tx_bps": ("upload", "tx_bps", "info.upspeed", "data.upload"),
            "wan_rx_bytes": (
                "download_total",
                "rx_bytes",
                "info.download",
                "data.download_total",
            ),
            "wan_tx_bytes": (
                "upload_total",
                "tx_bytes",
                "info.upload",
                "data.upload_total",
            ),
            "wan_uptime_s": ("info.uptime", "wan.uptime", "data.uptime"),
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
        for key, value in values.items():
            if value is not None or key not in metrics:
                metrics[key] = value
        if error:
            errors.append(error)
    return metrics, tuple(errors)
