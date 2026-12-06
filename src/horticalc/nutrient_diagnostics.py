"""Mass-balance diagnostics independent of the solver objective and tolerance."""

from __future__ import annotations

from math import isfinite
from typing import Any

from .chemistry import ALLOWED_TARGET_KEYS
from .water_evidence import WaterValue, evidence_status

# Alternative analytical representations supported by the existing water core.
WATER_EVIDENCE = {
    "N_NO3": ("NO3",),
    "N_NH4": ("NH4",),
    "N_UREA": (),
    "P": ("P", "PO4", "P2O5"),
    "K": ("K", "K2O"),
    "Ca": ("Ca", "CaO"),
    "Mg": ("Mg", "MgO"),
    "Na": ("Na", "Na2O"),
    "S": ("S", "SO4"),
    "Si": ("SiO2",),
    "HCO3": ("HCO3",),
}


def water_data_state(
    key: str,
    water_input: dict[str, WaterValue],
    osmosis_percent: float,
    ro_water_input: dict[str, WaterValue] | None = None,
) -> str:
    if ro_water_input is not None and osmosis_percent > 0.0:
        ro_state = water_data_state(key, ro_water_input, 0.0)
        if osmosis_percent == 100.0:
            return ro_state
        well_state = water_data_state(key, water_input, 0.0)
        if well_state == ro_state:
            return well_state
        return "partial" if {"reported", "partial"} & {well_state, ro_state} else "unknown"
    if osmosis_percent == 100.0:
        return "assumed_zero_ro"

    def reported(name: str) -> bool:
        return evidence_status(water_input.get(name)) in {"explicit_zero", "reported_value"}

    if key == "N_total":
        present = [reported(k) for k in ("NO3", "NH4")]
        if all(present):
            return "reported"
        return "partial" if any(present) else "unknown"
    if key == "HCO3":
        if any(reported(k) for k in ("CaCO3", "KH")):
            return "partial"  # Bicarbonate-equivalent inventory, not measured HCO3.
        if reported("HCO3"):
            return "reported"
    states = [evidence_status(water_input.get(k)) for k in WATER_EVIDENCE.get(key, (key,))]
    if any(state in {"explicit_zero", "reported_value"} for state in states):
        return "reported"
    if "below_detection_limit" in states:
        return "below_detection_limit"
    if "trace" in states:
        return "trace"
    return "unknown"


def build_nutrient_diagnostics(
    targets: dict[str, float],
    water_input: dict[str, WaterValue],
    water_elements: dict[str, float],
    achieved: dict[str, float],
    osmosis_percent: float,
    *,
    fertilizer_elements: dict[str, float] | None = None,
    ro_water_input: dict[str, WaterValue] | None = None,
) -> dict[str, Any]:
    """Preserve unknowns; computed mass from supplied inputs is a lower bound.

    The existing solver may provisionally assume omitted water analytes contribute
    zero. That assumption is NOT a measurement. A positive lower bound can
    prove excess, but an incomplete analysis cannot establish a deficit.
    """
    rows = {}
    for key in sorted(ALLOWED_TARGET_KEYS | set(targets) | set(achieved)):
        target = targets.get(key)
        water = water_elements.get(key, 0.0)
        if fertilizer_elements is None:
            final = achieved.get(key, 0.0)
            fertilizer = max(0.0, final - water)
        else:
            # HydroBuddy reports the source-water and fertilizer masses separately.
            fertilizer = fertilizer_elements.get(key, 0.0)
            final = water + fertilizer
        water_state = water_data_state(key, water_input, osmosis_percent, ro_water_input)
        known = water_state in ("reported", "assumed_zero_ro")
        excess = None if target is None else max(0.0, water - target)
        final_excess = None if target is None else max(0.0, final - target)
        # Only numerical noise is suppressed; no agronomic tolerance is imposed.
        epsilon = 1e-9 * max(1.0, abs(target)) if target is not None else 0.0
        water_exceeds = excess is not None and excess > epsilon
        final_exceeds = final_excess is not None and final_excess > epsilon
        rows[key] = {
            "target_mg_per_l": target,
            "target_state": "unspecified" if target is None else ("explicit_zero" if target == 0 else "specified"),
            "water_state": water_state,
            "water_value_state": (
                "model_assumption"
                if water_state == "assumed_zero_ro"
                else ("explicit_zero" if water == 0.0 else "reported_value")
                if known
                else water_state
            ),
            "water_mg_per_l": water if known else None,
            "water_known_contribution_mg_per_l": water,
            "fertilizer_mg_per_l": fertilizer,
            "final_mg_per_l": final if known else None,
            "final_known_contribution_mg_per_l": final,
            "water_excess_mg_per_l": excess if known or water_exceeds else None,
            "water_delta_mg_per_l": water - target if target is not None and known else None,
            # A nonnegative fertilizer dose cannot remove the water contribution.
            "water_prevents_exact_target": water_exceeds if target is not None and (known or water_exceeds) else None,
            "net_need_mg_per_l": max(0.0, target - water) if target is not None and known else None,
            "final_excess_mg_per_l": final_excess if known or final_exceeds else None,
            "excess_is_lower_bound": not known and (water_exceeds or final_exceeds),
            "final_deficit_mg_per_l": max(0.0, target - final) if target is not None and known else None,
            "delta_known_contribution_mg_per_l": final - target if target is not None else None,
            "delta_mg_per_l": final - target if target is not None and known else None,
            "delta_percent": (final - target) / target * 100.0 if target and known else None,
            "water_exceeds_target": water_exceeds if target is not None and (known or water_exceeds) else None,
            "final_exceeds_target": final_exceeds if target is not None and (known or final_exceeds) else None,
        }
    return {
        "elements": rows,
        "water_target_exceeded": [key for key, row in rows.items() if row["water_exceeds_target"] is True],
        "final_target_exceeded": [key for key, row in rows.items() if row["final_exceeds_target"] is True],
        "unknown_water_targets": [
            key for key, row in rows.items() if row["target_mg_per_l"] is not None and row["water_mg_per_l"] is None
        ],
        "basis": "reported_water_and_fertilizer_mass; omitted_water_values_are_unknown",
        "legacy_numeric_fields_are_provisional": True,
        "water_evidence": {
            key: {"value": value, "status": evidence_status(value)} for key, value in water_input.items()
        },
    }


def normalize_nutrient_bounds(values: Any) -> dict[str, dict[str, float]]:
    """Explicit concentration limits in elemental mg/L."""
    if values is None:
        return {}
    if not isinstance(values, dict):
        raise ValueError("nutrient_bounds_mg_per_l must be an object")
    bounds = {}
    for key, sides in values.items():
        if key not in ALLOWED_TARGET_KEYS or not isinstance(sides, dict) or not sides:
            raise ValueError(f"Invalid nutrient bounds for {key}")
        if set(sides) - {"minimum", "maximum"}:
            raise ValueError(f"Invalid nutrient bound name for {key}")
        try:
            invalid = any(
                isinstance(value, bool) or not isinstance(value, (int, float)) or not isfinite(value) or value < 0
                for value in sides.values()
            )
        except OverflowError:
            invalid = True
        if invalid:
            raise ValueError(f"Nutrient bounds must be finite and nonnegative for {key}")
        if sides.get("minimum", 0) > sides.get("maximum", float("inf")):
            raise ValueError(f"Minimum nutrient bound exceeds maximum for {key}")
        bounds[key] = dict(sides)
    return bounds


def assess_target_feasibility(
    rows: dict[str, Any],
    matrix: Any,
    fixed: Any,
    variable_mask: Any,
    upper_bounds: Any,
    nutrient_bounds: dict[str, dict[str, float]] | None = None,
    *,
    dose_costs: Any = None,
    economic_weights: list[float] | None = None,
) -> dict[str, Any]:
    """Independent linear feasibility certificate; never changes the fertilizer solution.

    All explicit targets, including report-only and zero, are tested together.
    Unknown water is a nonnegative lower bound, not a measured zero.
    """
    import numpy as np
    from scipy.optimize import linprog

    nutrient_bounds = nutrient_bounds or {}
    keys = [key for key, row in rows.items() if row["target_mg_per_l"] is not None or key in nutrient_bounds]
    if not keys:
        return {"status": "no_targets", "warnings": [], "relative_tolerance": 0.002}
    fixed_mass = matrix @ fixed
    variable = matrix[:, variable_mask]
    limits = upper_bounds[variable_mask]
    inequalities = []
    rhs = []
    warnings = []
    unknown = []
    checks = {}
    target_deviations = []
    for i, key in enumerate(keys):
        row = rows[key]
        target = row["target_mg_per_l"]
        declared = nutrient_bounds.get(key)
        tolerance = max(1e-7, 0.002 * target) if target is not None else 0.0
        if declared is None:
            lower = max(0.0, target - tolerance)
            upper = target + tolerance
        else:
            lower = declared.get("minimum")
            upper = declared.get("maximum")
        if target == 0:
            upper = min(upper, 1e-7) if upper is not None else 1e-7
        water = row["water_known_contribution_mg_per_l"]
        base = water + float(fixed_mass[i])
        known = row["water_mg_per_l"] is not None
        if upper is not None:
            inequalities.append(variable[i])
            rhs.append(upper - base)
        if not known:
            unknown.append(key)
        elif lower is not None:
            inequalities.append(-variable[i])
            rhs.append(base - lower)
        # A declared bound constrains the fit; it cannot turn a missed target into a verified target.
        # The independent feasibility/economics certificate intersects the two ranges.
        if declared is not None and target is not None:
            inequalities.append(variable[i])
            rhs.append(target + tolerance - base)
            if known:
                inequalities.append(-variable[i])
                rhs.append(base - max(0.0, target - tolerance))
        if row["water_prevents_exact_target"] or (upper is not None and water > upper):
            amount = row["water_excess_mg_per_l"] if row["water_prevents_exact_target"] else water - upper
            warnings.append({"code": "water_excess", "element": key, "amount_mg_per_l": amount})
        if upper is not None and water <= upper < base:
            warnings.append({"code": "fixed_dose_excess", "element": key, "amount_mg_per_l": base - upper})
        if known and lower is not None:
            maximum = base
            for coefficient, cap in zip(variable[i], limits, strict=True):
                if coefficient > 0:
                    maximum += float(coefficient * cap)
            if maximum < lower:
                warnings.append({"code": "insufficient_supply", "element": key, "amount_mg_per_l": lower - maximum})
        if not known:
            warnings.append({"code": "missing_water_analysis", "element": key})
        final = row["final_known_contribution_mg_per_l"]
        if target is not None and known and abs(final - target) > tolerance + 1e-12 * max(1.0, target):
            target_deviations.append(key)
        above = upper is not None and final > upper and not np.isclose(final, upper, rtol=1e-12, atol=0)
        below = known and lower is not None and final < lower and not np.isclose(final, lower, rtol=1e-12, atol=0)
        if above:
            warnings.append({"code": "final_excess", "element": key, "amount_mg_per_l": final - upper})
        if below:
            warnings.append({"code": "final_deficit", "element": key, "amount_mg_per_l": lower - final})
        checks[key] = {
            "minimum_mg_per_l": lower,
            "maximum_mg_per_l": upper,
            "final_mg_per_l": final if known else None,
            "status": "outside" if above or below else "within" if known else "unknown",
            "basis": "declared" if declared is not None else "legacy_target_tolerance",
        }

    coefficients = np.asarray(inequalities).reshape(len(rhs), variable.shape[1])
    limits_rhs = np.asarray(rhs)
    # Nonnegative fertilizer amounts cannot remedy a negative upper budget
    # when every coefficient in that row is nonnegative.
    if np.any((limits_rhs < 0) & np.all(coefficients >= 0, axis=1)):
        status = "infeasible"
    elif variable.shape[1] == 0:
        status = "infeasible" if np.any(limits_rhs < 0) else "feasible"
    elif not rhs:
        status = "feasible"
    else:
        result = linprog(
            np.zeros(variable.shape[1]) if dose_costs is None else dose_costs[variable_mask],
            A_ub=coefficients,
            b_ub=limits_rhs,
            bounds=[(0.0, None if np.isinf(cap) else float(cap)) for cap in limits],
            method="highs",
        )
        status = "infeasible" if result.status == 2 else "undetermined"
        if result.success:
            point = result.x
            lhs = coefficients @ point
            scale = np.maximum(np.abs(coefficients) @ np.abs(point), np.abs(limits_rhs))
            if (
                np.all(np.isfinite(point))
                and np.all(point >= 0)
                and np.all(point <= limits)
                and np.all(lhs <= limits_rhs + 1e-6 * scale)
            ):
                status = "feasible"
                if economic_weights is not None:
                    weights = fixed.copy()
                    weights[variable_mask] = point
                    economic_weights.extend(weights.tolist())
    if status == "feasible" and unknown:
        status = "undetermined_missing_water"
    if status == "infeasible":
        warnings.append({"code": "targets_incompatible"})
    result_matches_targets = not target_deviations and all(check["status"] == "within" for check in checks.values())
    return {
        "status": status,
        "result_matches_targets": result_matches_targets,
        "application_status": "verified_targets" if status == "feasible" and result_matches_targets else "draft_only",
        "warnings": warnings,
        "relative_tolerance": 0.002,
        "absolute_tolerance_floor_mg_per_l": 1e-7,
        "tested_targets": keys,
        "constraint_checks": checks,
        "target_deviations": target_deviations,
        "unknown_water_targets": unknown,
    }
