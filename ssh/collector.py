"""Optional Paramiko collector restricted to a fixed read-only command catalogue."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass


class SshUnavailable(RuntimeError):
    pass


READ_ONLY_COMMANDS: dict[str, str] = {
    "cpuinfo": "cat /proc/cpuinfo 2>/dev/null",
    "meminfo": "cat /proc/meminfo 2>/dev/null",
    "loadavg": "cat /proc/loadavg 2>/dev/null",
    "uptime": "cat /proc/uptime 2>/dev/null",
    "netdev": "cat /proc/net/dev 2>/dev/null",
    "mtd": "cat /proc/mtd 2>/dev/null",
    "interrupts": "cat /proc/interrupts 2>/dev/null",
    "disk": "df -h 2>/dev/null",
    "free": "free 2>/dev/null",
    "ip_addr": "ip addr 2>/dev/null",
    "ip_link": "ip -s link 2>/dev/null",
    "ip_route": "ip route 2>/dev/null",
    "mount": "mount 2>/dev/null",
    "thermal": "for z in /sys/class/thermal/thermal_zone*; do [ -d \"$z\" ] || continue; echo ZONE:$z; for f in type temp mode policy trip_point_*_temp trip_point_*_type; do [ -r \"$z/$f\" ] && echo $f=$(cat \"$z/$f\"); done; done",
    "cooling": "for z in /sys/class/thermal/cooling_device*; do [ -d \"$z\" ] || continue; echo DEVICE:$z; for f in type cur_state max_state; do [ -r \"$z/$f\" ] && echo $f=$(cat \"$z/$f\"); done; done",
    "cpufreq": r"find /sys/devices/system/cpu -path '*cpufreq*' -type f \( -name 'scaling_cur_freq' -o -name 'scaling_min_freq' -o -name 'scaling_max_freq' -o -name 'cpuinfo_min_freq' -o -name 'cpuinfo_max_freq' -o -name 'scaling_governor' -o -name 'time_in_state' \) -exec sh -c 'echo FILE:$1; cat \"$1\"' _ {} \; 2>/dev/null",
    "kernel_thermal": "dmesg 2>/dev/null | grep -Ei 'thermal|thrott|overheat|temperature|cooling|cpufreq|tsens' | tail -n 300",
}


@dataclass(frozen=True, slots=True)
class SshCredentials:
    username: str
    password: str | None = None
    key_filename: str | None = None


class SshCollector:
    def __init__(self, host: str, credentials: SshCredentials, *, timeout: float = 4.0) -> None:
        self.host = host
        self.credentials = credentials
        self.timeout = timeout

    async def collect(self) -> tuple[dict[str, str | None], tuple[str, ...]]:
        return await asyncio.to_thread(self._collect_sync)

    def _collect_sync(self) -> tuple[dict[str, str | None], tuple[str, ...]]:
        try:
            import paramiko
        except ImportError as exc:
            raise SshUnavailable("Paramiko is not installed") from exc
        client = paramiko.SSHClient()
        # Trust is kept only in this ephemeral client: no known-hosts file is
        # loaded or saved, so collection does not modify the workstation.
        client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        results: dict[str, str | None] = {}
        errors: list[str] = []
        try:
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
                try:
                    _stdin, stdout, stderr = client.exec_command(command, timeout=self.timeout)
                    output = stdout.read(1_000_000).decode("utf-8", errors="replace").strip()
                    error = stderr.read(32_000).decode("utf-8", errors="replace").strip()
                    results[name] = output or None
                    if error and not output:
                        errors.append(f"{name}: command unavailable or denied")
                except Exception as exc:  # noqa: BLE001 - isolate optional commands
                    results[name] = None
                    errors.append(f"{name}: {type(exc).__name__}")
        except Exception as exc:
            raise SshUnavailable(f"SSH connection failed: {type(exc).__name__}") from exc
        finally:
            client.close()
        return results, tuple(errors)
