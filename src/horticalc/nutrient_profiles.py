from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from .chemistry import ALLOWED_TARGET_KEYS
from .inventory_uncertainty import validate_inventory_options
from .nutrient_diagnostics import normalize_nutrient_bounds
from .solution_chemistry import validate_solution_chemistry_schema
from .solver_config import validate_solver_config
from .validation import non_negative_float, percentage_float, positive_float, unique_strings
from .water_evidence import validate_water_values

NUTRIENT_SOLUTION_SETUP_FIELDS = frozenset(
    {
        "liters",
        "water_profile",
        "water_mg_l",
        "ro_mg_per_l",
        "osmosis_percent",
        "fertilizers_allowed",
        "fixed_grams",
        "ph_adjuster_names",
        "urea_as_nh4",
        "solver_config",
        "nutrient_bounds_mg_per_l",
        "inventory_uncertainty",
        "solution_chemistry",
        "fertilizer_prices_per_kg",
        "fertilizer_stock_kg",
        "stock_solution",
        "advisory_nutrient_bounds",
    }
)


def _field_location(location: str, field: str) -> str:
    return f"{location}: {field}" if location else field


def _non_negative_mapping(value: Any, *, location: str, allowed_keys: set[str] | None = None) -> dict[str, float]:
    if not isinstance(value, Mapping):
        raise ValueError(f"{location} must be a mapping")
    result: dict[str, float] = {}
    for raw_key, raw_value in value.items():
        key = str(raw_key).strip()
        if not key:
            raise ValueError(f"{location} must contain non-empty keys")
        if key in result:
            raise ValueError(f"{location} must not contain duplicate normalized keys: {key}")
        if allowed_keys is not None and key not in allowed_keys:
            raise ValueError(f"Invalid target key: {key}")
        result[key] = non_negative_float(raw_value, f"{location}.{key}")
    return result


def _fertilizer_names(value: Any, *, location: str) -> list[str]:
    if not isinstance(value, list):
        raise ValueError(f"{location} must be a list")
    names = [str(entry).strip() for entry in value]
    if any(not name for name in names):
        raise ValueError(f"{location} must contain non-empty names")
    return unique_strings(names, location)


def normalize_nutrient_solution_data(
    value: Mapping[str, Any],
    *,
    location: str = "",
    fallback_name: str | None = None,
) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise ValueError(f"{location or 'Nutrient solution'} must be a mapping")

    raw_name = value.get("name") or fallback_name
    if not isinstance(raw_name, str) or not raw_name.strip():
        raise ValueError(f"{_field_location(location, 'name')} must be a non-empty string")
    raw_source = value.get("source")
    if raw_source is not None and not isinstance(raw_source, str):
        raise ValueError(f"{_field_location(location, 'source')} must be a string")

    targets_location = _field_location(location, "targets_mg_per_l")
    result: dict[str, Any] = {
        "name": raw_name.strip(),
        "source": raw_source or "",
        "targets_mg_per_l": _non_negative_mapping(
            value.get("targets_mg_per_l", {}),
            location=targets_location,
            allowed_keys=set(ALLOWED_TARGET_KEYS),
        ),
    }

    if "liters" in value:
        result["liters"] = positive_float(value["liters"], _field_location(location, "liters"))
    if "water_profile" in value:
        water_profile = value["water_profile"]
        if not isinstance(water_profile, str) or not water_profile.strip():
            raise ValueError(f"{_field_location(location, 'water_profile')} must be a non-empty string")
        result["water_profile"] = water_profile.strip()
    for field in ("water_mg_l", "ro_mg_per_l"):
        if field in value:
            result[field] = validate_water_values(value[field])
    if "ro_mg_per_l" in result and "water_mg_l" not in result:
        raise ValueError("A measured RO snapshot requires a well-water snapshot; use an empty mapping if unavailable")
    if "osmosis_percent" in value:
        result["osmosis_percent"] = percentage_float(
            value["osmosis_percent"],
            _field_location(location, "osmosis_percent"),
        )

    fertilizers_allowed: list[str] | None = None
    if "fertilizers_allowed" in value:
        fertilizers_allowed = _fertilizer_names(
            value["fertilizers_allowed"],
            location=_field_location(location, "fertilizers_allowed"),
        )
        result["fertilizers_allowed"] = fertilizers_allowed
    if "fertilizer_prices_per_kg" in value:
        field = "fertilizer_prices_per_kg"
        prices = _non_negative_mapping(value[field], location=_field_location(location, field))
        if fertilizers_allowed is None or set(prices) != set(fertilizers_allowed):
            raise ValueError("A price per kg is required for every allowed fertilizer")
        result[field] = prices
    if "fertilizer_stock_kg" in value:
        field = "fertilizer_stock_kg"
        result[field] = _non_negative_mapping(value[field], location=_field_location(location, field))
    if "fixed_grams" in value:
        fixed_grams = _non_negative_mapping(
            value["fixed_grams"],
            location=_field_location(location, "fixed_grams"),
        )
        outside_allowed = sorted(set(fixed_grams) - set(fertilizers_allowed or []))
        if outside_allowed:
            raise ValueError(
                f"{_field_location(location, 'fixed_grams')} not in fertilizers_allowed: {outside_allowed}"
            )
        result["fixed_grams"] = fixed_grams
    if "ph_adjuster_names" in value:
        adjusters = _fertilizer_names(
            value["ph_adjuster_names"], location=_field_location(location, "ph_adjuster_names")
        )
        if any(result.get("fixed_grams", {}).get(name, 0) <= 0 for name in adjusters):
            raise ValueError("ph_adjuster_names must identify positive fixed doses")
        result["ph_adjuster_names"] = adjusters
    if "urea_as_nh4" in value:
        if not isinstance(value["urea_as_nh4"], bool):
            raise ValueError(f"{_field_location(location, 'urea_as_nh4')} must be a boolean")
        result["urea_as_nh4"] = value["urea_as_nh4"]
    if "solver_config" in value:
        result["solver_config"] = validate_solver_config(value["solver_config"] or {})
    if "nutrient_bounds_mg_per_l" in value:
        result["nutrient_bounds_mg_per_l"] = normalize_nutrient_bounds(value["nutrient_bounds_mg_per_l"])
    if "advisory_nutrient_bounds" in value:
        advisory = value["advisory_nutrient_bounds"]
        if not isinstance(advisory, bool):
            raise ValueError(f"{_field_location(location, 'advisory_nutrient_bounds')} must be a boolean")
        result["advisory_nutrient_bounds"] = advisory
    if value.get("stock_solution") is not None:
        from .stock_solutions import migrate_stock_settings

        result["stock_solution"] = migrate_stock_settings(value["stock_solution"]).model_dump()
    if "solution_chemistry" in value:
        result["solution_chemistry"] = validate_solution_chemistry_schema(value["solution_chemistry"])
    if "inventory_uncertainty" in value:
        if "liters" not in result:
            raise ValueError("Inventory uncertainty requires the saved batch volume")
        result["inventory_uncertainty"] = validate_inventory_options(value["inventory_uncertainty"], result["liters"])
    return result


def nutrient_solution_has_setup(value: Mapping[str, Any]) -> bool:
    return any(field in value for field in NUTRIENT_SOLUTION_SETUP_FIELDS)
