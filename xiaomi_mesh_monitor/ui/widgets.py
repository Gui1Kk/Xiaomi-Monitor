from __future__ import annotations

from dataclasses import asdict, is_dataclass
from typing import Any

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from collectors.api import normalize_cpu_load_percent


def as_mapping(value: Any) -> dict[str, Any]:
    if value is None:
        return {}
    if isinstance(value, dict):
        return value
    if is_dataclass(value):
        return asdict(value)
    if hasattr(value, "model_dump"):
        return value.model_dump()
    if hasattr(value, "__dict__"):
        return {k: v for k, v in vars(value).items() if not k.startswith("_")}
    return {}


def nested(data: dict[str, Any], *paths: str) -> Any:
    for path in paths:
        current: Any = data
        for part in path.split("."):
            if not isinstance(current, dict) or part not in current:
                current = None
                break
            current = current[part]
        if current is not None:
            return current
    return None


def display(value: Any, suffix: str = "") -> str:
    if value is None or value == "":
        return "N/A"
    if isinstance(value, float):
        value = f"{value:.2f}"
    return f"{value}{suffix}"


def canonical_cpu_load_percent(data: dict[str, Any]) -> float | None:
    explicit_percent = nested(data, "metrics.cpu_load_percent")
    if explicit_percent is not None:
        return normalize_cpu_load_percent(explicit_percent, unit="percent")
    return normalize_cpu_load_percent(nested(data, "metrics.cpu_load"))


class RouterCard(QGroupBox):
    open_web = Signal(str)
    open_ssh = Signal(str)
    collect_ssh = Signal(str)
    open_telnet = Signal(str)
    raw_api = Signal(str)
    authenticate = Signal(str)

    _fields = (
        ("IP", ("ip", "identity.ip"), ""),
        ("MAC", ("mac", "identity.mac"), ""),
        ("Model", ("model", "identity.model", "identity.hardware"), ""),
        ("Hardware", ("hardware", "identity.hardware"), ""),
        ("Firmware", ("firmware", "identity.firmware", "identity.romversion"), ""),
        ("Temperature", ("metrics.temperature", "metrics.temperature_c"), " °C"),
        ("CPU Load", ("metrics.cpu_load_percent", "metrics.cpu_load"), " %"),
        (
            "CPU Frequency (reported)",
            ("metrics.cpu_frequency_hz", "metrics.cpu_frequency", "metrics.cpu_frequency_mhz"),
            "",
        ),
        (
            "RAM",
            ("metrics.memory_usage_percent", "metrics.ram_usage", "metrics.ram_usage_percent"),
            " %",
        ),
        ("Uptime", ("metrics.uptime_s", "metrics.uptime", "metrics.uptime_seconds"), " s"),
        ("WAN ↓", ("metrics.wan_rx_bps",), " B/s"),
        ("WAN ↑", ("metrics.wan_tx_bps",), " B/s"),
        ("Mesh Backhaul", ("metrics.mesh_backhaul",), ""),
        ("RSSI", ("metrics.rssi", "metrics.mesh_rssi"), " dBm"),
        ("Link Rate", ("metrics.mesh_link_rate", "metrics.link_rate"), " Mbps"),
        ("Ping", ("metrics.ping", "metrics.ping_ms"), " ms"),
        ("Packet Loss", ("metrics.packet_loss", "metrics.packet_loss_percent"), " %"),
        ("Thermal Status", ("thermal.status", "thermal_status"), ""),
    )

    def __init__(self, router: Any, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.data = as_mapping(router)
        ip = str(nested(self.data, "ip", "identity.ip") or "")
        role = nested(self.data, "role", "identity.role") or "UNKNOWN"
        model = nested(self.data, "model", "identity.model", "identity.hardware") or "Xiaomi Router"
        self.setTitle(f"{model} — {getattr(role, 'value', role)}")

        root = QVBoxLayout(self)
        form = QFormLayout()
        for label, paths, suffix in self._fields:
            value = (
                canonical_cpu_load_percent(self.data)
                if label == "CPU Load"
                else nested(self.data, *paths)
            )
            form.addRow(label, QLabel(display(value, suffix)))
        root.addLayout(form)

        buttons = QHBoxLayout()
        for text, signal in (
            ("OPEN WEB UI", self.open_web),
            ("SSH", self.open_ssh),
            ("SSH COLLECT", self.collect_ssh),
            ("TELNET", self.open_telnet),
            ("RAW API", self.raw_api),
            ("LOGIN", self.authenticate),
        ):
            button = QPushButton(text)
            button.clicked.connect(lambda _checked=False, s=signal, host=ip: s.emit(host))
            if text in {"SSH", "SSH COLLECT"}:
                button.setEnabled(self._port_open(22))
            elif text == "TELNET":
                button.setEnabled(self._port_open(23))
            buttons.addWidget(button)
        root.addLayout(buttons)

    def _port_open(self, port: int) -> bool:
        ports = as_mapping(nested(self.data, "ports"))
        value = ports.get(port, ports.get(str(port)))
        value = getattr(value, "value", value)
        return str(value).upper() == "OPEN"
