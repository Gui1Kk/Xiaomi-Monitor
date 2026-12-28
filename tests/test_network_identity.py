from __future__ import annotations

import socket
import subprocess
from types import SimpleNamespace

from discovery import network as network_module


def test_discovery_exposes_selected_adapter_mac_for_login_nonce(monkeypatch) -> None:
    addresses = {
        "Ethernet 2": [
            SimpleNamespace(
                family=socket.AF_INET,
                address="192.168.31.100",
                netmask="255.255.255.0",
            ),
            SimpleNamespace(
                family=network_module.psutil.AF_LINK,
                address="AA-BB-CC-DD-EE-FF",
                netmask=None,
            ),
        ]
    }
    monkeypatch.setattr(network_module.psutil, "net_if_addrs", lambda: addresses)
    monkeypatch.setattr(
        network_module.psutil,
        "net_if_stats",
        lambda: {"Ethernet 2": SimpleNamespace(isup=True)},
    )
    monkeypatch.setattr(network_module.platform, "system", lambda: "Linux")

    def runner(args: list[str], timeout: float) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(args, 1, stdout="", stderr="unavailable")

    context = network_module.discover_network(runner=runner)

    assert context.adapter_name == "Ethernet 2"
    assert context.local_mac == "aa:bb:cc:dd:ee:ff"


def test_active_interface_prefers_adapter_used_by_default_route_over_vpn(monkeypatch) -> None:
    addresses = {
        "Radmin VPN": [
            SimpleNamespace(
                family=socket.AF_INET,
                address="26.175.169.66",
                netmask="255.0.0.0",
            )
        ],
        "Ethernet 2": [
            SimpleNamespace(
                family=socket.AF_INET,
                address="192.168.31.100",
                netmask="255.255.255.0",
            )
        ],
    }
    monkeypatch.setattr(network_module.psutil, "net_if_addrs", lambda: addresses)
    monkeypatch.setattr(
        network_module.psutil,
        "net_if_stats",
        lambda: {
            "Radmin VPN": SimpleNamespace(isup=True),
            "Ethernet 2": SimpleNamespace(isup=True),
        },
    )
    monkeypatch.setattr(network_module, "_socket_local_ip", lambda: "192.168.31.100")

    assert network_module._active_interface() == ("Ethernet 2", "192.168.31.100", 24)


ROUTES = """
Rotas ativas:
          0.0.0.0          0.0.0.0         26.0.0.1    26.175.169.66      2
          0.0.0.0          0.0.0.0     192.168.31.1   192.168.31.100    281
Rotas persistentes:
          0.0.0.0          0.0.0.0         26.0.0.1    9256
"""
ADAPTERS = """
Adaptador Ethernet Radmin VPN:

   Endereço IPv4. . . . . . . .  . . . . . . . : 26.175.169.66(Preferencial)
   Servidores DNS. . . . . . . . . . . . . . . : 26.0.0.9
Adaptador Ethernet Ethernet 2:

   Sufixo DNS específico de conexão. . . . . . : lan
   Endereço IPv4. . . . . . . .  . . . . . . . : 192.168.31.100(Preferencial)
   Servidores DNS. . . . . . . . . . . . . . . : 192.168.31.1
                                                 1.1.1.1
   NetBIOS em Tcpip. . . . . . . . . . . . . . : Habilitado
"""
ARP = """
Interface: 192.168.31.100 --- 0xb
  192.168.31.1          00-00-00-00-00-01     dinâmico
"""


def test_windows_discovery_picks_the_lan_even_when_a_vpn_has_a_better_metric(
    monkeypatch,
) -> None:
    def address(ip: str, mask: str) -> SimpleNamespace:
        return SimpleNamespace(family=socket.AF_INET, address=ip, netmask=mask)

    monkeypatch.setattr(
        network_module.psutil,
        "net_if_addrs",
        lambda: {
            "Radmin VPN": [address("26.175.169.66", "255.0.0.0")],
            "Ethernet 2": [address("192.168.31.100", "255.255.255.0")],
        },
    )
    monkeypatch.setattr(network_module.platform, "system", lambda: "Windows")
    outputs = {"route": ROUTES, "ipconfig": ADAPTERS, "arp": ARP}

    def runner(args: list[str], timeout: float) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(args, 0, stdout=outputs[args[0]], stderr="")

    context = network_module.discover_network(runner=runner)

    assert context.adapter_name == "Ethernet 2"
    assert context.gateway == "192.168.31.1"
    assert context.subnet == "192.168.31.0/24"
    assert context.dns == ("192.168.31.1", "1.1.1.1")
    assert [(item.ip, item.mac) for item in context.neighbors] == [
        ("192.168.31.1", "00:00:00:00:00:01")
    ]
    assert context.errors == ()


def test_dns_ignores_ipv6_servers_and_persistent_routes_are_not_a_gateway() -> None:
    mixed = ADAPTERS.replace(": 192.168.31.1\n", ": 2001:4860:4860::8888\n")
    assert network_module._dns_servers(mixed, "192.168.31.100") == ("1.1.1.1",)

    def runner(args: list[str], timeout: float) -> subprocess.CompletedProcess[str]:
        text = "Rotas persistentes:\n  0.0.0.0  0.0.0.0  192.168.50.1  9256\n"
        return subprocess.CompletedProcess(args, 0, stdout=text, stderr="")

    if network_module.platform.system() == "Windows":
        assert network_module._portable_gateway(runner, 1.0) is None
