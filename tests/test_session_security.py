from __future__ import annotations

import asyncio

import httpx
import pytest

import diagnostics.service as service_module
import miwifi.client as client_module
from diagnostics.service import MonitorService
from discovery.routers import RouterDiscovery
from miwifi.auth import AuthAlgorithm, AuthenticationError, AuthResult
from miwifi.client import MiWifiClient
from models import NetworkContext, RouterRole, RouterSnapshot


def test_concurrent_session_renewal_shares_one_failed_authentication() -> None:
    class ControlledAuthenticator:
        def __init__(self) -> None:
            self.calls = 0

        async def authenticate(self, password: str, init_info: object) -> AuthResult:
            self.calls += 1
            if self.calls == 1:
                return AuthResult(stok="expired", algorithm=AuthAlgorithm.SHA256)
            await asyncio.sleep(0.01)
            raise AuthenticationError(f"rejected attempt {self.calls}")

    async def handler(request: httpx.Request) -> httpx.Response:
        await asyncio.sleep(0.01)
        return httpx.Response(401, json={"code": 401})

    async def scenario() -> tuple[int, list[BaseException]]:
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
            client = MiWifiClient(
                "http://router",
                {"newEncryptMode": 1},
                client=http,
                password_provider=lambda: "password",
            )
            authenticator = ControlledAuthenticator()
            client._authenticator = authenticator
            await client.authenticate("password")
            results = await asyncio.gather(
                *(client.get_json("/api/misystem/status") for _ in range(3)),
                return_exceptions=True,
            )
            await client.close()
        failures = [result for result in results if isinstance(result, BaseException)]
        return authenticator.calls, failures

    calls, failures = asyncio.run(scenario())

    assert calls == 2  # initial login plus exactly one shared renewal attempt
    assert len(failures) == 3
    assert all(failure is failures[0] for failure in failures)


def test_rejected_reauthentication_preserves_previous_working_password(tmp_path) -> None:
    class RejectingClient:
        def __init__(self) -> None:
            self.attempted_passwords: list[str] = []

        async def authenticate(self, password: str) -> None:
            self.attempted_passwords.append(password)
            raise AuthenticationError("rejected")

        async def close(self) -> None:
            pass

    async def scenario() -> tuple[str, list[str]]:
        service = MonitorService(tmp_path / "history.sqlite3")
        ip = "192.168.31.1"
        service._discoveries[ip] = RouterDiscovery(
            ip=ip,
            info={"model": "BE3600"},
            working_paths=("/api/xqsystem/init_info",),
            role=RouterRole.UNKNOWN,
            role_evidence=("test fixture",),
            source="test",
            scheme="http",
        )
        client = RejectingClient()
        service._clients[ip] = client  # type: ignore[assignment]
        service._passwords[ip] = "known-good"

        with pytest.raises(AuthenticationError, match="rejected"):
            await service.reauthenticate(ip, "candidate")

        stored_password = service._passwords[ip]
        attempted_passwords = list(client.attempted_passwords)
        await service.close()
        return stored_password, attempted_passwords

    stored_password, attempted_passwords = asyncio.run(scenario())

    assert stored_password == "known-good"
    assert attempted_passwords == ["candidate"]


def test_rescan_discards_stale_router_sessions_before_building_snapshots(
    tmp_path, monkeypatch
) -> None:
    class TrackedClient:
        def __init__(self) -> None:
            self.closed = False

        async def close(self) -> None:
            self.closed = True

    def discovery(ip: str, *, router_id: str, scheme: str = "http") -> RouterDiscovery:
        return RouterDiscovery(
            ip=ip,
            info={"model": "BE3600", "routerId": router_id},
            working_paths=("/api/xqsystem/init_info",),
            role=RouterRole.UNKNOWN,
            role_evidence=("test fixture",),
            source="test",
            scheme=scheme,
        )

    removed_ip = "192.168.31.2"
    identity_changed_ip = "192.168.31.3"
    base_url_changed_ip = "192.168.31.4"
    stable_ip = "192.168.31.5"
    old_discoveries = {
        removed_ip: discovery(removed_ip, router_id="removed"),
        identity_changed_ip: discovery(identity_changed_ip, router_id="old-identity"),
        base_url_changed_ip: discovery(base_url_changed_ip, router_id="same-base"),
        stable_ip: discovery(stable_ip, router_id="stable"),
    }
    new_discoveries = (
        discovery(identity_changed_ip, router_id="new-identity"),
        discovery(base_url_changed_ip, router_id="same-base", scheme="https"),
        discovery(stable_ip, router_id="stable"),
    )

    async def discover_routers(*args, **kwargs):
        return new_discoveries

    class ExternalCollector:
        async def collect(self, host: str, **_kwargs) -> dict[str, bool]:
            return {"available": True}

    monkeypatch.setattr(service_module, "discover_network", lambda: NetworkContext())
    monkeypatch.setattr(service_module, "discover_routers", discover_routers)

    async def scenario() -> tuple[dict[str, bool], set[str], set[str], set[str]]:
        service = MonitorService(tmp_path / "history.sqlite3")
        service._discoveries = dict(old_discoveries)
        clients = {ip: TrackedClient() for ip in old_discoveries}
        service._clients = clients.copy()  # type: ignore[assignment]
        service._passwords = {ip: f"password-{ip}" for ip in old_discoveries}
        service._collector_last_run = {
            ip: {"system": 123.0} for ip in old_discoveries
        }
        service._external = ExternalCollector()  # type: ignore[assignment]

        async def initial_snapshot(
            item: RouterDiscovery, network: NetworkContext
        ) -> RouterSnapshot:
            assert removed_ip not in service._clients
            assert identity_changed_ip not in service._clients
            assert base_url_changed_ip not in service._clients
            assert stable_ip in service._clients
            assert removed_ip not in service._passwords
            assert identity_changed_ip not in service._passwords
            assert base_url_changed_ip not in service._passwords
            assert stable_ip in service._passwords
            assert removed_ip not in service._collector_last_run
            assert identity_changed_ip not in service._collector_last_run
            assert base_url_changed_ip not in service._collector_last_run
            assert stable_ip in service._collector_last_run
            assert clients[removed_ip].closed
            assert clients[identity_changed_ip].closed
            assert clients[base_url_changed_ip].closed
            assert not clients[stable_ip].closed
            return RouterSnapshot(ip=item.ip)

        service._initial_snapshot = initial_snapshot  # type: ignore[method-assign]
        await service.startup()
        closed_before_shutdown = {ip: client.closed for ip, client in clients.items()}
        client_ips = set(service._clients)
        password_ips = set(service._passwords)
        schedule_ips = set(service._collector_last_run)
        await service.close()
        return closed_before_shutdown, client_ips, password_ips, schedule_ips

    closed, client_ips, password_ips, schedule_ips = asyncio.run(scenario())

    assert closed == {
        removed_ip: True,
        identity_changed_ip: True,
        base_url_changed_ip: True,
        stable_ip: False,
    }
    assert client_ips == password_ips == schedule_ips == {stable_ip}


def test_service_uses_local_adapter_mac_for_router_authentication(tmp_path, monkeypatch) -> None:
    observed_client_macs: list[str] = []

    class CapturingAuthenticator:
        def __init__(
            self,
            base_url: str,
            *,
            client: httpx.AsyncClient,
            timeout: float,
            client_mac_provider=lambda: "fallback-mac",
        ) -> None:
            observed_client_macs.append(client_mac_provider())

        async def authenticate(self, password: str, init_info: object) -> AuthResult:
            return AuthResult(stok="authenticated", algorithm=AuthAlgorithm.SHA256)

    monkeypatch.setattr(client_module, "MiWifiAuthenticator", CapturingAuthenticator)

    async def scenario() -> None:
        service = MonitorService(tmp_path / "history.sqlite3")
        ip = "192.168.31.1"
        service.state = type(service.state)(
            network=NetworkContext(local_mac="aa:bb:cc:dd:ee:ff")
        )
        service._discoveries[ip] = RouterDiscovery(
            ip=ip,
            info={"model": "BE3600"},
            working_paths=("/api/xqsystem/init_info",),
            role=RouterRole.UNKNOWN,
            role_evidence=("test fixture",),
            source="test",
            scheme="http",
        )
        await service.reauthenticate(ip, "password")
        await service.close()

    asyncio.run(scenario())

    assert observed_client_macs == ["aa:bb:cc:dd:ee:ff"]
