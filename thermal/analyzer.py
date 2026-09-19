"""Conservative multi-signal thermal throttling assessment."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from models import ThermalAssessment, ThermalStatus


def _number(value: Any) -> float | None:
    try:
        return float(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def analyze_thermal(metrics: Mapping[str, Any]) -> ThermalAssessment:
    temperature = _number(metrics.get("temperature_c"))
    trip_points = [_number(item) for item in (metrics.get("thermal_trip_points_c") or [])]
    valid_trips = [item for item in trip_points if item is not None and item > 0]
    trip = min(valid_trips) if valid_trips else None
    load = _number(metrics.get("cpu_load"))
    current = _number(metrics.get("cpu_frequency_hz") or metrics.get("scaling_cur_freq"))
    maximum = _number(metrics.get("cpu_max_frequency_hz") or metrics.get("scaling_max_freq"))
    ratio = current / maximum if current is not None and maximum and maximum > 0 else None
    cooling_values: Sequence[Any] = metrics.get("cooling_states") or ()
    cooling_active = any((_number(item) or 0) > 0 for item in cooling_values)
    log_text = str(metrics.get("thermal_log") or "").lower()
    explicit_event = any(word in log_text for word in ("thrott", "overheat", "thermal limit", "critical temperature"))
    high_load = load is not None and load >= 0.70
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

    # Confirmation requires load, frequency suppression, temperature context and
    # either active cooling or an explicit kernel event.
    if high_load and frequency_drop and (at_trip or near_trip) and (cooling_active or explicit_event):
        status = ThermalStatus.CONFIRMED
    elif (at_trip or near_trip) and frequency_drop and (high_load or cooling_active or explicit_event):
        status = ThermalStatus.POSSIBLE_THROTTLING
    elif at_trip or near_trip or explicit_event:
        status = ThermalStatus.HOT
    elif temperature is not None and trip is not None:
        status = ThermalStatus.NORMAL
        reasons.append("temperature is below the reported thermal trip point")
    else:
        status = ThermalStatus.UNKNOWN
        if not reasons:
            reasons.append("insufficient temperature, trip point, frequency and cooling evidence")
    return ThermalAssessment(
        status=status,
        reasons=tuple(reasons),
        temperature_c=temperature,
        trip_point_c=trip,
        frequency_ratio=ratio,
    )
