"""Regressions from the 2026-12-28 review: frozen, stale and hostile router data."""

from __future__ import annotations

from dataclasses import replace

import httpx
import pytest

import diagnostics.service as service_module
from collectors.api import parse_bytes, parse_frequency_hz
from diagnostics import MonitorService
from discovery.routers import RouterDiscovery, extract_mesh_node_metrics, probe_topo_graph
from miwifi import MiWifiClient
from miwifi.auth import AuthenticationError, AuthenticationRejected, MiWifiAuthenticator
from models import MonitorState, Neighbor, NetworkContext, RouterRole, RouterSnapshot

IP = "192.168.31.1"
NETWORK = NetworkContext(ipv4="192.168.31.100", subnet="192.168.31.0/24")


@pytest.fixture
def service(tmp_path, monkeypatch):
    svc = MonitorService(tmp_path / "h.db")
    svc._discoveries[IP] = RouterDiscovery(
        ip=IP,
        info={},
        working_paths=(),
        role=RouterRole.MAIN,
        role_evidence=(),
        source="test",
        scheme="http",
    )

    async def external(_host, **_kwargs):
        return {"available": True, "ping_ms": 1.0}

    monkeypatch.setattr(svc._external, "collect", external)
    yield svc
    svc.store.close()


def _set(svc: MonitorService, **metrics) -> None:
    svc.state = MonitorState(network=NETWORK, routers=(RouterSnapshot(ip=IP, metrics=metrics),))


async def test_topology_metrics_follow_the_current_topology(service, monkeypatch) -> None:
    onlines = 6

    async def topo(*_args, **_kwargs):
        return {"ip": IP, "onlines": onlines, "leafs": []}

    monkeypatch.setattr(service_module, "probe_topo_graph", topo)
    _set(service)
    assert (await service.refresh()).routers[0].metrics["online_clients"] == 6
    onlines = 2
    assert (await service.refresh_mesh()).routers[0].metrics["online_clients"] == 2


async def test_values_from_a_lost_session_are_not_kept(service, monkeypatch) -> None:
    async def topo(*_args, **_kwargs):
        return None

    monkeypatch.setattr(service_module, "probe_topo_graph", topo)
    _set(service, uptime_s=100.0, wan_rx_bps=999.0, devices=[{"ip": "192.168.31.9"}])
    metrics = (await service.refresh()).routers[0].metrics
    assert metrics["uptime_s"] is None
    assert metrics["wan_rx_bps"] is None
    assert metrics["devices"] is None
    assert metrics["ping_ms"] == 1.0


async def test_unreachable_leaf_is_not_probed_on_every_refresh(service, monkeypatch) -> None:
    calls = []

    async def topo(*_args, **_kwargs):
        return {"ip": IP, "leafs": [{"ip": "192.168.31.50"}]}

    async def discover(_network, **kwargs):
        calls.append(kwargs)
        return ()

    monkeypatch.setattr(service_module, "probe_topo_graph", topo)
    monkeypatch.setattr(service_module, "discover_routers", discover)
    _set(service)
    for _ in range(3):
        await service.refresh()
    assert len(calls) == 1
    assert calls[0]["manual_hosts"] == ("192.168.31.50",)
    assert calls[0]["only_manual"] is True


def test_numbers_outside_float_range_are_unavailable() -> None:
    assert parse_bytes(10**400) is None
    assert parse_bytes("1" + "0" * 308 + "TB") is None
    assert parse_frequency_hz(10**400) is None
    node = {"ip": IP, "onlines": 10**400, "rssi": "nan", "rate": "9" * 400}
    assert extract_mesh_node_metrics(node, IP) == {}


@pytest.mark.parametrize(
    "body", ['{"code": [], "graph": {}}', '{"graph": {"a": ' + "[" * 900 + "]" * 900 + "}}"]
)
async def test_malformed_topology_is_ignored(body) -> None:
    transport = httpx.MockTransport(lambda _request: httpx.Response(200, text=body))
    async with httpx.AsyncClient(transport=transport) as client:
        assert await probe_topo_graph(IP, "http", client=client) is None


@pytest.mark.parametrize(("status", "rejected"), [(401, True), (500, False)])
async def test_only_an_explicit_refusal_is_a_rejection(status, rejected) -> None:
    transport = httpx.MockTransport(lambda _request: httpx.Response(status))
    async with httpx.AsyncClient(transport=transport) as client:
        auth = MiWifiAuthenticator(
            f"http://{IP}", client=client, client_mac_provider=lambda: "00:00:00:00:00:01"
        )
        with pytest.raises(AuthenticationError) as caught:
            await auth.authenticate("test-value", {"key": "k"})
    assert isinstance(caught.value, AuthenticationRejected) is rejected


async def test_password_is_not_sent_when_another_device_took_the_address(
    service, monkeypatch
) -> None:
    sent: list[str] = []
    mac = "00:00:00:00:00:01"

    class Client:
        authenticated = True

        def __init__(self, *_args, **_kwargs) -> None:
            pass

        async def authenticate(self, password: str) -> None:
            sent.append(password)

        async def close(self) -> None:
            pass

    monkeypatch.setattr(service_module, "MiWifiClient", Client)
    monkeypatch.setattr(
        service_module, "read_neighbors", lambda: (Neighbor(ip=IP, mac=mac),)
    )
    await service.reauthenticate(IP, "test-value", expected_mac=mac)
    assert sent == ["test-value"]
    assert service._password_provider(IP)() == "test-value"

    mac = "00:00:00:00:00:99"
    with pytest.raises(service_module.RouterIdentityChanged):
        await service.reauthenticate(IP, "test-value", expected_mac="00:00:00:00:00:01")
    with pytest.raises(service_module.RouterIdentityChanged):
        service._password_provider(IP)()
    assert sent == ["test-value"]


async def test_fresh_ssh_values_survive_an_api_without_them(service, monkeypatch) -> None:
    class Client:
        authenticated = True

        async def close(self) -> None:
            pass

    async def collect_all(*_args, **_kwargs):
        return {"temperature_c": None, "uptime_s": 5.0}, ()

    monkeypatch.setattr(service_module, "collect_all", collect_all)
    service._clients[IP] = Client()
    service._ssh_observations[IP] = (service_module.time.monotonic(), {"temperature_c": 61.0})
    _set(service, temperature_c=61.0)
    metrics = (await service.refresh()).routers[0].metrics
    assert metrics["temperature_c"] == 61.0
    assert metrics["uptime_s"] == 5.0


async def test_session_renewal_recovers_after_a_moment_without_arp() -> None:
    attempts: list[str] = []

    def provider() -> str:
        attempts.append("asked")
        if len(attempts) == 1:
            raise service_module.RouterIdentityChanged("not in the ARP table")
        return "test-value"

    client = MiWifiClient("http://192.168.31.1", {}, password_provider=provider)
    client._stok = "expired"

    async def authenticate(_password: str) -> None:
        client._stok = "renewed"

    client.authenticate = authenticate
    try:
        with pytest.raises(service_module.RouterIdentityChanged):
            await client._reauthenticate(expected_stok="expired")
        task = client._reauthentication_task
        await client._reauthenticate(
            expected_stok="expired", observed_task=task, observed_task_done=True
        )
        assert client._stok == "renewed"
    finally:
        await client.close()


async def test_manual_login_checks_the_router_found_by_discovery(service, monkeypatch) -> None:
    _set(service, ping_ms=1.0)
    service.state = replace(
        service.state, routers=(replace(service.state.routers[0], mac="00:00:00:00:00:01"),)
    )
    monkeypatch.setattr(
        service_module, "read_neighbors", lambda: (Neighbor(ip=IP, mac="00:00:00:00:00:99"),)
    )
    with pytest.raises(service_module.RouterIdentityChanged):
        await service.reauthenticate(IP, "test-value")
    assert IP not in service._passwords
