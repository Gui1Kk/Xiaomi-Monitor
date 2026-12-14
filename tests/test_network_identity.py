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
