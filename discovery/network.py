"""Network context discovery with a Windows-rich path and portable fallback."""

from __future__ import annotations

import ipaddress
import json
import platform
import re
import socket
import subprocess
from collections.abc import Callable
from typing import Any

import psutil

from models import Neighbor, NetworkContext

Runner = Callable[[list[str], float], subprocess.CompletedProcess[str]]


def _run(args: list[str], timeout: float) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        args,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        check=False,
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
    # Prefer a physical-looking interface, but never infer router role from it.
    candidates.sort(key=lambda row: ("virtual" in row[0].lower(), "loopback" in row[0].lower()))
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


def _as_list(value: Any) -> list[Any]:
    if value is None:
        return []
    return value if isinstance(value, list) else [value]


def _windows_details(runner: Runner, timeout: float) -> dict[str, Any]:
    script = (
        "$cfg=Get-NetIPConfiguration | Where-Object {$_.IPv4Address -and $_.NetAdapter.Status -eq 'Up'};"
        "$routes=Get-NetRoute -AddressFamily IPv4 | Select-Object DestinationPrefix,NextHop,InterfaceAlias,RouteMetric;"
        "$neighbors=Get-NetNeighbor -AddressFamily IPv4 | Where-Object {$_.IPAddress -notlike '224.*'} | "
        "Select-Object IPAddress,LinkLayerAddress,State,InterfaceAlias;"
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
    chosen = next((c for c in configs if c.get("Gateway")), configs[0] if configs else {})
    return {"config": chosen, "routes": routes, "neighbors": neighbors}


def _portable_gateway(runner: Runner, timeout: float) -> str | None:
    commands = (["ip", "route", "show", "default"], ["route", "-n"])
    for command in commands:
        try:
            result = runner(list(command), timeout)
        except (OSError, subprocess.SubprocessError):
            continue
        match = re.search(r"(?:default\s+via|^0\.0\.0\.0\s+)\s*([0-9.]+)", result.stdout, re.MULTILINE)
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
                    state=item.get("State"),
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
    return NetworkContext(
        adapter_name=adapter,
        ipv4=ipv4,
        prefix_length=prefix,
        subnet=subnet,
        gateway=gateway,
        dns=dns,
        neighbors=neighbors,
        routes=routes,
        errors=tuple(errors),
    )
