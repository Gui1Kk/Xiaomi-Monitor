"""Pure pt-BR text helpers shared by every page (no Qt imports)."""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping
from dataclasses import asdict, is_dataclass
from typing import Any

from collectors.api import normalize_cpu_load_percent, normalize_percentage

MISSING = "—"

ROLE_TEXT = {"MAIN": "Principal", "NODE": "Nó mesh", "UNKNOWN": "Função não identificada"}
PORT_TEXT = {"OPEN": "Aberta", "CLOSED": "Fechada", "FILTERED/UNKNOWN": "Sem resposta"}
THERMAL_TEXT = {
    "NORMAL": "Normal",
    "HOT": "Quente",
    "POSSIBLE THROTTLING": "Possível redução de desempenho por calor",
    "THERMAL THROTTLING CONFIRMED": "Redução de desempenho por calor confirmada",
    "UNKNOWN / INSUFFICIENT DATA": "Sem dados suficientes",
}
# `type` codes used by MiWiFi devicelist payloads.
CONNECTION_TEXT = {
    0: "Cabo",
    1: "Wi-Fi 2,4 GHz",
    2: "Wi-Fi 5 GHz",
    3: "Wi-Fi de convidados",
}


def as_mapping(value: Any) -> dict[str, Any]:
    if value is None:
        return {}
    if isinstance(value, dict):
        return value
    if isinstance(value, Mapping):
        return dict(value)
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


def plain(value: Any) -> str:
    """Enum-safe raw text."""
    return str(getattr(value, "value", value) or "")


def number(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        parsed = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return parsed if math.isfinite(parsed) else None


def decimal(value: float, digits: int = 1) -> str:
    text = f"{value:.{digits}f}"
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text.replace(".", ",")


def display(value: Any, suffix: str = "") -> str:
    value = getattr(value, "value", value)
    if value is None or value == "":
        return MISSING
    if isinstance(value, bool):
        return "Sim" if value else "Não"
    if isinstance(value, float):
        value = decimal(value, 2)
    return f"{value}{suffix}"


def measure(value: Any, unit: str, digits: int = 1) -> str | None:
    parsed = number(value)
    return None if parsed is None else f"{decimal(parsed, digits)} {unit}"


def format_frequency(value: Any) -> str | None:
    hertz = number(value)
    if hertz is None or hertz < 0:
        return None
    if hertz >= 1_000_000:
        return f"{decimal(hertz / 1_000_000, 0)} MHz"
    return f"{decimal(hertz, 0)} Hz"


def format_uptime(value: Any) -> str | None:
    seconds = number(value)
    if seconds is None or seconds < 0:
        return None
    total = int(seconds)
    days, rest = divmod(total, 86400)
    hours, rest = divmod(rest, 3600)
    minutes, secs = divmod(rest, 60)
    if days:
        return f"{days} d {hours} h"
    if hours:
        return f"{hours} h {minutes} min"
    if minutes:
        return f"{minutes} min"
    return f"{secs} s"


def format_bytes(value: Any) -> str | None:
    size = number(value)
    if size is None or size < 0:
        return None
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024:
            return f"{decimal(size, 0 if unit == 'B' else 1)} {unit}"
        size /= 1024
    return f"{decimal(size)} TB"


def format_rate(value: Any) -> str | None:
    text = format_bytes(value)
    return None if text is None else f"{text}/s"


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


def router_ip(data: dict[str, Any]) -> str:
    return str(nested(data, "ip", "identity.ip") or "")


def router_name(data: dict[str, Any]) -> str:
    return str(
        nested(
            data,
            "display_name",
            "identity.display_name",
            "model",
            "identity.model",
            "hardware",
            "identity.hardware",
        )
        or "Roteador Xiaomi"
    )


def router_role(data: dict[str, Any]) -> str:
    role = plain(nested(data, "role", "identity.role")).upper()
    return role if role in ROLE_TEXT else "UNKNOWN"


def port_state(data: dict[str, Any], port: int) -> str:
    ports = as_mapping(data.get("ports"))
    return plain(ports.get(port, ports.get(str(port)))).upper()


def backhaul_text(data: dict[str, Any]) -> str | None:
    raw = plain(nested(data, "metrics.mesh_backhaul")).strip()
    if not raw:
        return None
    lowered = raw.casefold()
    if lowered in {"wired", "wire", "ethernet", "lan"}:
        return "Cabo"
    if lowered in {"wireless", "wifi", "wlan"}:
        return "Wi-Fi"
    return {"2g": "Wi-Fi 2,4 GHz", "5g": "Wi-Fi 5 GHz"}.get(lowered, raw)


def thermal_text(data: dict[str, Any]) -> str:
    status = plain(nested(data, "thermal.status", "thermal_status")).upper()
    return THERMAL_TEXT.get(status, THERMAL_TEXT["UNKNOWN / INSUFFICIENT DATA"])


def _wan_status(data: dict[str, Any]) -> str | None:
    value = nested(data, "metrics.wan_status")
    if value is None:
        return None
    if str(value) in {"1", "True", "up", "connected"}:
        return "Conectada"
    if str(value) in {"0", "False", "down", "disconnected"}:
        return "Desconectada"
    return str(value)


def _text(*paths: str) -> Callable[[dict[str, Any]], str | None]:
    def read(data: dict[str, Any]) -> str | None:
        value = nested(data, *paths)
        return None if value in (None, "") else display(value)

    return read


def _metric(unit: str, *names: str, digits: int = 1) -> Callable[[dict[str, Any]], str | None]:
    paths = tuple(f"metrics.{name}" for name in names)
    return lambda data: measure(nested(data, *paths), unit, digits)


def _port(port: int) -> Callable[[dict[str, Any]], str | None]:
    return lambda data: PORT_TEXT.get(port_state(data, port))


Reader = Callable[[dict[str, Any]], str | None]

# (label, reader, needs_login): one definition feeds both the card and the detail page.
CPU = ("Processador", lambda d: measure(canonical_cpu_load_percent(d), "%"), True)
RAM = ("Memória", lambda d: measure(canonical_ram_usage_percent(d), "%"), True)
TEMPERATURE = ("Temperatura", _metric("°C", "temperature", "temperature_c"), True)
UPTIME = ("Ligado há", lambda d: format_uptime(nested(d, "metrics.uptime_s")), True)
WAN_DOWN = ("Download", lambda d: format_rate(nested(d, "metrics.wan_rx_bps")), True)
WAN_UP = ("Upload", lambda d: format_rate(nested(d, "metrics.wan_tx_bps")), True)
CLIENTS = ("Aparelhos", _metric("", "online_clients", digits=0), True)
BACKHAUL = ("Ligação ao mesh", backhaul_text, False)
RSSI = ("Sinal do mesh", _metric("dBm", "mesh_rssi", "rssi", digits=0), False)
LINK_RATE = ("Velocidade do link", _metric("Mbps", "mesh_link_rate", "link_rate", digits=0), False)
PING = ("Latência", _metric("ms", "ping", "ping_ms"), False)
LOSS = ("Perda de pacotes", _metric("%", "packet_loss", "packet_loss_percent"), False)

CARD_FIELDS: tuple[tuple[str, Reader, bool], ...] = (
    PING,
    LOSS,
    CLIENTS,
    UPTIME,
    WAN_DOWN,
    WAN_UP,
    TEMPERATURE,
    BACKHAUL,
    RSSI,
    LINK_RATE,
)

DETAIL_GROUPS: tuple[tuple[str, tuple[tuple[str, Reader, bool], ...]], ...] = (
    (
        "Identificação",
        (
            ("Nome", _text("display_name", "identity.display_name"), False),
            ("Função", lambda d: ROLE_TEXT[router_role(d)], False),
            ("Modelo", _text("model", "identity.model"), False),
            ("Hardware", _text("hardware", "identity.hardware"), False),
            ("Firmware", _text("firmware", "identity.firmware"), False),
            ("Endereço IP", _text("ip", "identity.ip"), False),
            ("Endereço MAC", _text("mac", "identity.mac"), False),
        ),
    ),
    (
        "Desempenho",
        (
            CPU,
            ("Núcleos", _metric("", "cpu_cores", digits=0), True),
            (
                "Frequência informada",
                lambda d: format_frequency(nested(d, "metrics.cpu_frequency_hz")),
                True,
            ),
            RAM,
            (
                "Memória total",
                lambda d: format_bytes(nested(d, "metrics.memory_total_bytes")),
                True,
            ),
            TEMPERATURE,
            ("Situação térmica", thermal_text, False),
            UPTIME,
        ),
    ),
    (
        "Internet (WAN)",
        (
            ("Situação", _wan_status, True),
            ("IP da WAN", _text("metrics.wan_ip"), True),
            (
                "Conectada há",
                lambda d: format_uptime(nested(d, "metrics.wan_uptime_s")),
                True,
            ),
            WAN_DOWN,
            WAN_UP,
            ("Total baixado", lambda d: format_bytes(nested(d, "metrics.wan_rx_bytes")), True),
            ("Total enviado", lambda d: format_bytes(nested(d, "metrics.wan_tx_bytes")), True),
        ),
    ),
    (
        "Rede mesh e qualidade",
        (
            CLIENTS,
            BACKHAUL,
            RSSI,
            LINK_RATE,
            ("Local", _text("metrics.mesh_locale"), False),
            PING,
            LOSS,
            ("Variação da latência", _metric("ms", "jitter_ms"), False),
            ("Resposta da página", _metric("ms", "http_response_ms", digits=0), False),
        ),
    ),
    (
        "Portas",
        (
            ("HTTP (80)", _port(80), False),
            ("HTTPS (443)", _port(443), False),
            ("SSH (22)", _port(22), False),
            ("Telnet (23)", _port(23), False),
        ),
    ),
)


def field_text(data: dict[str, Any], reader: Reader, needs_login: bool) -> tuple[str, bool]:
    """Return the text to show and whether it is a real value."""
    value = reader(data)
    if value is not None:
        return value.strip(), True
    if needs_login and not data.get("authenticated"):
        return "Entre para ver", False
    return "Não informado pelo roteador", False


def _device_ip(device: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    raw = device.get("ip")
    entries = raw if isinstance(raw, list) else [raw]
    for entry in entries:
        if isinstance(entry, dict) and entry.get("ip"):
            return str(entry["ip"]), entry
        if isinstance(entry, str) and entry:
            return entry, {}
    return "", {}


def client_rows(routers: list[Any]) -> list[dict[str, Any]]:
    """Merge the client lists of every router into one row per device."""
    mappings = [as_mapping(router) for router in routers]
    names_by_mac = {
        str(router.get("mac")).casefold().replace("-", ":"): router_name(router)
        for router in mappings
        if router.get("mac")
    }
    router_ips = {router_ip(router) for router in mappings}
    rows: dict[str, dict[str, Any]] = {}
    ordered = sorted(mappings, key=lambda item: router_role(item) != "MAIN")
    for router in ordered:
        devices = nested(router, "metrics.devices")
        for item in devices if isinstance(devices, list) else ():
            if not isinstance(item, dict):
                continue
            ip, address = _device_ip(item)
            mac = str(item.get("mac") or "")
            key = mac.casefold() or ip
            offline = str(item.get("online", 1)) in {"0", "False"}
            if not key or key in rows or ip in router_ips or offline:
                continue
            statistics = as_mapping(item.get("statistics"))
            parent = str(item.get("parent") or "").casefold().replace("-", ":")
            kind = number(item.get("type"))
            rows[key] = {
                "name": str(item.get("name") or item.get("oname") or "Aparelho sem nome"),
                "ip": ip or MISSING,
                "mac": mac or MISSING,
                "router": names_by_mac.get(parent, router_name(router)),
                "connection": CONNECTION_TEXT.get(int(kind), MISSING)
                if kind is not None
                else MISSING,
                "down": number(statistics.get("downspeed", address.get("downspeed"))),
                "up": number(statistics.get("upspeed", address.get("upspeed"))),
            }
    return sorted(rows.values(), key=lambda row: row["name"].casefold())


def alert_messages(routers: list[Any], limits: Mapping[str, float] | None) -> list[str]:
    """Plain-language problems. ``limits`` is ``None`` while user thresholds are off."""
    messages: list[str] = []
    for router in routers:
        data = as_mapping(router)
        name = f"{router_name(data)} ({router_ip(data)})"
        if data.get("online") is False:
            messages.append(f"{name} está fora do ar.")
        if "THROTTLING" in plain(nested(data, "thermal.status", "thermal_status")).upper():
            messages.append(f"{name}: {thermal_text(data).lower()}.")
        if limits is None:
            continue
        temperature = number(nested(data, "metrics.temperature_c", "metrics.temperature"))
        if temperature is not None and temperature >= limits["temperature_critical"]:
            messages.append(f"{name}: temperatura crítica, {decimal(temperature)} °C.")
        elif temperature is not None and temperature >= limits["temperature_warning"]:
            messages.append(f"{name}: temperatura alta, {decimal(temperature)} °C.")
        for key, label, value, unit in (
            ("cpu_load", "processador em", canonical_cpu_load_percent(data), "%"),
            ("ram_usage", "memória em", canonical_ram_usage_percent(data), "%"),
            (
                "packet_loss",
                "perda de pacotes de",
                number(nested(data, "metrics.packet_loss_percent", "metrics.packet_loss")),
                "%",
            ),
        ):
            if value is not None and value >= limits[key]:
                messages.append(f"{name}: {label} {decimal(value)} {unit}.")
        rssi = number(nested(data, "metrics.mesh_rssi", "metrics.rssi"))
        if rssi is not None and rssi <= limits["mesh_rssi"]:
            messages.append(f"{name}: sinal do mesh fraco, {decimal(rssi)} dBm.")
    return messages
