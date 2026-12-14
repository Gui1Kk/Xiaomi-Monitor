from __future__ import annotations

import asyncio

from collectors.api import ApiCollector, collect_all
from discovery import routers
from models import Neighbor, NetworkContext, RouterRole
from xiaomi_mesh_monitor.ui.widgets import canonical_cpu_load_percent


def test_manual_hosts_are_restricted_to_usable_private_ipv4_in_known_subnet(
    monkeypatch,
) -> None:
    network = NetworkContext(ipv4="192.168.31.1", subnet="192.168.31.0/29")
    attempted: list[tuple[str, str]] = []

    async def fake_probe(host: str, **kwargs):
        attempted.append((host, kwargs["source"]))

    monkeypatch.setattr(routers, "probe_init_info", fake_probe)

    asyncio.run(
        routers.discover_routers(
            network,
            manual_hosts=(
                "192.168.31.3",
                "192.168.31.0",
                "192.168.31.7",
                "192.168.31.1",
                "10.0.0.2",
                "8.8.8.8",
                "127.0.0.1",
                "169.254.1.2",
                "::1",
            ),
        )
    )

    assert ("192.168.31.3", "manual fallback") in attempted
    assert not {
        "192.168.31.0",
        "192.168.31.7",
        "192.168.31.1",
        "10.0.0.2",
        "8.8.8.8",
        "127.0.0.1",
        "169.254.1.2",
        "::1",
    } & {host for host, source in attempted if source == "manual fallback"}


def test_manual_hosts_are_rejected_when_the_local_ipv4_subnet_is_unknown(monkeypatch) -> None:
    attempted: list[tuple[str, str]] = []

    async def fake_probe(host: str, **kwargs):
        attempted.append((host, kwargs["source"]))

    monkeypatch.setattr(routers, "probe_init_info", fake_probe)

    asyncio.run(
        routers.discover_routers(
            NetworkContext(),
            manual_hosts=("192.168.31.2",),
        )
    )

    assert attempted == []


def test_router_candidates_ignore_common_clients_and_unlabelled_metadata() -> None:
    network = NetworkContext(
        ipv4="192.168.31.20",
        subnet="192.168.31.0/24",
        neighbors=(
            Neighbor("192.168.31.2", mac="aa:bb:cc:dd:ee:02"),
            Neighbor("192.168.31.3", mac="aa:bb:cc:dd:ee:03"),
            Neighbor("192.168.31.4", mac="aa:bb:cc:dd:ee:04"),
            Neighbor("192.168.31.5", mac="aa:bb:cc:dd:ee:05"),
        ),
    )
    candidates = routers.router_candidate_hosts(
        network,
        init_info={"mesh_nodes": [{"ip": "192.168.31.2"}]},
        mesh_topology={"topo": {"routers": [{"mac": "AA-BB-CC-DD-EE-03"}]}},
        mesh_nodes=[{"ip": "192.168.31.4"}],
        devices=[
            {"ip": "192.168.31.5", "type": "router"},
            {"ip": "192.168.31.6", "type": "phone"},
            {"ip": "192.168.31.7"},
        ],
    )

    assert set(candidates) == {
        "192.168.31.2",
        "192.168.31.3",
        "192.168.31.4",
        "192.168.31.5",
    }


def test_topology_candidate_hosts_do_not_treat_arbitrary_scalar_ip_or_mac_as_router() -> None:
    network = NetworkContext(
        ipv4="192.168.31.20",
        subnet="192.168.31.0/24",
        neighbors=(Neighbor("192.168.31.9", mac="aa:bb:cc:dd:ee:09"),),
    )

    assert routers.topology_candidate_hosts(
        {
            "metadata": {"ip": "192.168.31.8", "mac": "aa:bb:cc:dd:ee:09"},
            "devices": [{"ip": "192.168.31.10", "type": "phone"}],
        },
        network,
    ) == ()


def test_live_topology_tree_classifies_explicit_root_and_leaf_by_observed_ip() -> None:
    topology = {
        "ip": "192.168.31.1",
        "renumber": 1,
        "hardware": "RD15",
        "mode": 0,
        "leafs": [
            {
                "ip": "192.168.31.238",
                "hardware": "RD18",
                "mode": 1,
                "onlines": 0,
            }
        ],
    }

    main_role, main_evidence = routers.classify_router(
        {"hardware": "RD15"}, topology, self_ip="192.168.31.1"
    )
    node_role, node_evidence = routers.classify_router(
        {"hardware": "RD18"}, topology, self_ip="192.168.31.238"
    )

    assert main_role is RouterRole.MAIN
    assert node_role is RouterRole.NODE
    assert any("root" in item for item in main_evidence)
    assert any("leaf" in item for item in node_evidence)


def test_topology_numeric_mode_does_not_classify_without_tree_membership() -> None:
    role, evidence = routers.classify_router(
        {"hardware": "RD18"},
        {"ip": "192.168.31.1", "mode": 3},
        self_ip="192.168.31.238",
    )

    assert role is RouterRole.UNKNOWN
    assert all("mode" not in item for item in evidence)


def test_explicit_percent_cpu_load_is_not_scaled_as_a_ratio() -> None:
    collector = ApiCollector(
        "system",
        "/status",
        {"cpu_load_percent": ("cpu_load_percent", "cpu.load")},
    )

    class Client:
        async def get_json(self, _path: str):
            return {"cpu_load_percent": 0.5}

    metrics, error = asyncio.run(collector.collect(Client()))

    assert error is None
    assert metrics["cpu_load_percent"] == 0.5
    assert canonical_cpu_load_percent({"metrics": metrics}) == 0.5


def test_failed_due_collectors_emit_none_and_non_due_collectors_are_omitted() -> None:
    due = ApiCollector("due", "/due", {"temperature_c": ("temperature",)}, 5.0)
    not_due = ApiCollector("not_due", "/not-due", {"wan_rx_bps": ("rx",)}, 30.0)

    class Client:
        async def get_json(self, path: str):
            raise RuntimeError(path)

    schedule = {"due": 0.0, "not_due": 90.0}
    metrics, errors = asyncio.run(
        collect_all(Client(), (due, not_due), last_run=schedule, now=100.0)
    )

    assert metrics == {"temperature_c": None}
    assert len(errors) == 1
    assert schedule == {"due": 100.0, "not_due": 90.0}
