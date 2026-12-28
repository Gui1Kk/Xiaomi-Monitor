from __future__ import annotations

import asyncio
from types import SimpleNamespace

import httpx
from PySide6.QtWidgets import QLabel, QPushButton

import diagnostics.service as service_module
from collectors.api import DEFAULT_COLLECTORS, collect_all
from discovery.routers import INIT_INFO_PATHS, extract_mesh_node_metrics, probe_init_info
from models import Neighbor, NetworkContext, PortStatus, RouterRole, RouterSnapshot
from xiaomi_mesh_monitor.ui.widgets import RouterCard


def test_probe_init_info_clears_404_probe_errors_when_supported_path_succeeds() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.scheme == "https" and request.url.path == INIT_INFO_PATHS[1]:
            return httpx.Response(
                200,
                json={
                    "code": 0,
                    "hardware": "RD15",
                    "model": "xiaomi.router.rd15",
                    "romversion": "1.0.87",
                    "routername": "BE3600 (Gateway)",
                },
            )
        return httpx.Response(404)

    async def scenario():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
            return await probe_init_info("192.168.31.1", client=http)

    found = asyncio.run(scenario())
    assert found is not None
    assert found.scheme == "https"
    assert found.working_paths == (INIT_INFO_PATHS[1],)
    assert found.errors == ()


def test_firmware_1087_status_and_wan_info_normalization_and_non_clobber() -> None:
    class Firmware1087Client:
        async def get_json(self, path: str, *, authenticated: bool = True):
            if path == "/api/misystem/status":
                return {
                    "code": 0,
                    "upTime": "7265.4",
                    "temperature": 0,
                    "cpu": {"core": 4, "hz": "1.1GHz", "load": 0.12},
                    "mem": {"usage": 0.63, "total": "256MB"},
                    "wan": {
                        "downspeed": "204800",
                        "upspeed": "10240",
                        "download": "999999",
                        "upload": "111111",
                    },
                    "count": {"online": "7"},
                }
            if path == "/api/xqnetwork/wan_info":
                return {
                    "code": 0,
                    "info": {
                        "status": 1,
                        "uptime": 5000,
                        "ipv4": [{"ip": "100.64.1.2"}],
                    },
                }
            if path == "/api/xqnetwork/topo_graph":
                return {"code": 0, "graph": {"ip": "192.168.31.1", "leafs": []}}
            if path == "/api/misystem/devicelist":
                return {"code": 0, "list": []}
            raise AssertionError(f"unexpected path: {path} (auth={authenticated})")

    metrics, errors = asyncio.run(collect_all(Firmware1087Client(), DEFAULT_COLLECTORS))
    assert errors == ()
    assert metrics["uptime_s"] == 7265.4
    assert metrics["cpu_load_percent"] == 12.0
    assert metrics["cpu_frequency_hz"] == 1_100_000_000.0
    assert metrics["cpu_cores"] == 4
    assert metrics["memory_usage_percent"] == 63.0
    assert metrics["memory_total_bytes"] == 256 * 1024 * 1024
    assert metrics["temperature_c"] is None
    assert metrics["wan_rx_bps"] == 204800.0
    assert metrics["wan_tx_bps"] == 10240.0
    assert metrics["wan_rx_bytes"] == 999999.0
    assert metrics["wan_tx_bytes"] == 111111.0
    assert metrics["wan_status"] == 1
    assert metrics["wan_ip"] == "100.64.1.2"
    assert metrics["wan_uptime_s"] == 5000.0
    assert metrics["online_clients"] == 7


def test_monitor_service_reconciles_1087_topo_graph_roles_and_mesh_metrics(
    tmp_path, monkeypatch
) -> None:
    net = NetworkContext(
        adapter_name="Ethernet 2",
        ipv4="192.168.31.100",
        prefix_length=24,
        subnet="192.168.31.0/24",
        gateway="192.168.31.1",
        neighbors=(
            Neighbor("192.168.31.1", "00:00:00:00:00:01"),
            Neighbor("192.168.31.238", "00:00:00:00:00:02"),
        ),
    )
    topos = {
        "192.168.31.1": {
            "ip": "192.168.31.1",
            "hardware": "RD15",
            "mode": 0,
            "onlines": "7",
            "leafs": [
                {
                    "ip": "192.168.31.238",
                    "hardware": "RD18",
                    "link_type": "wired",
                    "onlines": 0,
                    "signal": 2,
                }
            ],
        },
        "192.168.31.238": {
            "ip": "192.168.31.238",
            "hardware": "RD18",
            "mode": 3,
        },
    }

    async def fake_discover_routers(network, *, timeout=1.2, manual_hosts=()):
        return (
            service_module.RouterDiscovery(
                ip="192.168.31.1",
                info={
                    "hardware": "RD15",
                    "model": "xiaomi.router.rd15",
                    "romversion": "1.0.87",
                    "routername": "BE3600 (Gateway)",
                    "child_router": "0",
                },
                working_paths=(INIT_INFO_PATHS[1],),
                role=RouterRole.UNKNOWN,
                role_evidence=("child_router=0",),
                source="gateway",
                scheme="https",
            ),
            service_module.RouterDiscovery(
                ip="192.168.31.238",
                info={
                    "hardware": "RD18",
                    "model": "xiaomi.router.rd18",
                    "romversion": "1.0.87",
                    "routername": "BE5000 (Mesh)",
                    "child_router": "0",
                },
                working_paths=(INIT_INFO_PATHS[1],),
                role=RouterRole.UNKNOWN,
                role_evidence=("child_router=0",),
                source="neighbor",
                scheme="https",
            ),
        )

    async def fake_probe_ports(host: str, **_kwargs):
        return {80: PortStatus.OPEN, 443: PortStatus.OPEN, 22: PortStatus.CLOSED, 23: PortStatus.CLOSED}

    async def fake_probe_topo(host: str, scheme: str, *, client, timeout: float = 1.2):
        return topos.get(host)

    class FakeExternal:
        async def collect(self, _host: str, **_kwargs):
            return {"available": True, "ping_ms": 1.0, "packet_loss_percent": 0.0, "jitter_ms": 0.0}

    monkeypatch.setattr(service_module, "discover_network", lambda: net)
    monkeypatch.setattr(service_module, "discover_routers", fake_discover_routers)
    monkeypatch.setattr(service_module, "probe_ports", fake_probe_ports)
    monkeypatch.setattr(service_module, "probe_topo_graph", fake_probe_topo)

    async def scenario():
        service = service_module.MonitorService(tmp_path / "history.sqlite3")
        service._external = FakeExternal()  # type: ignore[assignment]
        state = await service.startup()
        assert {r.ip: r.role for r in state.routers} == {
            "192.168.31.1": RouterRole.MAIN,
            "192.168.31.238": RouterRole.NODE,
        }
        main = next(r for r in state.routers if r.ip == "192.168.31.1")
        node = next(r for r in state.routers if r.ip == "192.168.31.238")
        assert main.display_name == "BE3600 (Gateway)"
        assert main.metrics["online_clients"] == 7
        assert node.display_name == "BE5000 (Mesh)"
        assert node.metrics["mesh_backhaul"] == "wired"
        assert node.metrics.get("mesh_rssi") is None
        assert node.metrics["online_clients"] == 0

        # Refresh keeps reconciled roles and merges authenticated metrics without overwriting with None.
        service._clients["192.168.31.1"] = SimpleNamespace(authenticated=True)  # type: ignore[assignment]

        async def fake_collect_all(_client, *, last_run=None):
            return (
                {
                    "uptime_s": 7265.0,
                    "memory_usage_percent": 63.0,
                    "online_clients": 8,
                    "mesh_topology": topos["192.168.31.1"],
                },
                (),
            )

        monkeypatch.setattr(service_module, "collect_all", fake_collect_all)
        refreshed = await service.refresh()
        main_after = next(r for r in refreshed.routers if r.ip == "192.168.31.1")
        node_after = next(r for r in refreshed.routers if r.ip == "192.168.31.238")
        assert main_after.authenticated is True
        assert main_after.role is RouterRole.MAIN
        assert main_after.metrics["online_clients"] == 8
        assert node_after.authenticated is False
        assert node_after.role is RouterRole.NODE
        assert node_after.metrics["mesh_backhaul"] == "wired"

        service._clients.clear()
        await service.close()

    asyncio.run(scenario())
    assert extract_mesh_node_metrics(topos["192.168.31.1"], "192.168.31.238")["online_clients"] == 0


def test_router_card_renders_formatted_metrics_and_auth_state(qtbot) -> None:
    authed = RouterSnapshot(
        ip="192.168.31.1",
        model="xiaomi.router.rd15",
        display_name="BE3600 (Gateway)",
        role=RouterRole.MAIN,
        ports={80: PortStatus.OPEN, 443: PortStatus.OPEN, 22: PortStatus.CLOSED, 23: PortStatus.CLOSED},
        metrics={
            "uptime_s": 7265.0,
            "memory_usage_percent": 0.63,
            "wan_rx_bps": 204_800.0,
            "wan_tx_bps": 512.0,
            "online_clients": 7,
        },
        online=True,
        authenticated=True,
    )
    card_authed = RouterCard(authed)
    qtbot.addWidget(card_authed)
    labels = [lbl.text() for lbl in card_authed.findChildren(QLabel)]
    buttons = [btn.text() for btn in card_authed.findChildren(QPushButton)]
    assert "BE3600 (Gateway)" in labels
    assert "2 h 1 min" in labels
    assert "63 %" in labels
    assert "200 KB/s" in labels
    assert "512 B/s" in labels
    assert "7" in labels
    assert card_authed.login_button.isHidden()
    assert card_authed.actions_by_name["login"].isEnabled()
    assert "Detalhes" in buttons

    unauthed = RouterSnapshot(
        ip="192.168.31.238",
        model="xiaomi.router.rd18",
        display_name="BE5000 (Mesh)",
        role=RouterRole.NODE,
        metrics={"mesh_backhaul": "wired", "online_clients": 0},
        online=True,
        authenticated=False,
    )
    card_unauthed = RouterCard(unauthed)
    qtbot.addWidget(card_unauthed)
    unauthed_labels = [lbl.text() for lbl in card_unauthed.findChildren(QLabel)]
    unauthed_buttons = [btn.text() for btn in card_unauthed.findChildren(QPushButton)]
    assert "Cabo" in unauthed_labels
    assert "0" in unauthed_labels
    assert not card_unauthed.login_button.isHidden()
    assert "Entrar" in unauthed_buttons
