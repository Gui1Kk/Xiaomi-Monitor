from __future__ import annotations

import math
from dataclasses import asdict, is_dataclass
from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QFormLayout, QGridLayout, QVBoxLayout, QWidget
from qfluentwidgets import (
    BodyLabel,
    CaptionLabel,
    ElevatedCardWidget,
    InfoBadge,
    PrimaryPushButton,
    PushButton,
    StrongBodyLabel,
    SubtitleLabel,
)

from collectors.api import normalize_cpu_load_percent, normalize_percentage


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
    value = getattr(value, "value", value)
    if value is None or value == "":
        return "N/A"
    if isinstance(value, bool):
        return "Yes" if value else "No"
    if isinstance(value, float):
        value = f"{value:.2f}"
    return f"{value}{suffix}"


def _format_frequency(value: Any) -> str:
    if value is None or value == "" or isinstance(value, bool):
        return "N/A"
    if isinstance(value, (int, float)):
        if value >= 1_000_000:
            return f"{value / 1_000_000:.0f} MHz"
        if value >= 1_000:
            return f"{value / 1_000:.0f} MHz"
        return f"{value:.0f} Hz" if isinstance(value, float) else f"{value} Hz"
    return str(value)


def _format_uptime(value: Any) -> str:
    if value is None or value == "" or isinstance(value, bool):
        return "N/A"
    try:
        seconds = float(value)
    except (TypeError, ValueError):
        return str(value)
    if not math.isfinite(seconds) or seconds < 0:
        return "N/A"
    total = int(seconds)
    days, rem = divmod(total, 86400)
    hours, rem = divmod(rem, 3600)
    minutes, secs = divmod(rem, 60)
    if days:
        return f"{days}d {hours}h {minutes}m"
    if hours:
        return f"{hours}h {minutes}m"
    if minutes:
        return f"{minutes}m {secs}s"
    return f"{secs}s"


def _format_rate_bps(value: Any) -> str:
    if value is None or value == "" or isinstance(value, bool):
        return "N/A"
    try:
        rate = float(value)
    except (TypeError, ValueError):
        return str(value)
    if not math.isfinite(rate) or rate < 0:
        return "N/A"
    if rate >= 1024 * 1024:
        return f"{rate / (1024 * 1024):.2f} MB/s"
    if rate >= 1024:
        return f"{rate / 1024:.1f} KB/s"
    return f"{rate:.0f} B/s"


def canonical_cpu_load_percent(data: dict[str, Any]) -> float | None:
    explicit_percent = nested(data, "metrics.cpu_load_percent")
    if explicit_percent is not None:
        return normalize_cpu_load_percent(explicit_percent, unit="percent")
    return normalize_cpu_load_percent(nested(data, "metrics.cpu_load"))


def canonical_ram_usage_percent(data: dict[str, Any]) -> float | None:
    return normalize_percentage(
        nested(
            data,
            "metrics.memory_usage_percent",
            "metrics.ram_usage",
            "metrics.ram_usage_percent",
        )
    )


class StatusLine(CaptionLabel):
    """Fluent replacement for QStatusBar keeping its showMessage/currentMessage API."""

    def showMessage(self, message: str) -> None:
        self.setText(message)

    def currentMessage(self) -> str:
        return self.text()


class RouterCard(ElevatedCardWidget):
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
        ("Online Clients", ("metrics.online_clients",), ""),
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
        display_name = nested(self.data, "display_name", "identity.display_name")
        role_text = str(getattr(role, "value", role))
        online = self.data.get("online")
        authenticated = bool(self.data.get("authenticated"))
        errors = tuple(self.data.get("errors") or ())
        last_seen = self.data.get("last_seen")
        self.setMinimumWidth(380)
        self.setMaximumWidth(460)

        root = QVBoxLayout(self)
        root.setContentsMargins(20, 18, 20, 18)
        root.setSpacing(12)
        header = QGridLayout()
        title = SubtitleLabel(str(display_name or model))
        title.setTextFormat(Qt.TextFormat.PlainText)
        header.addWidget(title, 0, 0)
        badge = InfoBadge.success(role_text) if role_text == "MAIN" else InfoBadge.info(role_text)
        header.addWidget(badge, 0, 1)
        state_badge = (
            InfoBadge.success("ONLINE")
            if online is True
            else InfoBadge.error("OFFLINE")
            if online is False
            else InfoBadge.info("UNKNOWN")
        )
        header.addWidget(state_badge, 0, 2)
        if authenticated:
            header.addWidget(InfoBadge.success("AUTH"), 0, 3)
        subtitle = ip or "N/A"
        if errors:
            subtitle = f"{subtitle} • {len(errors)} error(s)"
        elif last_seen is not None:
            subtitle = f"{subtitle} • seen"
        header.addWidget(CaptionLabel(subtitle), 1, 0, 1, 4 if authenticated else 3)
        header.setColumnStretch(0, 1)
        root.addLayout(header)

        form = QFormLayout()
        form.setHorizontalSpacing(24)
        form.setVerticalSpacing(6)
        for label, paths, suffix in self._fields:
            if label == "CPU Load":
                text = display(canonical_cpu_load_percent(self.data), suffix)
            elif label == "RAM":
                text = display(canonical_ram_usage_percent(self.data), suffix)
            elif label == "CPU Frequency (reported)":
                text = _format_frequency(nested(self.data, *paths))
            elif label == "Uptime":
                text = _format_uptime(nested(self.data, *paths))
            elif label in {"WAN ↓", "WAN ↑"}:
                text = _format_rate_bps(nested(self.data, *paths))
            else:
                text = display(nested(self.data, *paths), suffix)
            form.addRow(BodyLabel(label), StrongBodyLabel(text))
        root.addLayout(form)

        buttons = QGridLayout()
        buttons.setSpacing(8)
        web_available = bool(ip) and (self._port_open(80) or self._port_open(443))
        login_label = "Re-login" if authenticated else "Login"
        for index, (text, signal) in enumerate(
            (
                (login_label, self.authenticate),
                ("Open web UI", self.open_web),
                ("Raw API", self.raw_api),
                ("SSH", self.open_ssh),
                ("SSH collect", self.collect_ssh),
                ("Telnet", self.open_telnet),
            )
        ):
            button = (
                PushButton(text)
                if authenticated and index == 0
                else (PrimaryPushButton(text) if index == 0 else PushButton(text))
            )
            button.clicked.connect(lambda _checked=False, s=signal, host=ip: s.emit(host))
            if text == "Open web UI":
                button.setEnabled(web_available)
            elif text in {"SSH", "SSH collect"}:
                button.setEnabled(bool(ip) and self._port_open(22))
            elif text == "Telnet":
                button.setEnabled(bool(ip) and self._port_open(23))
            buttons.addWidget(button, index // 3, index % 3)
        root.addLayout(buttons)
        root.addStretch()

    def _port_open(self, port: int) -> bool:
        ports = as_mapping(nested(self.data, "ports"))
        value = ports.get(port, ports.get(str(port)))
        value = getattr(value, "value", value)
        return str(value).upper() == "OPEN"
