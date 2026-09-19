"""Stable orchestration facade consumed by the desktop UI."""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from collectors import ExternalMetricsCollector, collect_all
from discovery import (
    RouterDiscovery,
    classify_router,
    discover_network,
    discover_routers,
    probe_ports,
)
from miwifi import MiWifiClient
from models import MonitorState, NetworkContext, RouterSnapshot
from storage import HistoryStore
from thermal import analyze_thermal


def _deep_value(data: Mapping[str, Any], *keys: str) -> Any | None:
    wanted = {key.lower() for key in keys}
    stack: list[Any] = [data]
    while stack:
        current = stack.pop()
        if isinstance(current, Mapping):
            for key, value in current.items():
                if str(key).lower() in wanted and value not in (None, ""):
                    return value
                if isinstance(value, (Mapping, list)):
                    stack.append(value)
        elif isinstance(current, list):
            stack.extend(current)
    return None


def extract_identity(info: Mapping[str, Any]) -> dict[str, str | None]:
    """Normalize both legacy scalar and newer nested hardware shapes."""
    root: Mapping[str, Any] = info
    if isinstance(info.get("data"), Mapping):
        root = info["data"]
    hardware_value = root.get("hardware")
    hardware_object = hardware_value if isinstance(hardware_value, Mapping) else {}
    model = root.get("model") or hardware_object.get("model") or hardware_object.get("product")
    hardware = (
        hardware_value
        if hardware_value is not None and not isinstance(hardware_value, Mapping)
        else hardware_object.get("revision")
        or hardware_object.get("hardwareRevision")
        or hardware_object.get("platform")
        or hardware_object.get("model")
    )
    firmware = (
        root.get("romversion")
        or root.get("version")
        or hardware_object.get("romVersion")
        or hardware_object.get("romversion")
        or hardware_object.get("version")
    )
    display_name = root.get("displayName") or root.get("routername") or root.get("name")
    return {
        "model": _string(model),
        "hardware": _string(hardware),
        "firmware": _string(firmware),
        "display_name": _string(display_name),
    }


class MonitorService:
    """Coordinates discovery and collection without any UI dependency.

    Passwords and stok values exist only in this process and are cleared by
    :meth:`close`; neither is passed to SQLite or exports.
    """

    def __init__(
        self,
        db_path: str | Path = Path("data") / "history.sqlite3",
        *,
        discovery_timeout: float = 1.2,
        request_timeout: float = 3.0,
        retention_hours: int = 24 * 7,
    ) -> None:
        self.discovery_timeout = discovery_timeout
        self.request_timeout = request_timeout
        self.store = HistoryStore(db_path, retention_hours=retention_hours)
        self.state = MonitorState(network=NetworkContext())
        self._discoveries: dict[str, RouterDiscovery] = {}
        self._clients: dict[str, MiWifiClient] = {}
        self._passwords: dict[str, str] = {}
        self._collector_last_run: dict[str, dict[str, float]] = {}
        self._external = ExternalMetricsCollector(timeout=request_timeout)

    async def startup(self, manual_hosts: tuple[str, ...] = ()) -> MonitorState:
        network = await asyncio.to_thread(discover_network)
        discoveries = await discover_routers(
            network, timeout=self.discovery_timeout, manual_hosts=manual_hosts
        )
        self._discoveries = {item.ip: item for item in discoveries}
        snapshots = await asyncio.gather(*(self._initial_snapshot(item, network) for item in discoveries))
        diagnostics = list(network.errors)
        if not discoveries:
            diagnostics.append("No Xiaomi router answered either init_info path")
        self.state = MonitorState(network=network, routers=tuple(snapshots), diagnostics=tuple(diagnostics))
        for snapshot in snapshots:
            self.store.record_snapshot(snapshot, observed_at=self.state.updated_at)
        return self.state

    async def _initial_snapshot(
        self, discovery: RouterDiscovery, network: NetworkContext
    ) -> RouterSnapshot:
        ports, external = await asyncio.gather(
            probe_ports(discovery.ip, timeout=self.discovery_timeout),
            self._external.collect(discovery.ip),
        )
        mac = next((neighbor.mac for neighbor in network.neighbors if neighbor.ip == discovery.ip), None)
        info = discovery.info
        identity = extract_identity(info)
        snapshot = RouterSnapshot(
            ip=discovery.ip,
            mac=mac,
            model=identity["model"],
            hardware=identity["hardware"],
            firmware=identity["firmware"],
            display_name=identity["display_name"],
            role=discovery.role,
            role_evidence=discovery.role_evidence,
            discovery_sources=(discovery.source,),
            api_paths=discovery.working_paths,
            ports=ports,
            metrics=external,
            raw_info=info,
            thermal=analyze_thermal(external),
            online=bool(external.get("available")),
            last_seen=datetime.now(UTC) if external.get("available") else None,
            errors=discovery.errors,
        )
        return snapshot

    def _password_provider(self, ip: str):
        def provide() -> str:
            if ip not in self._passwords:
                raise RuntimeError("password is no longer available in memory")
            return self._passwords[ip]

        return provide

    async def reauthenticate(self, ip: str, password: str) -> None:
        discovery = self._discoveries.get(ip)
        if discovery is None:
            raise KeyError(f"unknown router: {ip}")
        self._passwords[ip] = password
        client = self._clients.get(ip)
        if client is None:
            client = MiWifiClient(
                f"{discovery.scheme}://{ip}",
                discovery.info,
                password_provider=self._password_provider(ip),
                timeout=self.request_timeout,
            )
            self._clients[ip] = client
        await client.authenticate(password)

    async def refresh(self, passwords: Mapping[str, str] | None = None) -> MonitorState:
        for ip, password in (passwords or {}).items():
            if ip in self._discoveries:
                await self.reauthenticate(ip, password)
        refreshed = await asyncio.gather(*(self._refresh_one(item) for item in self.state.routers))
        self.state = MonitorState(
            network=self.state.network,
            routers=tuple(refreshed),
            diagnostics=self.state.diagnostics,
        )
        for snapshot in refreshed:
            self.store.record_snapshot(snapshot, observed_at=self.state.updated_at)
        return self.state

    async def _refresh_one(self, previous: RouterSnapshot) -> RouterSnapshot:
        external = await self._external.collect(previous.ip)
        metrics: dict[str, Any | None] = dict(previous.metrics)
        metrics.update(external)
        errors: list[str] = []
        client = self._clients.get(previous.ip)
        if client and client.authenticated:
            api_metrics, api_errors = await collect_all(
                client, last_run=self._collector_last_run.setdefault(previous.ip, {})
            )
            metrics.update(api_metrics)
            errors.extend(api_errors)
        topology = metrics.get("mesh_topology")
        discovery = self._discoveries[previous.ip]
        role, evidence = classify_router(
            discovery.info, topology if isinstance(topology, Mapping) else None
        )
        online = bool(external.get("available"))
        return replace(
            previous,
            role=role,
            role_evidence=evidence,
            metrics=metrics,
            thermal=analyze_thermal(metrics),
            online=online,
            last_seen=datetime.now(UTC) if online else previous.last_seen,
            errors=tuple(errors),
        )

    def export(self, path: str | Path, *, format: str = "json") -> Path:
        return self.store.export(path, format=format)

    async def close(self) -> None:
        await asyncio.gather(*(client.close() for client in self._clients.values()))
        self._clients.clear()
        self._passwords.clear()
        self._collector_last_run.clear()
        self.store.close()


def _string(value: Any | None) -> str | None:
    return str(value) if value is not None else None
