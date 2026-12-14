from discovery.routers import candidate_hosts, topology_candidate_hosts
from models import Neighbor, NetworkContext


def test_candidate_hosts_filters_multicast_broadcast_self_and_outside_subnet() -> None:
    network = NetworkContext(
        ipv4="192.168.31.20",
        subnet="192.168.31.0/24",
        gateway="192.168.31.1",
        neighbors=(
            Neighbor("239.255.255.250"),
            Neighbor("192.168.31.255"),
            Neighbor("192.168.31.20"),
            Neighbor("10.0.0.2"),
            Neighbor("192.168.31.238"),
        ),
    )
    assert candidate_hosts(network) == [
        ("192.168.31.1", "default gateway candidate"),
        ("192.168.31.238", "ARP/neighbor table"),
    ]


def test_topology_candidates_are_bounded_to_lan_and_can_resolve_neighbor_mac() -> None:
    network = NetworkContext(
        ipv4="192.168.31.20",
        subnet="192.168.31.0/24",
        neighbors=(Neighbor("192.168.31.238", mac="aa:bb:cc:dd:ee:ff"),),
    )
    topology = {
        "nodes": [
            {"ip": "192.168.31.1"},
            {"mac": "AA-BB-CC-DD-EE-FF"},
            {"ip": "10.0.0.2"},
            {"ip": "8.8.8.8"},
        ]
    }
    assert topology_candidate_hosts(topology, network) == (
        "192.168.31.1",
        "192.168.31.238",
    )
