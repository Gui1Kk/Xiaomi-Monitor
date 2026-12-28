"""Stable orchestration facade consumed by the desktop UI."""

from __future__ import annotations

import asyncio
import csv
import json
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx

from collectors import ExternalMetricsCollector, collect_all
from collectors.api import DEFAULT_COLLECTORS, extract_metric
from discovery import (
    RouterDiscovery,
    classify_router,
    discover_network,
    discover_routers,
    extract_mesh_node_metrics,
    probe_ports,
    probe_topo_graph,
    read_neighbors,
    topology_candidate_hosts,
)
from miwifi import MiWifiClient
from models import MonitorState, NetworkContext, PortStatus, RouterRole, RouterSnapshot
from ssh import (
    SshCollector,
    SshCredentials,
    fetch_host_fingerprint,
    normalize_ssh_metrics,
)
from storage import HistoryStore, sanitize
from storage.database import _csv_safe
from thermal import analyze_thermal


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
    display_name = root.get("routername") or root.get("displayName") or root.get("name")
    return {
        "model": _string(model),
        "hardware": _string(hardware),
        "firmware": _string(firmware),
        "display_name": _string(display_name),
    }


class RouterIdentityChanged(RuntimeError):
    """Another device answers at this address; no password may be sent to it."""


class MonitorService:
    """Coordinates discovery and collection without any UI dependency.

    Passwords and stok values exist only in this process and are cleared by
    :meth:`close`; neither is passed to SQLite or exports.
    """

    SSH_METRIC_TTL_SECONDS = 30.0
    TOPOLOGY_TTL_SECONDS = 30.0
    CANDIDATE_RETRY_SECONDS = 60.0

    def __init__(
        self,
        db_path: str | Path = Path("data") / "history.sqlite3",
        *,
        discovery_timeout: float = 1.2,
        request_timeout: float = 3.0,
        retention_hours: int = 24 * 7,
        internet_probe_host: str = "1.1.1.1",
    ) -> None:
        self.discovery_timeout = discovery_timeout
        self.request_timeout = request_timeout
        self.internet_probe_host = internet_probe_host
        self.store = HistoryStore(db_path, retention_hours=retention_hours)
        self.state = MonitorState(network=NetworkContext())
        self._discoveries: dict[str, RouterDiscovery] = {}
        self._clients: dict[str, MiWifiClient] = {}
        self._passwords: dict[str, str] = {}
        self._session_macs: dict[str, str | None] = {}
        self._reauthentication_locks: dict[str, asyncio.Lock] = {}
        self._collector_last_run: dict[str, dict[str, float]] = {}
        self._collector_errors: dict[str, dict[str, str]] = {}
        self._active_ssh: set[SshCollector] = set()
        self._ssh_observations: dict[str, tuple[float, dict[str, Any | None]]] = {}
        self._ssh_errors: dict[str, tuple[str, ...]] = {}
        self._topology_metrics: dict[str, dict[str, Any]] = {}
        self._candidate_failures: dict[str, float] = {}
        # Called with a partial state as soon as routers are identified.
        self.on_progress: Callable[[MonitorState], None] | None = None
        self._closing = False
        self._external = ExternalMetricsCollector(timeout=request_timeout)

    async def _collect_gateway_metrics(
        self, network: NetworkContext, *, quick: bool = False
    ) -> dict[str, Any | None]:
        if not network.gateway:
            return {}
        try:
            return await self._external.collect(network.gateway, quick=quick)
        except ValueError:
            return {}

    async def _probe_public_topologies(
        self, discoveries: Sequence[RouterDiscovery]
    ) -> dict[str, dict[str, Any]]:
        if not discoveries:
            return {}
        async with httpx.AsyncClient(verify=False, trust_env=False) as client:
            results = await asyncio.gather(
                *(
                    probe_topo_graph(
                        item.ip,
                        item.scheme,
                        client=client,
                        timeout=self.discovery_timeout,
                    )
                    for item in discoveries
                ),
                return_exceptions=True,
            )
        topologies: dict[str, dict[str, Any]] = {}
        for item, result in zip(discoveries, results, strict=True):
            if isinstance(result, dict) and result:
                topologies[item.ip] = result
        return topologies

    @staticmethod
    def _select_shared_topology(
        snapshots: Sequence[RouterSnapshot],
    ) -> Mapping[str, Any] | None:
        container_keys = ("leafs", "routers", "nodes", "mesh_nodes", "devices")
        fallback: Mapping[str, Any] | None = None
        for snapshot in snapshots:
            topology = snapshot.metrics.get("mesh_topology")
            if not isinstance(topology, Mapping) or not topology:
                continue
            if fallback is None:
                fallback = topology
            for key in container_keys:
                child = topology.get(key)
                if isinstance(child, list) and child:
                    return topology
        return fallback

    def _reconcile_mesh_topology(
        self, snapshots: list[RouterSnapshot]
    ) -> list[RouterSnapshot]:
        shared_topology = self._select_shared_topology(snapshots)
        reconciled: list[RouterSnapshot] = []
        for snapshot in snapshots:
            discovery = self._discoveries.get(snapshot.ip)
            if discovery is None:
                reconciled.append(snapshot)
                continue
            own_topology = (
                snapshot.metrics.get("mesh_topology")
                if isinstance(snapshot.metrics.get("mesh_topology"), Mapping)
                else None
            )
            role, evidence = classify_router(
                discovery.info,
                shared_topology,
                self_ip=snapshot.ip,
            )
            if (
                role is RouterRole.UNKNOWN
                and own_topology is not None
                and own_topology is not shared_topology
            ):
                role, evidence = classify_router(
                    discovery.info,
                    own_topology,
                    self_ip=snapshot.ip,
                )
            merged_metrics = dict(snapshot.metrics)
            # Values this method filled in last time are not collector data: drop
            # them so the current topology decides instead of the first one seen.
            for key, value in self._topology_metrics.get(snapshot.ip, {}).items():
                if merged_metrics.get(key) == value:
                    merged_metrics[key] = None
            mesh_metrics = extract_mesh_node_metrics(shared_topology, snapshot.ip)
            if own_topology is not None and own_topology is not shared_topology:
                for key, value in extract_mesh_node_metrics(
                    own_topology, snapshot.ip
                ).items():
                    mesh_metrics.setdefault(key, value)
            filled = {
                key: value
                for key, value in mesh_metrics.items()
                if merged_metrics.get(key) is None
            }
            merged_metrics.update(filled)
            self._topology_metrics[snapshot.ip] = filled
            reconciled.append(
                replace(
                    snapshot,
                    role=role,
                    role_evidence=evidence,
                    metrics=merged_metrics,
                )
            )
        return reconciled

    async def startup(self, manual_hosts: tuple[str, ...] = ()) -> MonitorState:
        network = await asyncio.to_thread(discover_network)
        discoveries, gateway_metrics, internet = await asyncio.gather(
            discover_routers(network, timeout=self.discovery_timeout, manual_hosts=manual_hosts),
            self._collect_gateway_metrics(network, quick=True),
            self._external.collect(self.internet_probe_host, quick=True),
        )
        network = replace(
            network,
            gateway_metrics=gateway_metrics,
            internet_probe_host=self.internet_probe_host,
            internet_metrics=internet,
        )
        public_topos = await self._probe_public_topologies(discoveries)
        known_ips = {item.ip for item in discoveries}
        topo_candidates: set[str] = set()
        for topo in public_topos.values():
            topo_candidates.update(topology_candidate_hosts(topo, network))
        extra_hosts = tuple(sorted(topo_candidates.difference(known_ips)))
        if extra_hosts:
            expanded = await discover_routers(
                network,
                timeout=self.discovery_timeout,
                manual_hosts=extra_hosts,
                only_manual=True,
            )
            new_discoveries = tuple(
                item for item in expanded if item.ip not in known_ips
            )
            if new_discoveries:
                discoveries = (*discoveries, *new_discoveries)
                public_topos.update(
                    await self._probe_public_topologies(new_discoveries)
                )
        known_macs = {neighbor.ip for neighbor in network.neighbors}
        if any(item.ip not in known_macs for item in discoveries):
            # The probes above filled ARP entries that were cold at first read.
            fresh = await asyncio.to_thread(read_neighbors)
            network = replace(
                network,
                neighbors=(
                    *network.neighbors,
                    *(item for item in fresh if item.ip not in known_macs),
                ),
            )
        self._candidate_failures.clear()
        self._topology_metrics.clear()
        await self._reconcile_router_sessions(
            discoveries, {item.ip: item.mac for item in network.neighbors}
        )
        self._discoveries = {item.ip: item for item in discoveries}
        if self.on_progress is not None and discoveries:
            partial = [
                self._identity_snapshot(
                    item,
                    network,
                    {"mesh_topology": public_topos[item.ip]} if item.ip in public_topos else {},
                )
                for item in discoveries
            ]
            self.on_progress(
                MonitorState(
                    network=network, routers=tuple(self._reconcile_mesh_topology(partial))
                )
            )
        snapshots = list(
            await asyncio.gather(
                *(self._initial_snapshot(item, network) for item in discoveries)
            )
        )
        snapshots = [
            replace(
                snapshot,
                metrics={**snapshot.metrics, "mesh_topology": public_topos[snapshot.ip]},
            )
            if snapshot.ip in public_topos and "mesh_topology" not in snapshot.metrics
            else snapshot
            for snapshot in snapshots
        ]
        snapshots = self._reconcile_mesh_topology(snapshots)
        diagnostics = list(network.errors)
        if not discoveries:
            diagnostics.append("No Xiaomi router answered either init_info path")
        self.state = MonitorState(network=network, routers=tuple(snapshots), diagnostics=tuple(diagnostics))
        for snapshot in snapshots:
            self.store.record_snapshot(snapshot, observed_at=self.state.updated_at)
        return self.state

    async def _reconcile_router_sessions(
        self,
        discoveries: tuple[RouterDiscovery, ...],
        macs: Mapping[str, str | None] | None = None,
    ) -> None:
        current = {item.ip: item for item in discoveries}
        session_ips = set(self._clients) | set(self._passwords) | set(self._collector_last_run)
        stale_ips: set[str] = set()
        for ip in session_ips:
            previous = self._discoveries.get(ip)
            discovered = current.get(ip)
            if discovered is None or previous is None:
                stale_ips.add(ip)
                continue
            expected_base_url = f"{discovered.scheme}://{ip}".rstrip("/")
            client = self._clients.get(ip)
            client_base_url = getattr(client, "base_url", expected_base_url)
            client_init_info = getattr(client, "init_info", discovered.info)
            if (
                previous.scheme != discovered.scheme
                or previous.info != discovered.info
                or client_base_url != expected_base_url
                or client_init_info != discovered.info
                or (
                    macs is not None
                    and self._session_macs.get(ip) is not None
                    and macs.get(ip) != self._session_macs[ip]
                )
            ):
                stale_ips.add(ip)

        await asyncio.gather(
            *(self._clients[ip].close() for ip in stale_ips if ip in self._clients),
            return_exceptions=True,
        )
        for ip in stale_ips:
            self._clients.pop(ip, None)
            self._passwords.pop(ip, None)
            self._session_macs.pop(ip, None)
            self._collector_last_run.pop(ip, None)
            self._collector_errors.pop(ip, None)
            self._reauthentication_locks.pop(ip, None)
            self._ssh_observations.pop(ip, None)
            self._ssh_errors.pop(ip, None)

    async def _initial_snapshot(
        self,
        discovery: RouterDiscovery,
        network: NetworkContext,
    ) -> RouterSnapshot:
        ports, external = await asyncio.gather(
            probe_ports(discovery.ip, timeout=max(self.discovery_timeout, 2.5)),
            self._first_metrics(discovery.ip, network),
        )
        return replace(
            self._identity_snapshot(discovery, network, dict(external)),
            ports=ports,
            online=bool(external.get("available")),
            last_seen=datetime.now(UTC) if external.get("available") else None,
        )

    async def _first_metrics(self, ip: str, network: NetworkContext) -> dict[str, Any | None]:
        if ip == network.gateway and network.gateway_metrics:
            return network.gateway_metrics
        return await self._external.collect(ip, quick=True)

    def _identity_snapshot(
        self,
        discovery: RouterDiscovery,
        network: NetworkContext,
        metrics: dict[str, Any | None],
    ) -> RouterSnapshot:
        """Everything known from discovery alone; the router just answered, so it is online."""
        mac = next((neighbor.mac for neighbor in network.neighbors if neighbor.ip == discovery.ip), None)
        info = discovery.info
        identity = extract_identity(info)
        client = self._clients.get(discovery.ip)
        return RouterSnapshot(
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
            metrics=metrics,
            raw_info=info,
            thermal=analyze_thermal(metrics),
            online=True,
            authenticated=bool(client and client.authenticated),
            last_seen=datetime.now(UTC),
            errors=discovery.errors,
        )

    def _password_provider(self, ip: str):
        def provide() -> str:
            if ip not in self._passwords:
                raise RuntimeError("password is no longer available in memory")
            # Runs when a session expired, which also happens if the computer
            # moved to a network where another device owns this address.
            self._check_identity(ip, self._session_macs.get(ip) or self._known_mac(ip))
            return self._passwords[ip]

        return provide

    def _known_mac(self, ip: str) -> str | None:
        return next((item.mac for item in self.state.routers if item.ip == ip), None)

    @staticmethod
    def _check_identity(ip: str, expected_mac: str | None) -> str | None:
        """Return the MAC now behind ``ip``; raise unless it is the expected one."""
        found = next((item.mac for item in read_neighbors() if item.ip == ip), None)
        if expected_mac and found != expected_mac:
            raise RouterIdentityChanged(
                f"another device answers at {ip}" if found else f"{ip} is not in the ARP table"
            )
        return found

    async def reauthenticate(
        self, ip: str, password: str, *, expected_mac: str | None = None
    ) -> None:
        if self._closing:
            raise RuntimeError("service is closing")
        lock = self._reauthentication_locks.setdefault(ip, asyncio.Lock())
        async with lock:
            if self._closing:
                raise RuntimeError("service is closing")
            discovery = self._discoveries.get(ip)
            if discovery is None:
                raise KeyError(f"unknown router: {ip}")
            expected_mac = expected_mac or self._known_mac(ip)
            mac = await asyncio.to_thread(self._check_identity, ip, expected_mac)
            client = self._clients.get(ip)
            created_client = client is None
            if client is None:
                client = MiWifiClient(
                    f"{discovery.scheme}://{ip}",
                    discovery.info,
                    password_provider=self._password_provider(ip),
                    client_mac=self.state.network.local_mac,
                    timeout=self.request_timeout,
                )
            try:
                await client.authenticate(password)
            except BaseException:
                if created_client:
                    await asyncio.gather(client.close(), return_exceptions=True)
                raise
            self._passwords[ip] = password
            self._session_macs[ip] = mac
            if created_client:
                self._clients[ip] = client

    async def refresh(self, passwords: Mapping[str, str] | None = None) -> MonitorState:
        auth_errors: dict[str, str] = {}
        for ip, password in (passwords or {}).items():
            if ip in self._discoveries:
                try:
                    await self.reauthenticate(ip, password)
                except Exception as exc:  # noqa: BLE001 - isolate auth failure per router
                    auth_errors[ip] = f"auth: {type(exc).__name__}: {exc}"
        router_tasks = [self._refresh_one(item) for item in self.state.routers]
        results = await asyncio.gather(
            *router_tasks,
            self._collect_gateway_metrics(self.state.network),
            self._external.collect(self.internet_probe_host),
            return_exceptions=True,
        )
        gateway_raw = results[-2]
        internet_raw = results[-1]
        gateway_metrics = gateway_raw if isinstance(gateway_raw, dict) else self.state.network.gateway_metrics
        internet = internet_raw if isinstance(internet_raw, dict) else self.state.network.internet_metrics
        refreshed: list[RouterSnapshot] = []
        for previous, outcome in zip(self.state.routers, results[:-2], strict=True):
            if isinstance(outcome, BaseException):
                if isinstance(outcome, asyncio.CancelledError):
                    raise outcome
                err = f"refresh: {type(outcome).__name__}: {outcome}"
                refreshed.append(
                    replace(
                        previous,
                        online=False,
                        errors=tuple(dict.fromkeys((*previous.errors, err))),
                    )
                )
            else:
                if previous.ip in auth_errors:
                    outcome = replace(
                        outcome,
                        errors=tuple(dict.fromkeys((*outcome.errors, auth_errors[previous.ip]))),
                    )
                refreshed.append(outcome)
        network = replace(
            self.state.network,
            gateway_metrics=gateway_metrics,
            internet_probe_host=self.internet_probe_host,
            internet_metrics=internet,
        )
        snapshots = list(refreshed)
        topology_candidates: set[str] = set()
        for snapshot in snapshots:
            for key in ("mesh_topology", "mesh_nodes", "devices"):
                topology_candidates.update(
                    topology_candidate_hosts(snapshot.metrics.get(key), network)
                )
        now = time.monotonic()
        new_candidates = tuple(
            ip
            for ip in sorted(topology_candidates.difference(self._discoveries))
            if now - self._candidate_failures.get(ip, -self.CANDIDATE_RETRY_SECONDS)
            >= self.CANDIDATE_RETRY_SECONDS
        )
        if new_candidates:
            expanded = await discover_routers(
                network,
                timeout=self.discovery_timeout,
                manual_hosts=new_candidates,
                only_manual=True,
            )
            self._candidate_failures.update(dict.fromkeys(new_candidates, now))
            new_discoveries = [
                item for item in expanded if item.ip not in self._discoveries
            ]
            self._discoveries.update({item.ip: item for item in new_discoveries})
            if new_discoveries:
                new_topos = await self._probe_public_topologies(new_discoveries)
                new_snapshots = await asyncio.gather(
                    *(self._initial_snapshot(item, network) for item in new_discoveries)
                )
                for snap in new_snapshots:
                    if snap.ip in new_topos and "mesh_topology" not in snap.metrics:
                        snap = replace(
                            snap,
                            metrics={**snap.metrics, "mesh_topology": new_topos[snap.ip]},
                        )
                    snapshots.append(snap)
        snapshots = self._reconcile_mesh_topology(snapshots)
        self.state = MonitorState(
            network=network,
            routers=tuple(snapshots),
            diagnostics=self.state.diagnostics,
        )
        for snapshot in snapshots:
            self.store.record_snapshot(snapshot, observed_at=self.state.updated_at)
        return self.state

    async def refresh_mesh(self) -> MonitorState:
        for schedule in self._collector_last_run.values():
            schedule.pop("mesh", None)
        return await self.refresh()

    async def _refresh_one(self, previous: RouterSnapshot) -> RouterSnapshot:
        external = await self._external.collect(previous.ip)
        metrics: dict[str, Any | None] = dict(previous.metrics)
        ssh_observation = self._ssh_observations.get(previous.ip)
        if (
            ssh_observation is not None
            and time.monotonic() - ssh_observation[0] > self.SSH_METRIC_TTL_SECONDS
        ):
            for name, observed_value in ssh_observation[1].items():
                if metrics.get(name) == observed_value:
                    metrics[name] = None
            self._ssh_observations.pop(previous.ip, None)
            self._ssh_errors.pop(previous.ip, None)
        # Topology fills are derived again after collection; an API value equal to
        # the old fill must not be mistaken for one.
        for name in self._topology_metrics.get(previous.ip, {}):
            metrics[name] = None
        metrics.update(external)
        discovery = self._discoveries[previous.ip]
        client = self._clients.get(previous.ip)
        authenticated = bool(client and client.authenticated)
        if client and authenticated:
            api_metrics, api_errors = await collect_all(
                client, last_run=self._collector_last_run.setdefault(previous.ip, {})
            )
            # Presence is authoritative. Failed due collectors return their
            # fields as None; collectors that are not due omit their fields.
            metrics.update(api_metrics)
            # The API may lack what SSH measured moments ago.
            for name, value in self._ssh_observations.get(previous.ip, (0.0, {}))[1].items():
                if metrics.get(name) is None:
                    metrics[name] = value
            self._update_collector_errors(previous.ip, api_metrics, api_errors)
        else:
            # Without a session nothing below refreshes API data, so do not keep
            # showing the last authenticated values as if they were current.
            fresh_ssh = self._ssh_observations.get(previous.ip, (0.0, {}))[1]
            for collector in DEFAULT_COLLECTORS:
                for name in collector.fields:
                    if name != "mesh_topology" and name in metrics:
                        metrics[name] = fresh_ssh.get(name)
            schedule = self._collector_last_run.setdefault(previous.ip, {})
            now = time.monotonic()
            if "mesh" not in schedule or now - schedule["mesh"] >= 10.0:
                schedule["mesh"] = now
                async with httpx.AsyncClient(verify=False, trust_env=False) as http:
                    topo = await probe_topo_graph(
                        previous.ip,
                        discovery.scheme,
                        client=http,
                        timeout=self.discovery_timeout,
                    )
                if topo:
                    metrics["mesh_topology"] = topo
                    schedule["mesh_seen"] = now
                elif now - schedule.setdefault("mesh_seen", now) > self.TOPOLOGY_TTL_SECONDS:
                    metrics["mesh_topology"] = None
        topology = metrics.get("mesh_topology")
        role, evidence = classify_router(
            discovery.info,
            topology if isinstance(topology, Mapping) else None,
            self_ip=previous.ip,
        )
        online = bool(external.get("available"))
        self._topology_metrics.pop(previous.ip, None)
        return replace(
            previous,
            role=role,
            role_evidence=evidence,
            metrics=metrics,
            thermal=analyze_thermal(metrics),
            online=online,
            authenticated=authenticated,
            last_seen=datetime.now(UTC) if online else previous.last_seen,
            errors=self._current_errors(previous, discovery),
        )

    def _update_collector_errors(
        self,
        ip: str,
        metrics: Mapping[str, Any | None],
        errors: tuple[str, ...],
    ) -> None:
        active = self._collector_errors.setdefault(ip, {})
        reported = {error.partition(":")[0]: error for error in errors}
        touched = {
            collector.name
            for collector in DEFAULT_COLLECTORS
            if any(name in metrics for name in collector.fields)
        }
        for name in touched:
            if name in reported:
                active[name] = reported[name]
            else:
                active.pop(name, None)
        active.update(reported)

    def _current_errors(
        self, previous: RouterSnapshot, discovery: RouterDiscovery
    ) -> tuple[str, ...]:
        collector_names = {collector.name for collector in DEFAULT_COLLECTORS}
        retained = [
            error
            for error in previous.errors
            if error.partition(":")[0] not in collector_names
            and not error.startswith("ssh:")
        ]
        errors = [*discovery.errors, *retained]
        errors.extend(self._collector_errors.get(previous.ip, {}).values())
        errors.extend(f"ssh: {item}" for item in self._ssh_errors.get(previous.ip, ()))
        return tuple(dict.fromkeys(errors))

    def history_rows(self, *, hours: int = 24) -> list[dict[str, Any]]:
        since = datetime.now(UTC) - timedelta(hours=max(1, hours))
        return self.store.rows(since=since)

    def diagnostic_details(self) -> dict[str, Any]:
        routers: dict[str, Any] = {}
        for snapshot in self.state.routers:
            client = self._clients.get(snapshot.ip)
            available = sorted(
                key for key, value in snapshot.metrics.items() if value is not None
            )
            unavailable = sorted(
                key for key, value in snapshot.metrics.items() if value is None
            )
            routers[snapshot.ip] = {
                "discovery_sources": snapshot.discovery_sources,
                "api_paths": snapshot.api_paths,
                "authenticated": bool(client and client.authenticated),
                "authentication_algorithm": client.auth_algorithm if client else None,
                "available_metrics": available,
                "unavailable_metrics": unavailable,
                "errors": snapshot.errors,
            }
        return sanitize(
            {
                "internet_probe_host": self.internet_probe_host,
                "routers": routers,
            }
        )

    async def test_read_only_endpoints(self) -> dict[str, Any]:
        """Probe only the fixed, audited collector allowlist once per authenticated router."""
        report: dict[str, Any] = {}
        for snapshot in self.state.routers:
            client = self._clients.get(snapshot.ip)
            if client is None or not client.authenticated:
                report[snapshot.ip] = {
                    "status": "AUTHENTICATION REQUIRED",
                    "endpoints": {},
                }
                continue
            async def probe(
                collector: Any,
                target_client: MiWifiClient = client,
            ) -> tuple[dict[str, Any] | None, str | None]:
                failures: list[str] = []
                for endpoint in collector.endpoints:
                    path = endpoint.path
                    try:
                        payload = await target_client.get_json(
                            path,
                            authenticated=endpoint.authenticated,
                        )
                        return dict(payload), None
                    except Exception as exc:  # noqa: BLE001 - per-endpoint diagnostic boundary
                        failures.append(f"{path}: {type(exc).__name__}: {exc}")
                return None, " | ".join(failures)

            results = await asyncio.gather(*(probe(collector) for collector in DEFAULT_COLLECTORS))
            endpoints: dict[str, Any] = {}
            for collector, (payload, error) in zip(DEFAULT_COLLECTORS, results, strict=True):
                values = (
                    {
                        name: extract_metric(payload, aliases)
                        for name, aliases in collector.fields.items()
                    }
                    if payload is not None
                    else {name: None for name in collector.fields}
                )
                endpoints[collector.name] = {
                    "paths": collector.paths,
                    "status": "ERROR" if error else "OK",
                    "available_fields": sorted(key for key, value in values.items() if value is not None),
                    "unavailable_fields": sorted(key for key, value in values.items() if value is None),
                    "error": error,
                    "response": sanitize(payload) if payload is not None else None,
                }
            report[snapshot.ip] = {"status": "COMPLETE", "endpoints": endpoints}
        return sanitize(report)

    def _router_snapshot(self, ip: str) -> RouterSnapshot:
        snapshot = next((item for item in self.state.routers if item.ip == ip), None)
        if snapshot is None:
            raise KeyError(f"unknown router: {ip}")
        return snapshot

    async def ssh_fingerprint(self, ip: str) -> str:
        snapshot = self._router_snapshot(ip)
        if snapshot.ports.get(22) is not PortStatus.OPEN:
            raise RuntimeError("SSH collection is disabled because TCP 22 is not OPEN")
        return await fetch_host_fingerprint(ip, timeout=self.request_timeout)

    async def collect_ssh(
        self,
        ip: str,
        username: str,
        password: str,
        expected_fingerprint: str,
    ) -> MonitorState:
        if self._closing:
            raise RuntimeError("service is closing")
        snapshot = self._router_snapshot(ip)
        if snapshot.ports.get(22) is not PortStatus.OPEN:
            raise RuntimeError("SSH collection is disabled because TCP 22 is not OPEN")
        collector = SshCollector(
            ip,
            SshCredentials(username=username, password=password),
            expected_fingerprint=expected_fingerprint,
            timeout=self.request_timeout,
        )
        self._active_ssh.add(collector)
        try:
            raw, ssh_errors = await collector.collect()
            if self._closing:
                raise asyncio.CancelledError
        finally:
            if collector.is_closed:
                self._active_ssh.discard(collector)
        metrics = dict(snapshot.metrics)
        ssh_metrics = normalize_ssh_metrics(raw)
        metrics.update(ssh_metrics)
        self._ssh_observations[ip] = (time.monotonic(), dict(ssh_metrics))
        self._ssh_errors[ip] = ssh_errors
        updated = replace(
            snapshot,
            metrics=metrics,
            thermal=analyze_thermal(metrics),
            errors=(*snapshot.errors, *(f"ssh: {item}" for item in ssh_errors)),
        )
        routers = tuple(updated if item.ip == ip else item for item in self.state.routers)
        self.state = MonitorState(
            network=self.state.network,
            routers=routers,
            diagnostics=self.state.diagnostics,
        )
        self.store.record_snapshot(updated, observed_at=self.state.updated_at)
        return self.state

    def export(self, path: str | Path, *, format: str = "json") -> Path:
        destination = Path(path)
        destination.parent.mkdir(parents=True, exist_ok=True)
        routers = [
            {
                "ip": item.ip,
                "mac": item.mac,
                "model": item.model,
                "hardware": item.hardware,
                "firmware": item.firmware,
                "display_name": item.display_name,
                "role": item.role.value,
                "role_evidence": item.role_evidence,
                "discovery_sources": item.discovery_sources,
                "api_paths": item.api_paths,
                "ports": {str(port): status.value for port, status in item.ports.items()},
                "metrics": item.metrics,
                "thermal": item.thermal,
                "online": item.online,
                "last_seen": item.last_seen,
                "errors": item.errors,
            }
            for item in self.state.routers
        ]
        report = sanitize(
            {
                "generated_at": datetime.now(UTC),
                "network": self.state.network,
                "routers": routers,
                "diagnostics": self.state.diagnostics,
                "history": self.store.rows(),
            }
        )
        normalized = format.lower()
        if normalized == "json":
            destination.write_text(
                json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
            )
        elif normalized == "txt":
            destination.write_text(
                json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True),
                encoding="utf-8",
            )
        elif normalized == "csv":
            history = list(report["history"])
            identities = {str(item["ip"]): item for item in report["routers"]}
            metric_names = sorted(
                {str(name) for row in history for name in (row.get("metrics") or {})}
            )
            columns = [
                "observed_at",
                "router_ip",
                "model",
                "hardware",
                "firmware",
                "role",
                "online",
                "thermal_status",
                "errors",
                *metric_names,
            ]
            with destination.open("w", encoding="utf-8-sig", newline="") as handle:
                writer = csv.DictWriter(handle, fieldnames=columns, extrasaction="ignore")
                writer.writeheader()
                for row in history:
                    identity = identities.get(str(row.get("router_ip")), {})
                    flat = {
                        "observed_at": _csv_safe(row.get("observed_at")),
                        "router_ip": _csv_safe(row.get("router_ip")),
                        "model": _csv_safe(identity.get("model")),
                        "hardware": _csv_safe(identity.get("hardware")),
                        "firmware": _csv_safe(identity.get("firmware")),
                        "role": _csv_safe(row.get("role")),
                        "online": row.get("online"),
                        "thermal_status": _csv_safe(row.get("thermal_status")),
                        "errors": _csv_safe(
                            json.dumps(row.get("errors") or [], ensure_ascii=False)
                        ),
                    }
                    for name in metric_names:
                        value = (row.get("metrics") or {}).get(name)
                        cell = (
                            json.dumps(value, ensure_ascii=False)
                            if isinstance(value, (dict, list))
                            else value
                        )
                        flat[name] = _csv_safe(cell)
                    writer.writerow(flat)
        else:
            raise ValueError("format must be one of: json, csv, txt")
        return destination

    async def close(self) -> None:
        self._closing = True
        failures: list[BaseException] = []
        active_ssh = tuple(self._active_ssh)
        for collector in active_ssh:
            collector.cancel()
        if active_ssh:
            wait_results = await asyncio.gather(
                *(collector.wait_closed(timeout=self.request_timeout + 1.0) for collector in active_ssh),
                return_exceptions=True,
            )
            for collector, result in zip(active_ssh, wait_results, strict=True):
                if isinstance(result, BaseException):
                    failures.append(result)
                elif not result:
                    failures.append(
                        TimeoutError(
                            f"SSH collector for {getattr(collector, 'host', 'unknown host')} "
                            "did not stop in time"
                        )
                    )
        client_results = await asyncio.gather(
            *(client.close() for client in tuple(self._clients.values())),
            return_exceptions=True,
        )
        failures.extend(
            result for result in client_results if isinstance(result, BaseException)
        )
        self._active_ssh.clear()
        self._clients.clear()
        self._passwords.clear()
        self._reauthentication_locks.clear()
        self._collector_last_run.clear()
        self._collector_errors.clear()
        self._ssh_observations.clear()
        self._ssh_errors.clear()
        try:
            self.store.close()
        except BaseException as exc:  # noqa: BLE001 - re-raised below in the BaseExceptionGroup
            failures.append(exc)
        if failures:
            raise BaseExceptionGroup("service shutdown encountered failures", failures)


def _string(value: Any | None) -> str | None:
    return str(value) if value is not None else None
