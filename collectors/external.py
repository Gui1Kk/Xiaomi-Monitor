"""PC-observed latency, loss, jitter and HTTP availability metrics."""

from __future__ import annotations

import asyncio
import contextlib
import ipaddress
import platform
import re
import subprocess
import time
from itertools import pairwise
from typing import Any

import httpx

_HOSTNAME_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9.-]{0,251}[A-Za-z0-9])?$")


def validate_probe_host(host: str) -> str:
    """Validate an IP literal or simple hostname before passing to ping/HTTP."""
    cleaned = host.strip()
    if not cleaned or cleaned.startswith("-"):
        raise ValueError(f"invalid probe host: {host!r}")
    if any(ch.isspace() or ch in {"/", "\\", "?", "#", "@"} for ch in cleaned):
        raise ValueError(f"invalid probe host: {host!r}")
    try:
        address = ipaddress.ip_address(cleaned)
    except ValueError:
        if not _HOSTNAME_RE.fullmatch(cleaned):
            raise ValueError(f"invalid probe host: {host!r}") from None
        return cleaned
    return str(address)


def parse_ping_output(text: str) -> dict[str, float | None]:
    """Parse Windows/Linux ping output in English or Brazilian Portuguese."""
    reply_lines = [line for line in text.splitlines() if re.search(r"\bttl[= ]", line, re.IGNORECASE)]
    timing_text = "\n".join(reply_lines)
    times = [
        float(value.replace(",", "."))
        for value in re.findall(r"[=<]\s*(\d+(?:[.,]\d+)?)\s*ms", timing_text)
    ]
    loss_match = re.search(
        r"\((\d+(?:[.,]\d+)?)%\s*(?:(?:de|of)\s+)?(?:loss|perda|perdidos?)",
        text,
        re.IGNORECASE,
    )
    if not loss_match:
        loss_match = re.search(r"(\d+(?:[.,]\d+)?)%\s*packet loss", text, re.IGNORECASE)
    loss = float(loss_match.group(1).replace(",", ".")) if loss_match else None
    average = sum(times) / len(times) if times else None
    jitter = (
        sum(abs(right - left) for left, right in pairwise(times)) / (len(times) - 1)
        if len(times) > 1
        else None
    )
    return {"ping_ms": average, "packet_loss_percent": loss, "jitter_ms": jitter}


class ExternalMetricsCollector:
    def __init__(self, *, ping_count: int = 4, timeout: float = 2.0) -> None:
        self.ping_count = max(1, min(ping_count, 10))
        self.timeout = timeout

    async def _ping(self, host: str, count: int | None = None) -> dict[str, float | None]:
        validated = validate_probe_host(host)
        ping_count = count or self.ping_count
        if platform.system() == "Windows":
            command = ["ping", "-n", str(ping_count), "-w", str(int(self.timeout * 1000)), validated]
        else:
            command = ["ping", "-c", str(ping_count), "-W", str(max(1, int(self.timeout))), validated]
        process: asyncio.subprocess.Process | None = None
        try:
            process = await asyncio.create_subprocess_exec(
                *command,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                # Windowed EXE: hide the console window ping would otherwise flash.
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            stdout, _stderr = await asyncio.wait_for(
                process.communicate(), timeout=self.timeout * ping_count + 1.0
            )
        except TimeoutError:
            if process is not None and process.returncode is None:
                process.kill()
                with contextlib.suppress(OSError, ProcessLookupError):
                    await process.wait()
            return {"ping_ms": None, "packet_loss_percent": None, "jitter_ms": None}
        except OSError:
            return {"ping_ms": None, "packet_loss_percent": None, "jitter_ms": None}
        encoding = "oem" if platform.system() == "Windows" else "utf-8"
        text = stdout.decode(encoding, errors="replace")
        return parse_ping_output(text)

    async def _http(self, host: str) -> dict[str, Any | None]:
        validated = validate_probe_host(host)
        url_host = f"[{validated}]" if ":" in validated else validated
        async with httpx.AsyncClient(verify=False, trust_env=False) as client:
            for scheme in ("http", "https"):
                started = time.perf_counter()
                try:
                    response = await client.get(
                        f"{scheme}://{url_host}/", timeout=self.timeout, follow_redirects=False
                    )
                except httpx.HTTPError:
                    continue
                return {
                    "http_response_ms": (time.perf_counter() - started) * 1000.0,
                    "http_status": response.status_code,
                    "http_scheme": scheme,
                }
        return {"http_response_ms": None, "http_status": None, "http_scheme": None}

    async def collect(self, host: str, *, quick: bool = False) -> dict[str, Any | None]:
        """``quick`` sends two pings instead of a full round, for the first screen."""
        validated = validate_probe_host(host)
        ping, http = await asyncio.gather(self._ping(validated, 2 if quick else None), self._http(validated))
        return {**ping, **http, "available": bool(ping["ping_ms"] is not None or http["http_status"] is not None)}
