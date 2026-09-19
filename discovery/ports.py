"""Short, passive TCP connection probes."""

from __future__ import annotations

import asyncio
import errno

from models import PortStatus


async def probe_port(host: str, port: int, *, timeout: float = 0.8) -> PortStatus:
    try:
        _reader, writer = await asyncio.wait_for(asyncio.open_connection(host, port), timeout)
    except TimeoutError:
        return PortStatus.UNKNOWN
    except ConnectionRefusedError:
        return PortStatus.CLOSED
    except OSError as exc:
        if exc.errno in {errno.ECONNREFUSED, errno.WSAECONNREFUSED if hasattr(errno, "WSAECONNREFUSED") else -1}:
            return PortStatus.CLOSED
        return PortStatus.UNKNOWN
    writer.close()
    try:
        await writer.wait_closed()
    except OSError:
        pass
    return PortStatus.OPEN


async def probe_ports(
    host: str, ports: tuple[int, ...] = (22, 23, 80, 443), *, timeout: float = 0.8
) -> dict[int, PortStatus]:
    states = await asyncio.gather(*(probe_port(host, port, timeout=timeout) for port in ports))
    return dict(zip(ports, states, strict=True))
