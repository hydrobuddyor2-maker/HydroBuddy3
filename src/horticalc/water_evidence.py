"""Preserve laboratory evidence independently of the numeric calculation."""

from __future__ import annotations

from typing import TypeAlias

from .chemistry import ALLOWED_WATER_KEYS
from .validation import non_negative_float, positive_float

WaterValue: TypeAlias = float | str | None


class WaterValueError(ValueError):
    def __init__(self, key: str, reason: str) -> None:
        self.key = key
        super().__init__(f"water_mg_l.{key}: {reason}")


def parse_water_value(value: object, key: str) -> WaterValue:
    if value is None:
        return None
    if isinstance(value, bool):
        raise ValueError(f"Invalid value for {key}")
    if isinstance(value, str):
        token = value.strip()
        if token.casefold() in {"unknown", "not measured", "nd"}:
            return "unknown"
        if token.casefold() == "trace":
            return "Trace"
        if token.startswith("<"):
            limit = positive_float(token[1:].strip(), key)
            # Keep the existing canonical form only when it round-trips exactly.
            # The default :g format otherwise silently rounds to six digits.
            compact = f"{limit:g}"
            return "<" + (compact if float(compact) == limit else repr(limit))
    return non_negative_float(value, key)


def validate_water_values(values: dict) -> dict[str, WaterValue]:
    if not isinstance(values, dict):
        raise ValueError("Water values must be a mapping")
    result = {}
    for key, value in values.items():
        if key not in ALLOWED_WATER_KEYS:
            raise ValueError(f"Invalid water key: {key}")
        try:
            result[key] = parse_water_value(value, key)
        except ValueError as exc:
            raise WaterValueError(key, str(exc)) from exc
    return result


def quantified_water(values: dict) -> dict[str, float]:
    return {key: value for key, value in validate_water_values(values).items() if isinstance(value, float)}


def evidence_status(value: WaterValue) -> str:
    if value is None or value == "unknown":
        return "unknown"
    if isinstance(value, str):
        return "below_detection_limit" if value.startswith("<") else "trace"
    return "explicit_zero" if value == 0 else "reported_value"
