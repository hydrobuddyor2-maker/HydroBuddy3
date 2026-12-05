"""Deterministic analytical inventory bounds, not a probability or chemistry model.

Reference design: FlahaX ratio_analysis_uncertainty.py (Apache-2.0),
analytical interval approach. Reuses Horticalc's own unit conversions.
"""

from __future__ import annotations

from math import isfinite

from .chemistry import ALLOWED_TARGET_KEYS
from .nutrient_diagnostics import WATER_EVIDENCE
from .validation import non_negative_float


def validate_inventory_options(options, volume):
    """Validate analytical error inputs without assuming missing values."""
    required = {
        "solid_weighing_error_g",
        "liquid_dosing_error_ml",
        "volume_error_liters",
        "water_relative_error",
    }
    if not isinstance(options, dict) or set(options) != required:
        raise ValueError("Supply all four inventory_uncertainty error bounds")
    limits = {}
    for key in required:
        if isinstance(options[key], bool):
            raise ValueError(f"{key} must be numeric")
        limits[key] = non_negative_float(options[key], key)
    relative = limits["water_relative_error"]
    volume_error = limits["volume_error_liters"]
    if relative > 1 or volume_error >= volume:
        raise ValueError("Water relative error must be <= 1 and final volume must remain positive")
    return limits


def inventory_bounds(calculation, options):
    """Bound known product doses and water, explicitly leaving unknown upper bounds."""
    from .core import _compute_nitrogen, _compute_oxides_and_elements, normalize_water_profile

    volume = calculation.liters
    limits = validate_inventory_options(options, volume)
    relative = limits["water_relative_error"]
    volume_error = limits["volume_error_liters"]

    report = calculation.contribution_balance()
    mm = calculation.contribution_molar_masses
    source_bounds = {}
    for name, analysis in (("well", calculation.water_input_mg_l), ("ro", calculation.ro_water_input_mg_l)):
        source = report["water_sources"][name]
        fraction = source["volume_fraction"]
        bounds = {}
        for key in sorted(ALLOWED_TARGET_KEYS - {"N_total"}):
            state = source["data_status"][key]
            known = source["known_contribution_mg_per_l"][key]
            lower = max(0.0, known * (1 - relative))
            upper = None
            if state in {"not_used", "assumed_zero_ro"}:
                lower = upper = 0.0
            elif state == "reported":
                upper = known * (1 + relative)
            elif state == "below_detection_limit" and key != "HCO3":
                candidates = []
                for raw_key in WATER_EVIDENCE.get(key, (key,)):
                    raw = (analysis or {}).get(raw_key)
                    if isinstance(raw, str) and raw.startswith("<"):
                        forms = normalize_water_profile(mm, {raw_key: float(raw[1:])})
                        elements, _, _ = _compute_nitrogen(mm, {}, forms, calculation.contribution_urea_as_nh4)
                        _compute_oxides_and_elements(mm, {}, forms, elements)
                        if key in elements:
                            candidates.append(elements[key] * fraction)
                if candidates:
                    upper = min(candidates)
            bounds[key] = {"lower": lower, "upper": upper, "data_status": state}
        nitrogen = [bounds[key] for key in ("N_NO3", "N_NH4")]
        bounds["N_total"] = {
            "lower": sum(row["lower"] for row in nitrogen),
            "upper": sum(row["upper"] for row in nitrogen)
            if all(row["upper"] is not None for row in nitrogen)
            else None,
            "data_status": source["data_status"]["N_total"],
        }
        source_bounds[name] = bounds

    products = calculation.fertilizer_contributions()
    elements = {}
    for key in sorted(ALLOWED_TARGET_KEYS):
        water = [bounds[key] for bounds in source_bounds.values()]
        lower = sum(row["lower"] for row in water)
        upper = sum(row["upper"] for row in water) if all(row["upper"] is not None for row in water) else None
        fertilizer_lower = fertilizer_upper = 0.0
        for name, amounts in products.items():
            dose = calculation.material_doses[name]
            material = calculation.used_materials[name]
            error = limits["liquid_dosing_error_ml" if material.liquid else "solid_weighing_error_g"]
            value = amounts.get(key, 0.0)
            fertilizer_lower += value * max(0.0, dose - error) / dose * volume / (volume + volume_error)
            fertilizer_upper += value * (dose + error) / dose * volume / (volume - volume_error)
        lower += fertilizer_lower
        upper = upper + fertilizer_upper if upper is not None else None
        if not isfinite(lower) or (upper is not None and not isfinite(upper)):
            raise ValueError("Inventory uncertainty bounds overflow")
        elements[key] = {"lower_mg_per_l": lower, "upper_mg_per_l": upper}
    return {
        "status": "conditional_inventory_bounds",
        "inputs": limits,
        "elements": elements,
        "water_source_bounds_mg_per_l": source_bounds,
        "basis": "independent_nonnegative_dose_errors_fixed_assay_and_water_volume_fractions",
        "not_assessed": ["assay_error", "injection_flow_error", "ph", "ec", "precipitation", "statistical_confidence"],
    }
