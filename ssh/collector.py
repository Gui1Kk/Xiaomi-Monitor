"""Optional Paramiko collector restricted to a fixed read-only command catalogue."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import logging
import math
import re
import socket
import threading
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

logger = logging.getLogger("xiaomi_mesh_monitor.api")


class SshUnavailable(RuntimeError):
    pass


def _fingerprint(key: Any) -> str:
    digest = hashlib.sha256(key.asbytes()).digest()
    return "SHA256:" + base64.b64encode(digest).decode("ascii").rstrip("=")


def _fetch_fingerprint_sync(host: str, timeout: float) -> str:
    try:
        import paramiko
    except ImportError as exc:
        raise SshUnavailable("Paramiko is not installed") from exc
    transport = None
    connection = None
    try:
        connection = socket.create_connection((host, 22), timeout=timeout)
        transport = paramiko.Transport(connection)
        transport.start_client(timeout=timeout)
        key = transport.get_remote_server_key()
        return _fingerprint(key)
    except Exception as exc:
        raise SshUnavailable(f"SSH host-key probe failed: {type(exc).__name__}") from exc
    finally:
        if transport is not None:
            transport.close()
        elif connection is not None:
            connection.close()


async def fetch_host_fingerprint(host: str, *, timeout: float = 4.0) -> str:
    return await asyncio.to_thread(_fetch_fingerprint_sync, host, timeout)


READ_ONLY_COMMANDS: dict[str, str] = {
    "cpuinfo": "cat /proc/cpuinfo 2>/dev/null",
    "meminfo": "cat /proc/meminfo 2>/dev/null",
    "loadavg": "cat /proc/loadavg 2>/dev/null",
    # CPU utilization needs two counters over an interval. /proc/loadavg is a
    # scheduler load average and must not be presented as CPU percentage.
    "cpu_stat": "echo SNAPSHOT:1; head -n 1 /proc/stat 2>/dev/null; sleep 1; echo SNAPSHOT:2; head -n 1 /proc/stat 2>/dev/null",
    "uptime": "cat /proc/uptime 2>/dev/null",
    "netdev": "cat /proc/net/dev 2>/dev/null",
    "mtd": "cat /proc/mtd 2>/dev/null",
    "interrupts": "cat /proc/interrupts 2>/dev/null",
    "disk": "df -h 2>/dev/null",
    "free": "free 2>/dev/null",
    "top": "top -bn1 2>/dev/null | head -n 80",
    "ip_addr": "ip addr 2>/dev/null",
    "ip_link": "ip -s link 2>/dev/null",
    "ip_route": "ip route 2>/dev/null",
    "mount": "mount 2>/dev/null",
    "thermal": "for z in /sys/class/thermal/thermal_zone*; do [ -d \"$z\" ] || continue; echo ZONE:$z; for f in \"$z\"/type \"$z\"/temp \"$z\"/mode \"$z\"/policy \"$z\"/trip_point_*_temp \"$z\"/trip_point_*_type; do [ -r \"$f\" ] && echo \"${f##*/}=$(cat \"$f\")\"; done; done",
    "cooling": "for z in /sys/class/thermal/cooling_device*; do [ -d \"$z\" ] || continue; echo DEVICE:$z; for f in type cur_state max_state; do [ -r \"$z/$f\" ] && echo $f=$(cat \"$z/$f\"); done; done",
    "cpufreq": r"find /sys/devices/system/cpu -path '*cpufreq*' -type f \( -name 'scaling_cur_freq' -o -name 'scaling_min_freq' -o -name 'scaling_max_freq' -o -name 'cpuinfo_min_freq' -o -name 'cpuinfo_max_freq' -o -name 'scaling_governor' -o -name 'time_in_state' \) -exec sh -c 'echo FILE:$1; cat \"$1\"' _ {} \; 2>/dev/null",
    "kernel_thermal": "dmesg 2>/dev/null | grep -Ei 'thermal|thrott|overheat|temperature|cooling|cpufreq|tsens' | tail -n 300",
    "driver_stats": "for d in /sys/class/net/*; do i=${d##*/}; command -v ethtool >/dev/null 2>&1 && { echo INTERFACE:$i; ethtool -S \"$i\" 2>/dev/null; }; done",
}


@dataclass(frozen=True, slots=True)
class SshCredentials:
    username: str
    password: str | None = field(default=None, repr=False)
    key_filename: str | None = None


class SshCollector:
    def __init__(
        self,
        host: str,
        credentials: SshCredentials,
        *,
        expected_fingerprint: str,
        timeout: float = 4.0,
    ) -> None:
        self.host = host
        self.credentials = credentials
        self.expected_fingerprint = expected_fingerprint
        self.timeout = timeout
        self._cancel_event = threading.Event()
        self._done_event = threading.Event()
        self._client_lock = threading.Lock()
        self._active_client: Any | None = None

    @property
    def is_closed(self) -> bool:
        return self._done_event.is_set()

    def cancel(self) -> None:
        """Cancel collection and close the active Paramiko client, if any."""
        self._cancel_event.set()
        with self._client_lock:
            client = self._active_client
            self.credentials = SshCredentials(username="")
        if client is not None:
            try:
                client.close()
            except Exception as exc:  # noqa: BLE001 - best-effort shutdown boundary
                logger.debug(
                    "SSH client close during cancellation failed: %s",
                    type(exc).__name__,
                )

    async def wait_closed(self, *, timeout: float) -> bool:
        return await asyncio.to_thread(self._done_event.wait, timeout)

    async def collect(self) -> tuple[dict[str, str | None], tuple[str, ...]]:
        return await asyncio.to_thread(self._collect_sync)

    def _collect_sync(self) -> tuple[dict[str, str | None], tuple[str, ...]]:
        client: Any | None = None
        results: dict[str, str | None] = {}
        errors: list[str] = []
        try:
            if self._cancel_event.is_set():
                raise SshUnavailable("SSH collection cancelled")
            try:
                import paramiko
            except ImportError as exc:
                raise SshUnavailable("Paramiko is not installed") from exc
            collector = self

            class EphemeralFingerprintPolicy(paramiko.MissingHostKeyPolicy):
                def missing_host_key(self, client: Any, hostname: str, key: Any) -> None:
                    actual = _fingerprint(key)
                    if actual != collector.expected_fingerprint:
                        raise paramiko.SSHException(
                            "SSH host fingerprint changed or was not approved"
                        )
                    # Returning accepts this key only for this client instance.
                    # Nothing is written to known_hosts.

            client = paramiko.SSHClient()
            client.set_missing_host_key_policy(EphemeralFingerprintPolicy())
            with self._client_lock:
                self._active_client = client
            if self._cancel_event.is_set():
                raise SshUnavailable("SSH collection cancelled")
            client.connect(
                self.host,
                username=self.credentials.username,
                password=self.credentials.password,
                key_filename=self.credentials.key_filename,
                timeout=self.timeout,
                banner_timeout=self.timeout,
                auth_timeout=self.timeout,
                look_for_keys=False,
                allow_agent=False,
            )
            for name, command in READ_ONLY_COMMANDS.items():
                if self._cancel_event.is_set():
                    raise SshUnavailable("SSH collection cancelled")
                try:
                    _stdin, stdout, stderr = client.exec_command(command, timeout=self.timeout)
                    output = stdout.read(1_000_000).decode("utf-8", errors="replace").strip()
                    error = stderr.read(32_000).decode("utf-8", errors="replace").strip()
                    results[name] = output or None
                    if error and not output:
                        errors.append(f"{name}: command unavailable or denied")
                except Exception as exc:  # isolate optional commands
                    if self._cancel_event.is_set():
                        raise SshUnavailable("SSH collection cancelled") from exc
                    results[name] = None
                    errors.append(f"{name}: {type(exc).__name__}")
        except SshUnavailable:
            raise
        except Exception as exc:
            if self._cancel_event.is_set():
                raise SshUnavailable("SSH collection cancelled") from exc
            raise SshUnavailable(f"SSH connection failed: {type(exc).__name__}") from exc
        finally:
            try:
                if client is not None:
                    client.close()
            except Exception as exc:  # noqa: BLE001 - shutdown must still signal completion
                logger.debug("SSH client final close failed: %s", type(exc).__name__)
            finally:
                with self._client_lock:
                    self._active_client = None
                    self.credentials = SshCredentials(username="")
                self._done_event.set()
        return results, tuple(errors)


def normalize_ssh_metrics(results: Mapping[str, str | None]) -> dict[str, Any | None]:
    """Project read-only Linux/OpenWrt output into the canonical metric schema."""

    metrics: dict[str, Any | None] = {
        "ssh_available": True,
        "cpu_load_percent": None,
        # Compatibility alias for snapshots written before cpu_load_percent
        # became canonical. New consumers must use the percentage field.
        "cpu_load": None,
        "load_average_1m": None,
        "memory_total_bytes": None,
        "memory_used_bytes": None,
        "memory_usage_percent": None,
        "uptime_s": None,
        "temperature_c": None,
        "thermal_trip_points_c": [],
        "thermal_zones": (),
        "cooling_states": [],
        "cpu_frequency_hz": None,
        "cpu_max_frequency_hz": None,
        "thermal_log": results.get("kernel_thermal"),
        "storage_df": results.get("disk"),
    }

    loadavg = results.get("loadavg") or ""
    load_match = re.match(r"\s*(\d+(?:\.\d+)?)", loadavg)
    if load_match:
        metrics["load_average_1m"] = float(load_match.group(1))

    cpu_samples = _parse_cpu_stat_samples(results.get("cpu_stat") or "")
    if len(cpu_samples) >= 2:
        first_total, first_idle = cpu_samples[-2]
        last_total, last_idle = cpu_samples[-1]
        total_delta = last_total - first_total
        idle_delta = last_idle - first_idle
        if total_delta > 0 and 0 <= idle_delta <= total_delta:
            cpu_percent = (total_delta - idle_delta) / total_delta * 100
            metrics["cpu_load_percent"] = cpu_percent
            metrics["cpu_load"] = cpu_percent / 100
    cores = len(re.findall(r"(?m)^processor\s*:", results.get("cpuinfo") or ""))
    if metrics["cpu_load_percent"] is None and metrics["load_average_1m"] is not None and cores:
        # shortcut: 1-minute load per core approximates utilisation when /proc/stat is unavailable.
        cpu_percent = min(100.0, metrics["load_average_1m"] / cores * 100)
        metrics["cpu_load_percent"] = cpu_percent
        metrics["cpu_load"] = cpu_percent / 100

    meminfo = results.get("meminfo") or ""
    memory: dict[str, int] = {}
    for name, value in re.findall(r"(?m)^([A-Za-z_()]+):\s*(\d+)\s*kB", meminfo):
        memory[name] = int(value) * 1024
    total = memory.get("MemTotal")
    available = memory.get("MemAvailable", memory.get("MemFree"))
    if total is not None:
        metrics["memory_total_bytes"] = total
        if available is not None:
            used = max(0, total - available)
            metrics["memory_used_bytes"] = used
            metrics["memory_usage_percent"] = used / total * 100 if total else None

    uptime_match = re.match(r"\s*(\d+(?:\.\d+)?)", results.get("uptime") or "")
    if uptime_match:
        metrics["uptime_s"] = float(uptime_match.group(1))

    thermal_zones = _parse_thermal_zones(results.get("thermal") or "")
    metrics["thermal_zones"] = thermal_zones
    temperatures = [
        float(zone["temperature_c"])
        for zone in thermal_zones
        if zone["temperature_c"] is not None
    ]
    trip_points = [
        float(value)
        for zone in thermal_zones
        for value in zone["thermal_trip_points_c"]
    ]
    if temperatures:
        metrics["temperature_c"] = max(temperatures)
    metrics["thermal_trip_points_c"] = trip_points

    metrics["cooling_states"] = [
        int(value)
        for value in re.findall(r"(?m)^cur_state=(\d+)$", results.get("cooling") or "")
    ]

    current_frequencies: list[float] = []
    maximum_frequencies: list[float] = []
    active_name: str | None = None
    for line in (results.get("cpufreq") or "").splitlines():
        if line.startswith("FILE:"):
            active_name = line.rsplit("/", 1)[-1]
            continue
        if active_name and re.fullmatch(r"\d+", line.strip()):
            value_hz = float(line.strip()) * 1_000
            if active_name == "scaling_cur_freq":
                current_frequencies.append(value_hz)
            elif active_name in {"scaling_max_freq", "cpuinfo_max_freq"}:
                maximum_frequencies.append(value_hz)
            active_name = None
    if current_frequencies:
        metrics["cpu_frequency_hz"] = sum(current_frequencies) / len(current_frequencies)
    if maximum_frequencies:
        metrics["cpu_max_frequency_hz"] = max(maximum_frequencies)
    return metrics


def _parse_cpu_stat_samples(output: str) -> list[tuple[int, int]]:
    samples: list[tuple[int, int]] = []
    for line in output.splitlines():
        fields = line.split()
        if not fields or fields[0] != "cpu" or len(fields) < 5:
            continue
        try:
            counters = [int(value) for value in fields[1:]]
        except ValueError:
            continue
        total = sum(counters)
        idle = counters[3] + (counters[4] if len(counters) > 4 else 0)
        samples.append((total, idle))
    return samples


def _thermal_value(value: str) -> float | None:
    try:
        number = float(value)
    except ValueError:
        return None
    if not math.isfinite(number):
        return None
    if abs(number) > 1_000:
        number /= 1_000
    return number


def _parse_thermal_zones(output: str) -> tuple[dict[str, Any], ...]:
    zones: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None
    for line in output.splitlines():
        if line.startswith("ZONE:"):
            if current is not None:
                zones.append(current)
            current = {
                "name": line.removeprefix("ZONE:").strip(),
                "temperature_c": None,
                "thermal_trip_points_c": [],
            }
            continue
        if "=" not in line:
            continue
        if current is None:
            # Output without ZONE: headers (single-zone firmware) still carries readings.
            current = {"name": "thermal_zone", "temperature_c": None, "thermal_trip_points_c": []}
        name, raw_value = line.split("=", 1)
        value = _thermal_value(raw_value.strip())
        if name == "temp" and value is not None:
            current["temperature_c"] = value
        elif (
            re.fullmatch(r"trip_point_\d+_temp", name)
            and value is not None
            and value > 0
        ):
            current["thermal_trip_points_c"].append(value)
    if current is not None:
        zones.append(current)
    return tuple(
        {
            "name": str(zone["name"]),
            "temperature_c": zone["temperature_c"],
            "thermal_trip_points_c": tuple(zone["thermal_trip_points_c"]),
        }
        for zone in zones
    )
