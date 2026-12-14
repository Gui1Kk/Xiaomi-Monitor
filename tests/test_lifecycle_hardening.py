from __future__ import annotations

import asyncio
from types import SimpleNamespace

import httpx
import pytest

import diagnostics.service as service_module
import xiaomi_mesh_monitor.ui.main_window as main_window_module
from diagnostics.service import MonitorService
from discovery.routers import RouterDiscovery
from miwifi.auth import AuthAlgorithm, AuthenticationError, AuthResult
from miwifi.client import MiWifiClient
from models import MonitorState, NetworkContext, PortStatus, RouterRole, RouterSnapshot
from xiaomi_mesh_monitor.ui.main_window import MainWindow


def _discovery(ip: str = "192.168.31.1") -> RouterDiscovery:
    return RouterDiscovery(
        ip=ip,
        info={"model": "BE3600"},
        working_paths=("/api/xqsystem/init_info",),
        role=RouterRole.UNKNOWN,
        role_evidence=("test fixture",),
        source="test",
        scheme="http",
    )


def test_authentication_modal_blocks_timer_refresh_until_it_closes(monkeypatch) -> None:
    submitted: list[str] = []

    class Bridge:
        def submit(self, operation: str, _function) -> None:
            submitted.append(operation)

    class Window:
        busy = False
        bridge = Bridge()
        service = SimpleNamespace(refresh=lambda: None, reauthenticate=lambda *_args: None)

        def _set_busy(self, busy: bool, _message: str) -> None:
            self.busy = busy

    window = Window()

    def prompt(*_args, **_kwargs):
        MainWindow.refresh(window)  # type: ignore[arg-type]
        return "", False

    monkeypatch.setattr(main_window_module.QInputDialog, "getText", prompt)

    MainWindow.authenticate(window, "192.168.31.1")  # type: ignore[arg-type]

    assert submitted == []
    assert window.busy is False


def test_concurrent_explicit_authentication_uses_one_owned_client(tmp_path, monkeypatch) -> None:
    instances: list[object] = []

    class Client:
        def __init__(self, *_args, **_kwargs) -> None:
            self.passwords: list[str] = []
            self.closed = False
            instances.append(self)

        async def authenticate(self, password: str) -> None:
            self.passwords.append(password)
            await asyncio.sleep(0.01)

        async def close(self) -> None:
            self.closed = True

    monkeypatch.setattr(service_module, "MiWifiClient", Client)

    async def scenario() -> tuple[list[str], bool]:
        service = MonitorService(tmp_path / "history.sqlite3")
        service._discoveries["192.168.31.1"] = _discovery()
        await asyncio.gather(
            service.reauthenticate("192.168.31.1", "first"),
            service.reauthenticate("192.168.31.1", "second"),
        )
        client = service._clients["192.168.31.1"]
        passwords = list(client.passwords)  # type: ignore[attr-defined]
        await service.close()
        return passwords, client.closed  # type: ignore[attr-defined]

    passwords, closed = asyncio.run(scenario())

    assert len(instances) == 1
    assert passwords == ["first", "second"]
    assert closed is True


def test_client_close_cancels_inflight_shielded_session_renewal() -> None:
    renewal_started = asyncio.Event()
    renewal_cancelled = asyncio.Event()

    class Authenticator:
        async def authenticate(self, _password: str, _init_info: object) -> AuthResult:
            renewal_started.set()
            try:
                await asyncio.Event().wait()
            finally:
                renewal_cancelled.set()

    async def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"code": 401})

    async def scenario() -> None:
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
            client = MiWifiClient(
                "http://router",
                {"newEncryptMode": 1},
                client=http,
                password_provider=lambda: "memory-only",
            )
            client._authenticator = Authenticator()  # type: ignore[assignment]
            client._stok = "expired"
            request = asyncio.create_task(client.get_json("/api/misystem/status"))
            await asyncio.wait_for(renewal_started.wait(), 1.0)
            await client.close()
            assert await asyncio.wait_for(renewal_cancelled.wait(), 1.0)
            result = await asyncio.gather(request, return_exceptions=True)
            assert isinstance(result[0], asyncio.CancelledError)

    asyncio.run(scenario())


def test_failed_automatic_renewal_is_not_retried_until_explicit_login() -> None:
    class Authenticator:
        def __init__(self) -> None:
            self.calls = 0

        async def authenticate(self, _password: str, _init_info: object) -> AuthResult:
            self.calls += 1
            if self.calls == 1:
                return AuthResult("expired", AuthAlgorithm.SHA256)
            raise AuthenticationError("rejected")

    async def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"code": 401})

    async def scenario() -> tuple[int, list[BaseException]]:
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
            client = MiWifiClient(
                "http://router",
                {"newEncryptMode": 1},
                client=http,
                password_provider=lambda: "memory-only",
            )
            authenticator = Authenticator()
            client._authenticator = authenticator  # type: ignore[assignment]
            await client.authenticate("memory-only")
            failures: list[BaseException] = []
            for _ in range(2):
                with pytest.raises(AuthenticationError) as captured:
                    await client.get_json("/api/misystem/status")
                failures.append(captured.value)
            await client.close()
            return authenticator.calls, failures

    calls, failures = asyncio.run(scenario())

    assert calls == 2
    assert failures[0] is failures[1]


def test_service_close_cleans_every_resource_and_reports_ssh_timeout(tmp_path) -> None:
    class Client:
        def __init__(self, *, fail: bool) -> None:
            self.fail = fail
            self.closed = False

        async def close(self) -> None:
            self.closed = True
            if self.fail:
                raise RuntimeError("close failed")

    class HangingSsh:
        is_closed = False

        def __init__(self) -> None:
            self.cancelled = False
            self.waited = False

        def cancel(self) -> None:
            self.cancelled = True

        async def wait_closed(self, *, timeout: float) -> bool:
            assert timeout > 0
            self.waited = True
            return False

    async def scenario() -> tuple[MonitorService, list[Client], HangingSsh, bool]:
        service = MonitorService(tmp_path / "history.sqlite3", request_timeout=0.01)
        clients = [Client(fail=True), Client(fail=False)]
        service._clients = {"192.168.31.1": clients[0], "192.168.31.2": clients[1]}  # type: ignore[assignment]
        service._passwords = {"192.168.31.1": "memory-only"}
        service._collector_last_run = {"192.168.31.1": {"system": 1.0}}
        ssh = HangingSsh()
        service._active_ssh.add(ssh)  # type: ignore[arg-type]
        store_closed = False
        original_close = service.store.close

        def close_store() -> None:
            nonlocal store_closed
            store_closed = True
            original_close()

        service.store.close = close_store  # type: ignore[method-assign]
        with pytest.raises(BaseExceptionGroup) as captured:
            await service.close()
        assert any(isinstance(item, TimeoutError) for item in captured.value.exceptions)
        return service, clients, ssh, store_closed

    service, clients, ssh, store_closed = asyncio.run(scenario())

    assert all(client.closed for client in clients)
    assert ssh.cancelled and ssh.waited
    assert store_closed
    assert service._clients == {}
    assert service._passwords == {}
    assert service._collector_last_run == {}
    assert service._active_ssh == set()


def test_failed_collector_invalidates_its_values_and_error_survives_not_due_refresh(
    tmp_path, monkeypatch
) -> None:
    responses = iter(
        (
            ({"temperature_c": None}, ("system: endpoint unavailable",)),
            ({}, ()),
        )
    )

    async def collect_all(*_args, **_kwargs):
        return next(responses)

    class External:
        async def collect(self, _host: str):
            return {"available": True}

    monkeypatch.setattr(service_module, "collect_all", collect_all)

    async def scenario() -> tuple[RouterSnapshot, RouterSnapshot]:
        service = MonitorService(tmp_path / "history.sqlite3")
        ip = "192.168.31.1"
        service._discoveries[ip] = _discovery(ip)
        service._clients[ip] = SimpleNamespace(authenticated=True)  # type: ignore[assignment]
        service._external = External()  # type: ignore[assignment]
        previous = RouterSnapshot(
            ip=ip,
            metrics={"temperature_c": 72.0, "uptime_s": 10},
            errors=("discovery warning",),
        )
        first = await service._refresh_one(previous)
        second = await service._refresh_one(first)
        service._clients.clear()
        await service.close()
        return first, second

    first, second = asyncio.run(scenario())

    assert first.metrics["temperature_c"] is None
    assert first.thermal.temperature_c is None
    assert "system: endpoint unavailable" in first.errors
    assert "system: endpoint unavailable" in second.errors


def test_expired_ssh_metrics_stop_counting_as_current_thermal_evidence(
    tmp_path, monkeypatch
) -> None:
    clock = [100.0]

    class Collector:
        is_closed = True

        def __init__(self, *_args, **_kwargs) -> None:
            pass

        async def collect(self):
            return (
                {
                    "thermal": "temp=82000\ntrip_point_0_temp=80000",
                    "kernel_thermal": "thermal throttling event",
                },
                (),
            )

    class External:
        async def collect(self, _host: str):
            return {"available": True}

    monkeypatch.setattr(service_module, "SshCollector", Collector)
    monkeypatch.setattr(
        service_module,
        "time",
        SimpleNamespace(monotonic=lambda: clock[0]),
        raising=False,
    )

    async def scenario() -> tuple[RouterSnapshot, RouterSnapshot]:
        service = MonitorService(tmp_path / "history.sqlite3")
        ip = "192.168.31.1"
        service._discoveries[ip] = _discovery(ip)
        service._external = External()  # type: ignore[assignment]
        service.state = MonitorState(
            network=NetworkContext(),
            routers=(RouterSnapshot(ip=ip, ports={22: PortStatus.OPEN}),),
        )
        state = await service.collect_ssh(ip, "root", "memory-only", "SHA256:test")
        fresh = state.routers[0]
        clock[0] += service.SSH_METRIC_TTL_SECONDS + 1
        expired = await service._refresh_one(fresh)
        await service.close()
        return fresh, expired

    fresh, expired = asyncio.run(scenario())

    assert fresh.metrics["temperature_c"] == 82.0
    assert expired.metrics["temperature_c"] is None
    assert expired.metrics["thermal_log"] is None
    assert expired.thermal.temperature_c is None
