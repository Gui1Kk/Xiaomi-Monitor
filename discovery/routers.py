"""Xiaomi router discovery and evidence-based Mesh role classification."""

from __future__ import annotations

import asyncio
import ipaddress
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

import httpx

from models import NetworkContext, RouterRole

INIT_INFO_PATHS = ("/api/xqsystem/init_info", "/cgi-bin/luci/api/xqsystem/init_info")
XIAOMI_FIELDS = frozenset(
    {
        "hardware",
        "model",
        "displayName",
        "romversion",
        "routername",
        "routerId",
        "child_router",
        "isSupportMesh",
        "mesh_nodes",
        "newEncryptMode",
    }
)


@dataclass(frozen=True, slots=True)
class RouterDiscovery:
    ip: str
    info: Mapping[str, Any]
    working_paths: tuple[str, ...]
    role: RouterRole
    role_evidence: tuple[str, ...]
    source: str
    scheme: str
    errors: tuple[str, ...] = ()


def _find_value(data: Mapping[str, Any], *keys: str) -> Any:
    pending: list[Any] = [data]
    wanted = {key.lower() for key in keys}
    while pending:
        current = pending.pop()
        if isinstance(current, Mapping):
            for key, value in current.items():
                if str(key).lower() in wanted:
                    return value
                if isinstance(value, (Mapping, list)):
                    pending.append(value)
        elif isinstance(current, list):
            pending.extend(current)
    return None


def _as_bool(value: Any) -> bool | None:
    if isinstance(value, bool):
        return value
    if isinstance(value, int) and value in (0, 1):
        return bool(value)
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in {"1", "true", "yes", "on"}:
            return True
        if lowered in {"0", "false", "no", "off"}:
            return False
    return None


def classify_router(info: Mapping[str, Any], topology: Mapping[str, Any] | None = None) -> tuple[RouterRole, tuple[str, ...]]:
    """Classify only from explicit router/topology evidence, never IP/model/order."""
    evidence: list[str] = []
    child = _as_bool(_find_value(info, "child_router", "isChild", "is_child"))
    role_value = _find_value(info, "mesh_role", "meshRole", "role", "node_role")
    role_text = str(role_value).strip().lower() if role_value is not None else ""
    if child is True:
        evidence.append("init_info explicitly reports child_router=true")
        return RouterRole.NODE, tuple(evidence)
    if role_text in {"node", "child", "satellite", "agent", "re"}:
        evidence.append(f"router reports explicit mesh role {role_text}")
        return RouterRole.NODE, tuple(evidence)
    if role_text in {"main", "controller", "master", "root", "cap"}:
        evidence.append(f"router reports explicit mesh role {role_text}")
        return RouterRole.MAIN, tuple(evidence)
    if topology:
        self_id = _find_value(info, "routerId", "router_id", "mac")
        controller_id = _find_value(topology, "controller", "controllerId", "main_router_id", "root")
        parent_id = _find_value(topology, "parent", "parentId", "parent_id")
        if self_id is not None and controller_id is not None and str(self_id).lower() == str(controller_id).lower():
            evidence.append("authenticated topology identifies this router as controller")
            return RouterRole.MAIN, tuple(evidence)
        if parent_id:
            evidence.append("authenticated topology reports a parent router")
            return RouterRole.NODE, tuple(evidence)
    if child is False:
        # Observed BE3600 and BE5000 firmware both report 0. It does not prove
        # controller status and must not promote a directly-connected node.
        return RouterRole.UNKNOWN, ("child_router=false is ambiguous without explicit topology role",)
    return RouterRole.UNKNOWN, ("no explicit Mesh role evidence",)


def _is_xiaomi_info(payload: Any) -> bool:
    if not isinstance(payload, Mapping):
        return False
    flattened: set[str] = set()
    pending: list[Any] = [payload]
    while pending:
        current = pending.pop()
        if isinstance(current, Mapping):
            flattened.update(str(key) for key in current)
            pending.extend(value for value in current.values() if isinstance(value, (Mapping, list)))
        elif isinstance(current, list):
            pending.extend(current)
    return bool(flattened & XIAOMI_FIELDS)


async def probe_init_info(
    host: str,
    *,
    client: httpx.AsyncClient,
    timeout: float = 1.2,
    source: str = "candidate",
) -> RouterDiscovery | None:
    working: list[str] = []
    errors: list[str] = []
    merged: dict[str, Any] = {}
    selected_scheme = "http"
    for scheme in ("http", "https"):
        for path in INIT_INFO_PATHS:
            url = f"{scheme}://{host}{path}"
            try:
                response = await client.get(url, timeout=timeout, follow_redirects=False)
                if response.status_code != 200:
                    errors.append(f"{url}: HTTP {response.status_code}")
                    continue
                payload = response.json()
                if not _is_xiaomi_info(payload):
                    errors.append(f"{url}: response lacks Xiaomi identity fields")
                    continue
                merged.update(dict(payload))
                working.append(path)
                selected_scheme = scheme
            except (httpx.HTTPError, ValueError) as exc:
                errors.append(f"{url}: {type(exc).__name__}")
        if working:
            # Both paths were always tested for this scheme. Avoid duplicate HTTPS calls.
            break
    if not working:
        return None
    role, evidence = classify_router(merged)
    return RouterDiscovery(
        ip=host,
        info=merged,
        working_paths=tuple(dict.fromkeys(working)),
        role=role,
        role_evidence=evidence,
        source=source,
        scheme=selected_scheme,
        errors=tuple(errors),
    )


def candidate_hosts(network: NetworkContext, *, limit: int = 64) -> list[tuple[str, str]]:
    ordered: dict[str, str] = {}
    subnet: ipaddress.IPv4Network | None = None
    if network.subnet:
        try:
            candidate_subnet = ipaddress.ip_network(network.subnet, strict=False)
            if isinstance(candidate_subnet, ipaddress.IPv4Network):
                subnet = candidate_subnet
        except ValueError:
            pass

    def valid_host(value: str) -> bool:
        try:
            address = ipaddress.ip_address(value)
        except ValueError:
            return False
        if not isinstance(address, ipaddress.IPv4Address):
            return False
        if address.is_multicast or address.is_unspecified or address.is_loopback or address.is_link_local:
            return False
        if subnet and (address not in subnet or address in {subnet.network_address, subnet.broadcast_address}):
            return False
        return address.is_private

    if network.gateway and valid_host(network.gateway):
        ordered[network.gateway] = "default gateway candidate"
    for neighbor in network.neighbors:
        if neighbor.ip != network.ipv4 and valid_host(neighbor.ip):
            ordered.setdefault(neighbor.ip, "ARP/neighbor table")
    # Portable bounded fallback: common gateway addresses only, not a blind sweep.
    if network.subnet and len(ordered) < 2:
        try:
            subnet = ipaddress.ip_network(network.subnet, strict=False)
            if subnet.version == 4:
                for offset in (1, 254, 2):
                    address = subnet.network_address + offset
                    if address in subnet and str(address) != network.ipv4:
                        ordered.setdefault(str(address), "bounded subnet fallback")
        except ValueError:
            pass
    return list(ordered.items())[:limit]


async def discover_routers(
    network: NetworkContext,
    *,
    timeout: float = 1.2,
    concurrency: int = 16,
    client: httpx.AsyncClient | None = None,
    manual_hosts: tuple[str, ...] = (),
) -> tuple[RouterDiscovery, ...]:
    candidates = candidate_hosts(network)
    known = {ip for ip, _source in candidates}
    for host in manual_hosts:
        try:
            ipaddress.ip_address(host)
        except ValueError:
            continue
        if host not in known:
            candidates.append((host, "manual fallback"))
            known.add(host)
    semaphore = asyncio.Semaphore(concurrency)
    owns_client = client is None
    if client is None:
        client = httpx.AsyncClient(verify=False, trust_env=False)

    async def limited(ip: str, source: str) -> RouterDiscovery | None:
        async with semaphore:
            return await probe_init_info(ip, client=client, timeout=timeout, source=source)

    try:
        found = await asyncio.gather(*(limited(ip, source) for ip, source in candidates))
        return tuple(item for item in found if item is not None)
    finally:
        if owns_client:
            await client.aclose()
