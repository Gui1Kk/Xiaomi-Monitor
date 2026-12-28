"""Network context discovery with a Windows-rich path and portable fallback."""

from __future__ import annotations

import ipaddress
import json
import logging
import platform
import re
import socket
import subprocess
from collections.abc import Callable
from typing import Any

import psutil

from models import Neighbor, NetworkContext

Runner = Callable[[list[str], float], subprocess.CompletedProcess[str]]
logger = logging.getLogger("xiaomi_mesh_monitor.discovery")


def _run(args: list[str], timeout: float) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        args,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        check=False,
        # Windowed EXE: hide the console each child process would otherwise flash.
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )


def _prefix_from_netmask(netmask: str | None) -> int | None:
    if not netmask:
        return None
    try:
        return ipaddress.IPv4Network(f"0.0.0.0/{netmask}").prefixlen
    except ValueError:
        return None


def _active_interface() -> tuple[str | None, str | None, int | None]:
    stats = psutil.net_if_stats()
    candidates: list[tuple[str, str, int | None]] = []
    for name, addresses in psutil.net_if_addrs().items():
        if not stats.get(name) or not stats[name].isup:
            continue
        for address in addresses:
            if address.family != socket.AF_INET or address.address.startswith("127."):
                continue
            if address.address.startswith("169.254."):
                continue
            candidates.append((name, address.address, _prefix_from_netmask(address.netmask)))
    if not candidates:
        return None, _socket_local_ip(), None
    # The address selected by a UDP routing lookup reflects the active default
    # route and is more reliable than interface enumeration order when VPN
    # adapters are also up. This only selects the PC interface; it never infers
    # any router role.
    routed_ipv4 = _socket_local_ip()
    virtual_markers = ("virtual", "vpn", "loopback", "tunnel")
    candidates.sort(
        key=lambda row: (
            bool(routed_ipv4 and row[1] != routed_ipv4),
            any(marker in row[0].lower() for marker in virtual_markers),
        )
    )
    return candidates[0]


def _socket_local_ip() -> str | None:
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.connect(("192.0.2.1", 9))
        return str(sock.getsockname()[0])
    except OSError:
        return None
    finally:
        sock.close()


def _interface_mac(adapter_name: str | None) -> str | None:
    if not adapter_name:
        return None
    for address in psutil.net_if_addrs().get(adapter_name, ()):
        if address.family != psutil.AF_LINK:
            continue
        normalized = str(address.address).strip().lower().replace("-", ":")
        if re.fullmatch(r"(?:[0-9a-f]{2}:){5}[0-9a-f]{2}", normalized):
            return normalized
    return None


def _as_list(value: Any) -> list[Any]:
    if value is None:
        return []
    return value if isinstance(value, list) else [value]


def _is_private_ipv4(value: Any) -> bool:
    if not isinstance(value, str):
        return False
    try:
        addr = ipaddress.ip_address(value.strip())
    except ValueError:
        return False
    return isinstance(addr, ipaddress.IPv4Address) and addr.is_private and not addr.is_link_local


def _windows_details(runner: Runner, timeout: float) -> dict[str, Any]:
    script = (
        "[Console]::OutputEncoding=[System.Text.Encoding]::UTF8;"
        "$cfg=Get-NetIPConfiguration | Where-Object {$_.IPv4Address -and $_.NetAdapter.Status -eq 'Up'};"
        "$routes=Get-NetRoute -AddressFamily IPv4 | Select-Object DestinationPrefix,NextHop,InterfaceAlias,RouteMetric,InterfaceMetric;"
        "$neighbors=Get-NetNeighbor -AddressFamily IPv4 | Where-Object {$_.IPAddress -notlike '224.*'} | "
        "Select-Object IPAddress,LinkLayerAddress,@{N='State';E={$_.State.ToString()}},InterfaceAlias;"
        "[pscustomobject]@{Config=$cfg | ForEach-Object {[pscustomobject]@{Alias=$_.InterfaceAlias;"
        "IPv4=$_.IPv4Address.IPAddress;Prefix=$_.IPv4Address.PrefixLength;Gateway=$_.IPv4DefaultGateway.NextHop;"
        "DNS=$_.DNSServer.ServerAddresses}};Routes=$routes;Neighbors=$neighbors}|ConvertTo-Json -Depth 6 -Compress"
    )
    completed = runner(["powershell", "-NoProfile", "-NonInteractive", "-Command", script], timeout)
    if completed.returncode != 0 or not completed.stdout.strip():
        raise RuntimeError((completed.stderr or "PowerShell network discovery failed").strip())
    data = json.loads(completed.stdout)
    configs = _as_list(data.get("Config"))
    routes = _as_list(data.get("Routes"))
    neighbors = _as_list(data.get("Neighbors"))
    default_routes = [
        route
        for route in routes
        if route.get("DestinationPrefix") == "0.0.0.0/0" and route.get("NextHop")
    ]
    default_routes.sort(
        key=lambda route: (
            not _is_private_ipv4(route.get("NextHop")),
            int(route.get("RouteMetric") or 0) + int(route.get("InterfaceMetric") or 0),
        )
    )
    preferred_alias = default_routes[0].get("InterfaceAlias") if default_routes else None
    chosen = next(
        (config for config in configs if config.get("Alias") == preferred_alias),
        next((config for config in configs if config.get("Gateway")), configs[0] if configs else {}),
    )
    return {"config": chosen, "routes": routes, "neighbors": neighbors}


def _portable_gateway(runner: Runner, timeout: float) -> str | None:
    if platform.system() == "Windows":
        commands: tuple[list[str], ...] = (["route", "print", "-4"],)
        pattern = re.compile(r"^\s*0\.0\.0\.0\s+0\.0\.0\.0\s+([0-9.]+)", re.MULTILINE)
    else:
        commands = (["ip", "route", "show", "default"], ["route", "-n"])
        pattern = re.compile(r"(?:default\s+via|^0\.0\.0\.0\s+)\s*([0-9.]+)", re.MULTILINE)
    for command in commands:
        try:
            result = runner(list(command), timeout)
        except (OSError, subprocess.SubprocessError):
            continue
        match = pattern.search(result.stdout)
        if match:
            return match.group(1)
    return None


def _portable_neighbors(runner: Runner, timeout: float) -> tuple[Neighbor, ...]:
    commands = (["ip", "neighbor", "show"], ["arp", "-a"])
    found: dict[str, Neighbor] = {}
    pattern = re.compile(
        r"(?P<ip>\d{1,3}(?:\.\d{1,3}){3}).*?(?P<mac>[0-9a-fA-F]{2}(?:[:-][0-9a-fA-F]{2}){5})"
    )
    for command in commands:
        try:
            result = runner(list(command), timeout)
        except (OSError, subprocess.SubprocessError):
            continue
        for line in result.stdout.splitlines():
            match = pattern.search(line)
            if match:
                ip = match.group("ip")
                found[ip] = Neighbor(ip=ip, mac=match.group("mac").replace("-", ":").lower())
        if found:
            break
    return tuple(found.values())


def read_neighbors(*, runner: Runner = _run, timeout: float = 4.0) -> tuple[Neighbor, ...]:
    """Re-read the ARP table, e.g. after probes made cold entries available."""
    return _portable_neighbors(runner, timeout)


def discover_network(*, runner: Runner = _run, timeout: float = 4.0) -> NetworkContext:
    """Return the best available local IPv4 context without changing network state."""
    errors: list[str] = []
    adapter, ipv4, prefix = _active_interface()
    gateway: str | None = None
    dns: tuple[str, ...] = ()
    neighbors: tuple[Neighbor, ...] = ()
    routes: tuple[dict[str, Any], ...] = ()

    if platform.system() == "Windows":
        try:
            details = _windows_details(runner, timeout)
            config = details["config"]
            adapter = config.get("Alias") or adapter
            ipv4_value = config.get("IPv4")
            if isinstance(ipv4_value, list):
                ipv4_value = ipv4_value[0] if ipv4_value else None
            ipv4 = ipv4_value or ipv4
            prefix_value = config.get("Prefix")
            if isinstance(prefix_value, list):
                prefix_value = prefix_value[0] if prefix_value else None
            prefix = int(prefix_value) if prefix_value is not None else prefix
            gateway_value = config.get("Gateway")
            gateway = gateway_value[0] if isinstance(gateway_value, list) and gateway_value else gateway_value
            dns = tuple(str(item) for item in _as_list(config.get("DNS")) if item)
            routes = tuple(details["routes"])
            neighbors = tuple(
                Neighbor(
                    ip=str(item.get("IPAddress")),
                    mac=(str(item.get("LinkLayerAddress")).replace("-", ":").lower() if item.get("LinkLayerAddress") else None),
                    state=(str(item.get("State")) if item.get("State") is not None else None),
                    interface=item.get("InterfaceAlias"),
                )
                for item in details["neighbors"]
                if item.get("IPAddress")
            )
        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError, json.JSONDecodeError) as exc:
            errors.append(f"windows discovery: {type(exc).__name__}: {exc}")

    if gateway is None:
        gateway = _portable_gateway(runner, timeout)
    if not neighbors:
        neighbors = _portable_neighbors(runner, timeout)

    subnet: str | None = None
    if ipv4 and prefix is not None:
        try:
            subnet = str(ipaddress.ip_network(f"{ipv4}/{prefix}", strict=False))
        except ValueError as exc:
            errors.append(f"subnet: {exc}")
    local_mac = _interface_mac(adapter)
    context = NetworkContext(
        adapter_name=adapter,
        ipv4=ipv4,
        local_mac=local_mac,
        prefix_length=prefix,
        subnet=subnet,
        gateway=gateway,
        dns=dns,
        neighbors=neighbors,
        routes=routes,
        errors=tuple(errors),
    )
    logger.info(
        "network adapter=%s ipv4=%s subnet=%s gateway=%s neighbors=%d errors=%d",
        adapter,
        ipv4,
        subnet,
        gateway,
        len(neighbors),
        len(errors),
    )
    return context
