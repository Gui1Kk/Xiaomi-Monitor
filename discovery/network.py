"""Network context discovery with a Windows-rich path and portable fallback."""

from __future__ import annotations

import ipaddress
import logging
import platform
import re
import socket
import subprocess
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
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


def _is_private_ipv4(value: Any) -> bool:
    if not isinstance(value, str):
        return False
    try:
        addr = ipaddress.ip_address(value.strip())
    except ValueError:
        return False
    return isinstance(addr, ipaddress.IPv4Address) and addr.is_private and not addr.is_link_local


_DEFAULT_ROUTE = re.compile(
    r"^\s*0\.0\.0\.0\s+0\.0\.0\.0\s+([0-9.]+)\s+([0-9.]+)\s+(\d+)\s*$", re.MULTILINE
)


def _is_ipv4(value: str) -> bool:
    try:
        ipaddress.IPv4Address(value)
    except ValueError:
        return False
    return True


def _dns_servers(ipconfig: str, ipv4: str) -> tuple[str, ...]:
    """DNS servers of the adapter that owns ``ipv4``, in any Windows language."""
    for section in re.split(r"\n(?=\S)", ipconfig):
        if not re.search(rf":\s*{re.escape(ipv4)}(?![0-9.])", section):
            continue
        # A row's value may continue on indented lines without a label. Suffix rows
        # hold names, and IPv6 servers may be mixed in: keep only IPv4 addresses.
        for match in re.finditer(r"DNS[^:\n]*:([^\n]*(?:\n[ \t]+\S+[ \t]*(?=\n|$))*)", section):
            servers = tuple(token for token in match.group(1).split() if _is_ipv4(token))
            if servers:
                return servers
    return ()


def _windows_details(runner: Runner, timeout: float) -> dict[str, Any]:
    """Read routes, ARP and DNS with native tools.

    The Get-Net* cmdlets give the same data but take 2 to 8 seconds on a busy
    computer, long enough to time out and hide the mesh nodes.
    """
    with ThreadPoolExecutor(max_workers=3) as pool:
        route = pool.submit(runner, ["route", "print", "-4"], timeout)
        neighbors = pool.submit(_portable_neighbors, runner, timeout, (["arp", "-a"],))
        adapters = pool.submit(runner, ["ipconfig", "/all"], timeout)
        defaults = [
            {
                "DestinationPrefix": "0.0.0.0/0",
                "NextHop": gateway,
                "InterfaceAddress": interface,
                "RouteMetric": int(metric),
            }
            for gateway, interface, metric in _DEFAULT_ROUTE.findall(route.result().stdout)
        ]
        found = neighbors.result()
        try:
            ipconfig = adapters.result().stdout
        except (OSError, subprocess.SubprocessError):
            ipconfig = ""  # DNS is only informative
    if not defaults:
        raise RuntimeError("no IPv4 default route")
    # A VPN may own a default route too: the router is behind the private one.
    defaults.sort(key=lambda item: (not _is_private_ipv4(item["NextHop"]), item["RouteMetric"]))
    chosen = defaults[0]
    ipv4 = chosen["InterfaceAddress"]
    alias, prefix = next(
        (
            (name, _prefix_from_netmask(address.netmask))
            for name, addresses in psutil.net_if_addrs().items()
            for address in addresses
            if address.address == ipv4
        ),
        (None, None),
    )
    return {
        "config": {
            "Alias": alias,
            "IPv4": ipv4,
            "Prefix": prefix,
            "Gateway": chosen["NextHop"],
            "DNS": _dns_servers(ipconfig, ipv4),
        },
        "routes": defaults,
        "neighbors": found,
    }


def _portable_gateway(runner: Runner, timeout: float) -> str | None:
    if platform.system() == "Windows":
        commands: tuple[list[str], ...] = (["route", "print", "-4"],)
        # Active routes only: persistent ones stay listed while the cable is out.
        pattern = _DEFAULT_ROUTE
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


def _portable_neighbors(
    runner: Runner,
    timeout: float,
    commands: tuple[list[str], ...] = (["ip", "neighbor", "show"], ["arp", "-a"]),
) -> tuple[Neighbor, ...]:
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
            adapter = config["Alias"] or adapter
            ipv4 = config["IPv4"]
            prefix = config["Prefix"] if config["Prefix"] is not None else prefix
            gateway = config["Gateway"]
            dns = config["DNS"]
            routes = tuple(details["routes"])
            neighbors = details["neighbors"]
        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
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
