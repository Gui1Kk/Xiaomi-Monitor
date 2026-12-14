"""Conservative multi-signal thermal throttling assessment."""

from __future__ import annotations

import logging
import math
import re
from collections.abc import Mapping, Sequence
from typing import Any

from models import ThermalAssessment, ThermalStatus

logger = logging.getLogger("xiaomi_mesh_monitor.thermal")

_NEGATED_THERMAL_LOG = re.compile(
    r"\b(?:no|not|without|never|disabled|off)\s+(?:thermal\s+)?(?:thrott\w*|overheat\w*)|"
    r"\b(?:thrott\w*|overheat\w*)\s*[:=]?\s*(?:disabled|off|false|0)\b",
    re.IGNORECASE,
)


def _first_number(metrics: Mapping[str, Any], *keys: str) -> float | None:
    for key in keys:
        if key in metrics and metrics.get(key) is not None:
            value = _number(metrics.get(key))
            if value is not None:
                return value
    return None


def _number(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    try:
        number = float(value) if value is not None else None
    except (TypeError, ValueError, OverflowError):
        return None
    return number if number is not None and math.isfinite(number) else None


def _cpu_load_percent(metrics: Mapping[str, Any]) -> float | None:
    canonical = _number(metrics.get("cpu_load_percent"))
    if canonical is not None:
        return canonical if 0 <= canonical <= 100 else None
    legacy = _number(metrics.get("cpu_load"))
    if legacy is None or legacy < 0:
        return None
    percent = legacy * 100 if legacy <= 1 else legacy
    return percent if percent <= 100 else None


def _thermal_context(metrics: Mapping[str, Any]) -> tuple[float | None, float | None]:
    """Return a temperature/trip pair only when their relationship is known.

    SSH can report several thermal zones.  A highest temperature and a lowest
    trip point from separate zones are not evidence of thermal pressure, so a
    supplied ``thermal_zones`` structure takes precedence over legacy flat
    fields.  Flat fields remain usable only with one reported trip point.
    """
    zones = metrics.get("thermal_zones")
    if zones is not None:
        zone_values = zones.values() if isinstance(zones, Mapping) else zones
        if not isinstance(zone_values, Sequence) or isinstance(zone_values, (str, bytes)):
            return None, None
        pairs: list[tuple[float, float]] = []
        for zone in zone_values:
            if not isinstance(zone, Mapping):
                continue
            temperature = _number(zone.get("temperature_c", zone.get("temp")))
            raw_trips = zone.get("thermal_trip_points_c", zone.get("trip_points_c", ()))
            if not isinstance(raw_trips, Sequence) or isinstance(raw_trips, (str, bytes)):
                continue
            trips = [trip for item in raw_trips if (trip := _number(item)) is not None and trip > 0]
            if temperature is not None and trips:
                pairs.append((temperature, min(trips)))
        return max(pairs, key=lambda pair: pair[0] / pair[1]) if pairs else (None, None)

    temperature = _number(metrics.get("temperature_c"))
    raw_trips = metrics.get("thermal_trip_points_c") or ()
    if not isinstance(raw_trips, Sequence) or isinstance(raw_trips, (str, bytes)):
        return temperature, None
    trips = [trip for item in raw_trips if (trip := _number(item)) is not None and trip > 0]
    return (temperature, trips[0]) if len(trips) == 1 else (temperature, None)


def analyze_thermal(metrics: Mapping[str, Any]) -> ThermalAssessment:
    temperature, trip = _thermal_context(metrics)
    load_percent = _cpu_load_percent(metrics)
    current = _first_number(metrics, "cpu_frequency_hz", "scaling_cur_freq")
    maximum = _first_number(metrics, "cpu_max_frequency_hz", "scaling_max_freq")
    ratio = current / maximum if current is not None and maximum and maximum > 0 else None
    cooling_values: Sequence[Any] = metrics.get("cooling_states") or ()
    cooling_active = any((_number(item) or 0) > 0 for item in cooling_values)
    thermal_log = metrics.get("thermal_log")
    log_text = thermal_log.lower() if isinstance(thermal_log, str) else ""
    cleaned_log = _NEGATED_THERMAL_LOG.sub(" ", log_text)
    explicit_event = any(
        word in cleaned_log for word in ("thrott", "overheat", "thermal limit", "critical temperature")
    )
    packet_loss = _number(metrics.get("packet_loss_percent"))
    ping_ms = _number(metrics.get("ping_ms"))
    jitter_ms = _number(metrics.get("jitter_ms"))
    network_degraded = (
        (packet_loss is not None and packet_loss >= 5.0)
        or (ping_ms is not None and ping_ms >= 100.0)
        or (jitter_ms is not None and jitter_ms >= 30.0)
    )
    high_load = load_percent is not None and load_percent >= 70
    frequency_drop = ratio is not None and ratio <= 0.75
    at_trip = temperature is not None and trip is not None and temperature >= trip
    near_trip = temperature is not None and trip is not None and temperature >= trip * 0.90

    reasons: list[str] = []
    if at_trip:
        reasons.append("temperature reached a reported thermal trip point")
    elif near_trip:
        reasons.append("temperature is within 10% of a reported thermal trip point")
    if high_load:
        reasons.append("CPU load is high")
    if frequency_drop:
        reasons.append("current CPU frequency is at most 75% of reported maximum")
    if cooling_active:
        reasons.append("a cooling device reports an active state")
    if explicit_event:
        reasons.append("kernel log contains an explicit thermal/throttling event")
    if network_degraded:
        reasons.append("network quality shows elevated latency, jitter, or packet loss")

    # Confirmation requires load, frequency suppression, temperature context and
    # either active cooling or an explicit kernel event.
    if high_load and frequency_drop and (at_trip or near_trip) and (cooling_active or explicit_event):
        status = ThermalStatus.CONFIRMED
    elif (at_trip or near_trip) and (
        (frequency_drop and (high_load or cooling_active or explicit_event))
        or (high_load and (cooling_active or explicit_event))
    ):
        status = ThermalStatus.POSSIBLE_THROTTLING
    elif at_trip or near_trip or (explicit_event and temperature is not None):
        status = ThermalStatus.HOT
    elif temperature is not None and trip is not None:
        status = ThermalStatus.NORMAL
        reasons.append("temperature is below the reported thermal trip point")
    else:
        status = ThermalStatus.UNKNOWN
        if not reasons:
            reasons.append("insufficient temperature, trip point, frequency and cooling evidence")
    assessment = ThermalAssessment(
        status=status,
        reasons=tuple(reasons),
        temperature_c=temperature,
        trip_point_c=trip,
        frequency_ratio=ratio,
    )
    logger.info(
        "assessment=%s temperature=%s trip=%s frequency_ratio=%s reasons=%d",
        status.value,
        temperature,
        trip,
        ratio,
        len(reasons),
    )
    return assessment
