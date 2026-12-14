from __future__ import annotations

import asyncio
import sys
import threading
from types import SimpleNamespace

import pytest

import diagnostics.service as service_module
from collectors.api import ApiCollector, CollectorEndpoint
from diagnostics.service import MonitorService
from models import MonitorState, NetworkContext, PortStatus, RouterSnapshot
from ssh.collector import SshCollector, SshCredentials, SshUnavailable


def test_endpoint_diagnostic_preserves_per_endpoint_auth_mode(tmp_path, monkeypatch) -> None:
    fallback = "/cgi-bin/luci/api/misystem/topo_graph"
    collector = ApiCollector(
        "mesh",
        (
            "/api/xqnetwork/topo_graph",
            CollectorEndpoint(fallback, authenticated=False),
        ),
        {"mesh_topology": ("topo",)},
    )

    class Client:
        authenticated = True

        def __init__(self) -> None:
            self.calls: list[tuple[str, bool]] = []

        async def get_json(self, path: str, *, authenticated: bool = True):
            self.calls.append((path, authenticated))
            if path != fallback:
                raise RuntimeError("unsupported")
            return {"topo": {"routers": []}}

    async def scenario() -> tuple[dict, Client]:
        service = MonitorService(tmp_path / "history.db")
        service.state = MonitorState(
            network=NetworkContext(),
            routers=(RouterSnapshot(ip="192.168.31.1"),),
        )
        client = Client()
        service._clients["192.168.31.1"] = client  # type: ignore[assignment]
        monkeypatch.setattr(service_module, "DEFAULT_COLLECTORS", (collector,))
        try:
            return await service.test_read_only_endpoints(), client
        finally:
            service._clients.clear()
            await service.close()

    report, client = asyncio.run(scenario())

    assert report["192.168.31.1"]["endpoints"]["mesh"]["status"] == "OK"
    assert client.calls[-1] == (fallback, False)


def test_ssh_collector_cancel_closes_active_client(monkeypatch) -> None:
    started = threading.Event()
    closed = threading.Event()

    class MissingHostKeyPolicy:
        pass

    class FakeClient:
        def set_missing_host_key_policy(self, _policy) -> None:
            return None

        def connect(self, *_args, **_kwargs) -> None:
            started.set()
            closed.wait(2.0)
            raise OSError("closed")

        def close(self) -> None:
            closed.set()

    fake_paramiko = SimpleNamespace(
        MissingHostKeyPolicy=MissingHostKeyPolicy,
        SSHClient=FakeClient,
        SSHException=RuntimeError,
    )
    monkeypatch.setitem(sys.modules, "paramiko", fake_paramiko)

    async def scenario() -> None:
        collector = SshCollector(
            "192.168.31.1",
            SshCredentials("root", "memory-only"),
            expected_fingerprint="SHA256:test",
            timeout=0.2,
        )
        task = asyncio.create_task(collector.collect())
        assert await asyncio.to_thread(started.wait, 1.0)
        collector.cancel()
        with pytest.raises(SshUnavailable):
            await asyncio.wait_for(task, 1.0)
        assert await collector.wait_closed(timeout=1.0)
        assert closed.is_set()

    asyncio.run(scenario())


def test_service_close_cancels_and_waits_for_active_ssh(tmp_path, monkeypatch) -> None:
    instances: list[object] = []

    class FakeCollector:
        def __init__(self, *_args, **_kwargs) -> None:
            self.started = asyncio.Event()
            self.released = asyncio.Event()
            self.cancelled = False
            instances.append(self)

        @property
        def is_closed(self) -> bool:
            return self.released.is_set()

        async def collect(self):
            self.started.set()
            await self.released.wait()
            return {}, ()

        def cancel(self) -> None:
            self.cancelled = True
            self.released.set()

        async def wait_closed(self, *, timeout: float) -> bool:
            await asyncio.wait_for(self.released.wait(), timeout)
            return True

    monkeypatch.setattr(service_module, "SshCollector", FakeCollector)

    async def scenario() -> None:
        service = MonitorService(tmp_path / "history.db")
        service.state = MonitorState(
            network=NetworkContext(),
            routers=(
                RouterSnapshot(
                    ip="192.168.31.1",
                    ports={22: PortStatus.OPEN},
                ),
            ),
        )
        task = asyncio.create_task(
            service.collect_ssh(
                "192.168.31.1",
                "root",
                "memory-only",
                "SHA256:test",
            )
        )
        while not instances:
            await asyncio.sleep(0)
        collector = instances[0]
        await collector.started.wait()  # type: ignore[attr-defined]
        await service.close()
        assert collector.cancelled is True  # type: ignore[attr-defined]
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(scenario())
