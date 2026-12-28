"""Xiaomi router discovery and evidence-based Mesh role classification."""

from __future__ import annotations

import asyncio
import ipaddress
import logging
import math
import re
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
logger = logging.getLogger("xiaomi_mesh_monitor.discovery")

_IDENTITY_KEYS = frozenset(
    {"routerid", "router_id", "deviceid", "device_id", "mac", "macaddress", "mac_address"}
)
_CONTROLLER_KEYS = frozenset(
    {"controller", "controllerid", "controller_id", "main_router_id", "root", "rootid", "root_id"}
)
_ROUTER_CONTAINER_KEYS = frozenset(
    {"access_points", "aps", "leafs", "mesh_nodes", "nodes", "routers"}
)
_ROUTER_KIND_KEYS = frozenset(
    {"device_type", "devicetype", "kind", "mesh_role", "meshrole", "node_role", "role", "type"}
)
_ROUTER_KINDS = frozenset(
    {
        "access point",
        "access_point",
        "ap",
        "cap",
        "child",
        "controller",
        "main",
        "mesh node",
        "mesh_node",
        "node",
        "re",
        "root",
        "router",
        "satellite",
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


def _normalize_identifier(value: Any) -> str | None:
    if not isinstance(value, (str, int)) or isinstance(value, bool):
        return None
    normalized = str(value).strip().casefold()
    if not normalized:
        return None
    if re.fullmatch(r"(?:[0-9a-f]{2}[:-]){5}[0-9a-f]{2}", normalized):
        return normalized.replace(":", "").replace("-", "")
    return normalized


def _direct_value(data: Mapping[str, Any], *keys: str) -> Any:
    wanted = {key.casefold() for key in keys}
    return next((value for key, value in data.items() if str(key).casefold() in wanted), None)


def _record_identifiers(record: Mapping[str, Any]) -> set[str]:
    identifiers = {
        normalized
        for key, value in record.items()
        if str(key).casefold() in _IDENTITY_KEYS
        and (normalized := _normalize_identifier(value)) is not None
    }
    identity = _direct_value(record, "identity")
    if isinstance(identity, Mapping):
        identifiers.update(_record_identifiers(identity))
    return identifiers


def _router_identifiers(info: Mapping[str, Any]) -> set[str]:
    identifiers = _record_identifiers(info)
    data = _direct_value(info, "data")
    if isinstance(data, Mapping):
        identifiers.update(_record_identifiers(data))
    return identifiers


def _iter_mappings(value: Any):
    if isinstance(value, Mapping):
        yield value
        for child in value.values():
            yield from _iter_mappings(child)
    elif isinstance(value, list):
        for child in value:
            yield from _iter_mappings(child)


def _topology_record(
    topology: Mapping[str, Any], self_ids: set[str]
) -> Mapping[str, Any] | None:
    if not self_ids:
        return None
    return next(
        (record for record in _iter_mappings(topology) if _record_identifiers(record) & self_ids),
        None,
    )


def _controller_identifiers(topology: Mapping[str, Any]) -> set[str]:
    identifiers: set[str] = set()
    for record in _iter_mappings(topology):
        for key, value in record.items():
            if str(key).casefold() not in _CONTROLLER_KEYS:
                continue
            if isinstance(value, Mapping):
                identifiers.update(_record_identifiers(value))
            elif (normalized := _normalize_identifier(value)) is not None:
                identifiers.add(normalized)
    return identifiers


def _same_ip(value: Any, expected: str | None) -> bool:
    if not isinstance(value, str) or expected is None:
        return False
    try:
        return ipaddress.ip_address(value.strip()) == ipaddress.ip_address(expected.strip())
    except ValueError:
        return False


def _tree_role(topology: Mapping[str, Any], self_ip: str | None) -> RouterRole | None:
    """Recognize only explicit root-to-leaf membership in topology trees."""
    if self_ip is None:
        return None

    def has_leaf_ip(leafs: list[Any]) -> bool:
        for leaf in leafs:
            if not isinstance(leaf, Mapping):
                continue
            if _same_ip(_direct_value(leaf, "ip", "ipv4"), self_ip):
                return True
            nested_leafs = _direct_value(leaf, "leafs")
            if isinstance(nested_leafs, list) and has_leaf_ip(nested_leafs):
                return True
        return False

    for record in _iter_mappings(topology):
        leafs = _direct_value(record, "leafs")
        if not isinstance(leafs, list):
            continue
        if _same_ip(_direct_value(record, "ip", "ipv4"), self_ip):
            return RouterRole.MAIN
        if has_leaf_ip(leafs):
            return RouterRole.NODE
    return None


def classify_router(
    info: Mapping[str, Any],
    topology: Mapping[str, Any] | None = None,
    *,
    self_ip: str | None = None,
) -> tuple[RouterRole, tuple[str, ...]]:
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
        tree_role = _tree_role(topology, self_ip)
        if tree_role is RouterRole.MAIN:
            evidence.append("authenticated topology tree identifies this IP as root")
            return RouterRole.MAIN, tuple(evidence)
        if tree_role is RouterRole.NODE:
            evidence.append("authenticated topology tree identifies this IP as leaf")
            return RouterRole.NODE, tuple(evidence)
        self_ids = _router_identifiers(info)
        own_record = _topology_record(topology, self_ids)
        if self_ids & _controller_identifiers(topology):
            evidence.append("authenticated topology identifies this router as controller")
            return RouterRole.MAIN, tuple(evidence)
        if own_record is not None:
            topology_role = _direct_value(own_record, "mesh_role", "meshRole", "role", "node_role")
            topology_role_text = str(topology_role).strip().casefold()
            if topology_role_text in {"main", "controller", "master", "root", "cap"}:
                evidence.append(
                    f"authenticated topology identifies this router as {topology_role_text}"
                )
                return RouterRole.MAIN, tuple(evidence)
            controller_flag = _direct_value(
                own_record,
                "controller",
                "root",
                "isController",
                "is_controller",
                "isRoot",
                "is_root",
            )
            if _as_bool(controller_flag) is True:
                evidence.append("authenticated topology explicitly marks this router as root")
                return RouterRole.MAIN, tuple(evidence)
            if topology_role_text in {"node", "child", "satellite", "agent", "re"}:
                evidence.append(
                    f"authenticated topology identifies this router as {topology_role_text}"
                )
                return RouterRole.NODE, tuple(evidence)
            parent_id = _direct_value(own_record, "parent", "parentId", "parent_id")
            if parent_id:
                evidence.append("authenticated topology reports a parent for this router")
                return RouterRole.NODE, tuple(evidence)
    if child is False:
        # Observed BE3600 and BE5000 firmware both report 0. It does not prove
        # controller status and must not promote a directly-connected node.
        return RouterRole.UNKNOWN, ("child_router=false is ambiguous without explicit topology role",)
    return RouterRole.UNKNOWN, ("no explicit Mesh role evidence",)


def _is_xiaomi_info(payload: Any) -> bool:
    if not isinstance(payload, Mapping):
        return False
    if "code" in payload and payload.get("code") not in {None, 0, "0"}:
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
    # Ask every variant at once: a silent host then costs one timeout, not four.
    targets = [(scheme, path) for scheme in ("http", "https") for path in INIT_INFO_PATHS]
    responses = await asyncio.gather(
        *(
            client.get(f"{scheme}://{host}{path}", timeout=timeout, follow_redirects=False)
            for scheme, path in targets
        ),
        return_exceptions=True,
    )
    for (scheme, path), response in zip(targets, responses, strict=True):
        url = f"{scheme}://{host}{path}"
        try:
            if isinstance(response, BaseException):
                raise response
            if response.status_code != 200:
                errors.append(f"{url}: HTTP {response.status_code}")
                continue
            if len(response.content) > 1_048_576:
                errors.append(f"{url}: response too large")
                continue
            payload = response.json()
            if not _is_xiaomi_info(payload):
                errors.append(f"{url}: response lacks Xiaomi identity fields")
                continue
            merged.update(dict(payload))
            working.append(path)
            selected_scheme = scheme
        except (httpx.HTTPError, ValueError, RecursionError) as exc:
            errors.append(f"{url}: {type(exc).__name__}")
    if not working:
        return None
    role, evidence = classify_router(merged)
    discovery = RouterDiscovery(
        ip=host,
        info=merged,
        working_paths=tuple(dict.fromkeys(working)),
        role=role,
        role_evidence=evidence,
        source=source,
        scheme=selected_scheme,
        errors=(),
    )
    logger.info(
        "router ip=%s scheme=%s paths=%s role=%s probe_errors=%d",
        host,
        selected_scheme,
        ",".join(discovery.working_paths),
        discovery.role.value,
        len(errors),
    )
    return discovery


_MAX_TOPOLOGY_DEPTH = 50


def _too_deep(value: Any) -> bool:
    """Reject hostile nesting before the recursive topology walkers see it."""
    stack = [(value, 1)]
    while stack:
        current, depth = stack.pop()
        if depth > _MAX_TOPOLOGY_DEPTH:
            return True
        if isinstance(current, Mapping):
            stack.extend((child, depth + 1) for child in current.values())
        elif isinstance(current, list):
            stack.extend((child, depth + 1) for child in current)
    return False


TOPO_GRAPH_PUBLIC_PATH = "/cgi-bin/luci/api/misystem/topo_graph"


async def probe_topo_graph(
    host: str,
    scheme: str,
    *,
    client: httpx.AsyncClient,
    timeout: float = 1.2,
) -> dict[str, Any] | None:
    """Read-only unauthenticated probe for public Mesh topology metadata."""
    url = f"{scheme}://{host}{TOPO_GRAPH_PUBLIC_PATH}"
    try:
        response = await client.get(url, timeout=timeout, follow_redirects=False)
        if response.status_code != 200 or len(response.content) > 1_048_576:
            return None
        payload = response.json()
        if not isinstance(payload, Mapping) or payload.get("code") not in (None, 0, "0"):
            return None
        if _too_deep(payload):
            return None
        for key in ("graph", "topo"):
            section = payload.get(key)
            if isinstance(section, Mapping):
                return dict(section)
    except (httpx.HTTPError, ValueError, RecursionError):
        return None
    return None


def _parse_optional_float(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    if not isinstance(value, (int, float, str)):
        return None
    try:
        number = float(value)
    except (ValueError, OverflowError):
        return None
    return number if math.isfinite(number) else None


def _parse_link_rate_mbps(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        rate = _parse_optional_float(value)
        return rate if rate is not None and rate > 0 else None
    if isinstance(value, str):
        match = re.fullmatch(r"\s*([0-9]+(?:\.[0-9]+)?)\s*(?:mbps|m)?\s*", value, re.IGNORECASE)
        if match:
            rate = _parse_optional_float(match.group(1))
            return rate if rate is not None and rate > 0 else None
    return None


def _parse_non_negative_int(value: Any) -> int | None:
    parsed = _parse_optional_float(value)
    if parsed is None or parsed < 0 or not parsed.is_integer():
        return None
    return int(parsed)


def extract_mesh_node_metrics(
    topology: Mapping[str, Any] | None,
    self_ip: str | None,
) -> dict[str, Any]:
    """Extract per-node Mesh link/client metadata from a topology graph."""
    if not topology or not self_ip:
        return {}
    matches = [
        record
        for record in _iter_mappings(topology)
        if _same_ip(_direct_value(record, "ip", "ipv4"), self_ip)
    ]
    if not matches:
        return {}
    metadata_keys = {"link_type", "linktype", "backhaul", "onlines", "signal", "rssi", "rate", "speed"}
    record = max(
        matches,
        key=lambda item: sum(1 for k in item if str(k).casefold() in metadata_keys),
    )

    extracted: dict[str, Any] = {}
    backhaul = _direct_value(
        record, "link_type", "linkType", "backhaul", "connect_type", "connectType"
    )
    if isinstance(backhaul, str) and backhaul.strip():
        extracted["mesh_backhaul"] = backhaul.strip()

    rssi_raw = _direct_value(record, "mesh_rssi", "rssi")
    rssi_val = _parse_optional_float(rssi_raw)
    if rssi_val is None:
        # Xiaomi topo_graph exposes signal=0..3 bar strength; only negative values are dBm.
        signal_val = _parse_optional_float(_direct_value(record, "signal"))
        if signal_val is not None and signal_val < 0:
            rssi_val = signal_val
    if rssi_val is not None:
        extracted["mesh_rssi"] = rssi_val

    rate_raw = _direct_value(
        record, "mesh_link_rate", "link_rate", "linkRate", "tx_rate", "rate", "speed"
    )
    rate_val = _parse_link_rate_mbps(rate_raw)
    if rate_val is not None:
        extracted["mesh_link_rate"] = rate_val

    online_clients = _parse_non_negative_int(_direct_value(record, "onlines", "online_clients"))
    if online_clients is not None:
        extracted["online_clients"] = online_clients

    locale = _direct_value(record, "locale")
    if isinstance(locale, str) and locale.strip():
        extracted["mesh_locale"] = locale.strip()

    return extracted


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
        if _same_ip(str(address), network.ipv4):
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
                    if address in subnet and valid_host(str(address)):
                        ordered.setdefault(str(address), "bounded subnet fallback")
        except ValueError:
            pass
    return list(ordered.items())[:limit]


def _known_ipv4_subnet(network: NetworkContext) -> ipaddress.IPv4Network | None:
    if not network.subnet:
        return None
    try:
        subnet = ipaddress.ip_network(network.subnet, strict=False)
    except ValueError:
        return None
    return subnet if isinstance(subnet, ipaddress.IPv4Network) else None


def _valid_lan_ipv4(value: Any, network: NetworkContext) -> str | None:
    """Return a canonical usable private IPv4 inside the observed subnet."""
    if not isinstance(value, str):
        return None
    subnet = _known_ipv4_subnet(network)
    if subnet is None:
        return None
    try:
        address = ipaddress.ip_address(value.strip())
    except ValueError:
        return None
    if not isinstance(address, ipaddress.IPv4Address):
        return None
    if (
        not address.is_private
        or address.is_loopback
        or address.is_link_local
        or address.is_multicast
        or address.is_unspecified
        or address not in subnet
        or address in {subnet.network_address, subnet.broadcast_address}
        or _same_ip(str(address), network.ipv4)
    ):
        return None
    return str(address)


def _normal_mac(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    normalized = value.strip().replace("-", ":").casefold()
    return normalized if re.fullmatch(r"(?:[0-9a-f]{2}:){5}[0-9a-f]{2}", normalized) else None


def _explicit_router_record(record: Mapping[str, Any]) -> bool:
    for key, value in record.items():
        normalized_key = str(key).casefold()
        if normalized_key in _ROUTER_KIND_KEYS:
            normalized_value = str(value).strip().casefold().replace("-", " ")
            if normalized_value in _ROUTER_KINDS:
                return True
        if (
            normalized_key in {"is_ap", "is_router", "is_mesh_node", "mesh_node"}
            and _as_bool(value) is True
        ):
            return True
    return False


def _iter_candidate_records(value: Any, *, trusted_container: bool = False):
    if isinstance(value, Mapping):
        if trusted_container or _explicit_router_record(value):
            yield value
        for key, child in value.items():
            child_trusted = str(key).casefold() in _ROUTER_CONTAINER_KEYS
            yield from _iter_candidate_records(child, trusted_container=child_trusted)
    elif isinstance(value, list):
        for child in value:
            yield from _iter_candidate_records(child, trusted_container=trusted_container)


def _mesh_nodes_from_init_info(value: Any):
    if not isinstance(value, Mapping):
        return
    for key, child in value.items():
        if str(key).casefold() == "mesh_nodes":
            yield from _iter_candidate_records(child, trusted_container=True)
        elif isinstance(child, Mapping):
            yield from _mesh_nodes_from_init_info(child)


def router_candidate_hosts(
    network: NetworkContext,
    *,
    init_info: Any = None,
    mesh_topology: Any = None,
    mesh_nodes: Any = None,
    devices: Any = None,
    limit: int = 32,
) -> tuple[str, ...]:
    """Extract only explicitly identified router/AP records from known payload roles."""
    records = (
        *_mesh_nodes_from_init_info(init_info),
        *_iter_candidate_records(mesh_topology),
        *_iter_candidate_records(mesh_nodes, trusted_container=True),
        *_iter_candidate_records(devices),
    )
    ips: dict[str, None] = {}
    macs: set[str] = set()
    for record in records:
        direct_ip = _direct_value(record, "ip", "ipv4", "ip_address")
        if (host := _valid_lan_ipv4(direct_ip, network)) is not None:
            ips.setdefault(host, None)
        direct_mac = _direct_value(record, "mac", "macaddress", "mac_address")
        if (mac := _normal_mac(direct_mac)) is not None:
            macs.add(mac)
    for neighbor in network.neighbors:
        if len(ips) >= limit:
            break
        if _normal_mac(neighbor.mac) in macs and (
            host := _valid_lan_ipv4(neighbor.ip, network)
        ) is not None:
            ips.setdefault(host, None)
    return tuple(ips)[:limit]


def topology_candidate_hosts(
    topology: Any,
    network: NetworkContext,
    *,
    limit: int = 32,
) -> tuple[str, ...]:
    """Backward-compatible wrapper for a known Mesh topology payload."""
    return router_candidate_hosts(network, mesh_topology=topology, limit=limit)


async def discover_routers(
    network: NetworkContext,
    *,
    timeout: float = 1.2,
    concurrency: int = 16,
    client: httpx.AsyncClient | None = None,
    manual_hosts: tuple[str, ...] = (),
    only_manual: bool = False,
) -> tuple[RouterDiscovery, ...]:
    candidates = [] if only_manual else candidate_hosts(network)
    known = {ip for ip, _source in candidates}
    for host in manual_hosts:
        valid_host = _valid_lan_ipv4(host, network)
        if valid_host is None:
            continue
        if valid_host not in known:
            candidates.append((valid_host, "manual fallback"))
            known.add(valid_host)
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
