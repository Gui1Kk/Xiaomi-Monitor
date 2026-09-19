from discovery.routers import candidate_hosts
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
