"""Shared, UI-agnostic domain models for Xiaomi Mesh Monitor."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any


class RouterRole(StrEnum):
    MAIN = "MAIN"
    NODE = "NODE"
    UNKNOWN = "UNKNOWN"


class PortStatus(StrEnum):
    OPEN = "OPEN"
    CLOSED = "CLOSED"
    UNKNOWN = "FILTERED/UNKNOWN"


class ThermalStatus(StrEnum):
    NORMAL = "NORMAL"
    HOT = "HOT"
    POSSIBLE_THROTTLING = "POSSIBLE THROTTLING"
    CONFIRMED = "THERMAL THROTTLING CONFIRMED"
    UNKNOWN = "UNKNOWN / INSUFFICIENT DATA"


@dataclass(frozen=True, slots=True)
class Neighbor:
    ip: str
    mac: str | None = None
    state: str | None = None
    interface: str | None = None


@dataclass(frozen=True, slots=True)
class NetworkContext:
    adapter_name: str | None = None
    ipv4: str | None = None
    local_mac: str | None = None
    prefix_length: int | None = None
    subnet: str | None = None
    gateway: str | None = None
    dns: tuple[str, ...] = ()
    neighbors: tuple[Neighbor, ...] = ()
    routes: tuple[Mapping[str, Any], ...] = ()
    gateway_metrics: Mapping[str, Any | None] = field(default_factory=dict)
    internet_probe_host: str | None = None
    internet_metrics: Mapping[str, Any | None] = field(default_factory=dict)
    errors: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class ThermalAssessment:
    status: ThermalStatus = ThermalStatus.UNKNOWN
    reasons: tuple[str, ...] = ()
    temperature_c: float | None = None
    trip_point_c: float | None = None
    frequency_ratio: float | None = None


@dataclass(frozen=True, slots=True)
class RouterSnapshot:
    ip: str
    mac: str | None = None
    model: str | None = None
    hardware: str | None = None
    firmware: str | None = None
    display_name: str | None = None
    role: RouterRole = RouterRole.UNKNOWN
    role_evidence: tuple[str, ...] = ()
    discovery_sources: tuple[str, ...] = ()
    api_paths: tuple[str, ...] = ()
    ports: Mapping[int, PortStatus] = field(default_factory=dict)
    metrics: Mapping[str, Any | None] = field(default_factory=dict)
    raw_info: Mapping[str, Any] = field(default_factory=dict, repr=False)
    thermal: ThermalAssessment = field(default_factory=ThermalAssessment)
    online: bool = False
    authenticated: bool = False
    last_seen: datetime | None = None
    errors: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class MonitorState:
    network: NetworkContext
    routers: tuple[RouterSnapshot, ...] = ()
    updated_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    diagnostics: tuple[str, ...] = ()
