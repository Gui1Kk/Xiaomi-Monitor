"""PC-observed latency, loss, jitter and HTTP availability metrics."""

from __future__ import annotations

import asyncio
import platform
import re
import subprocess
import time
from itertools import pairwise
from typing import Any

import httpx


def parse_ping_output(text: str) -> dict[str, float | None]:
    """Parse Windows/Linux ping output in English or Brazilian Portuguese."""
    reply_lines = [line for line in text.splitlines() if re.search(r"\bttl[= ]", line, re.IGNORECASE)]
    timing_text = "\n".join(reply_lines) if reply_lines else text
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

    async def _ping(self, host: str) -> dict[str, float | None]:
        if platform.system() == "Windows":
            command = ["ping", "-n", str(self.ping_count), "-w", str(int(self.timeout * 1000)), host]
        else:
            command = ["ping", "-c", str(self.ping_count), "-W", str(max(1, int(self.timeout))), host]
        try:
            process = await asyncio.create_subprocess_exec(
                *command,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                # Windowed EXE: hide the console window ping would otherwise flash.
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            stdout, _stderr = await asyncio.wait_for(
                process.communicate(), timeout=self.timeout * self.ping_count + 1.0
            )
        except (TimeoutError, OSError):
            return {"ping_ms": None, "packet_loss_percent": None, "jitter_ms": None}
        text = stdout.decode(errors="replace")
        return parse_ping_output(text)

    async def _http(self, host: str) -> dict[str, Any | None]:
        async with httpx.AsyncClient(verify=False, trust_env=False) as client:
            for scheme in ("http", "https"):
                started = time.perf_counter()
                try:
                    response = await client.get(
                        f"{scheme}://{host}/", timeout=self.timeout, follow_redirects=False
                    )
                except httpx.HTTPError:
                    continue
                return {
                    "http_response_ms": (time.perf_counter() - started) * 1000.0,
                    "http_status": response.status_code,
                    "http_scheme": scheme,
                }
        return {"http_response_ms": None, "http_status": None, "http_scheme": None}

    async def collect(self, host: str) -> dict[str, Any | None]:
        ping, http = await asyncio.gather(self._ping(host), self._http(host))
        return {**ping, **http, "available": bool(ping["ping_ms"] is not None or http["http_status"] is not None)}
