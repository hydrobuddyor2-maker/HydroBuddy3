"""Explicit local mixing scenarios using the existing FlahaX equilibrium kernel."""

from __future__ import annotations

import math
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, FiniteFloat

from .material_quality import audit_materials
from .solution_chemistry import solution_chemistry_report
from .solution_equilibrium import DeliveryError, assess_solution, chemistry


class InventoryChemistryEvidence(BaseModel):
    """Measured/explicit liquid-state evidence, not inferred from fertilizer labels."""

    model_config = ConfigDict(extra="forbid")
    solvent_kg_per_l: FiniteFloat | None = Field(default=None, gt=0)
    inorganic_carbon_mmol_per_l: FiniteFloat | None = Field(default=None, ge=0)
    alkalinity_mg_l_as_caco3: FiniteFloat | None = Field(default=None, ge=0)
    measured_ph: FiniteFloat | None = Field(default=None, ge=0, le=14)
    residual_charge_eq_per_kg_water: FiniteFloat | None = None
    allocate_solids: bool = False
    phase_scope: Literal["selected", "all_supported"] = "selected"


class ChemistryStream(BaseModel):
    model_config = ConfigDict(extra="forbid")
    solvent_kg: FiniteFloat = Field(gt=0)
    totals_mol_per_kg_water: dict[str, FiniteFloat] = Field(max_length=32)
    residual_charge_eq_per_kg_water: FiniteFloat = 0


class StockChemistryPoint(BaseModel):
    model_config = ConfigDict(extra="forbid")
    streams: list[ChemistryStream] = Field(min_length=1, max_length=13)
    temperature_c: FiniteFloat
    measured_ph: FiniteFloat | None = Field(default=None, ge=0, le=14)
    allocate_solids: bool = False
    phase_scope: Literal["selected", "all_supported"] = "selected"


def assess_stock_points(points: dict[str, StockChemistryPoint]) -> dict:
    """Mix analytical inventories on a solvent-mass basis, never average pH.

    These are explicit local scenarios, not inferred hydraulic mixing or
    confirmation that the supplied stream analyses match a recipe.
    """
    reports = {}
    bases = set(chemistry()["bases"])
    for name, point in points.items():
        streams = point.streams
        if any(
            set(stream.totals_mol_per_kg_water) - bases
            or any(value < 0 for value in stream.totals_mol_per_kg_water.values())
            or "CO3-2" not in stream.totals_mol_per_kg_water
            for stream in streams
        ):
            reports[name] = {
                "status": "not_screened",
                "reason": "invalid_or_missing_carbon_inventory",
                "temperature_c": point.temperature_c,
            }
            continue
        # Normalize weights first to avoid overflowing inventory products.
        scale = max(stream.solvent_kg for stream in streams)
        weights = [stream.solvent_kg / scale for stream in streams]
        total_weight = math.fsum(weights)
        weights = [weight / total_weight for weight in weights]
        components = set().union(*(stream.totals_mol_per_kg_water for stream in streams))
        totals = {
            component: math.fsum(
                weight * stream.totals_mol_per_kg_water.get(component, 0)
                for stream, weight in zip(streams, weights, strict=True)
            )
            for component in sorted(components)
        }
        residual = math.fsum(
            weight * stream.residual_charge_eq_per_kg_water for stream, weight in zip(streams, weights, strict=True)
        )
        try:
            report = assess_solution(
                totals,
                temperature_c=point.temperature_c,
                measured_ph=point.measured_ph,
                residual_charge=residual,
                allocate_solids=point.allocate_solids,
                phase_scope=point.phase_scope,
            )
        except DeliveryError as exc:
            report = {"status": "not_screened", "reason": exc.code, "details": str(exc)}
        report["temperature_c"] = point.temperature_c
        report["mixed_analytical_totals_mol_per_kg_water"] = totals
        report["solvent_mass_fractions"] = weights
        reports[name] = report
    return {
        "basis": "explicit_local_streams_not_verified_against_recipe",
        "kinetics": "not_computed",
        "points": reports,
    }


def assess_recipe_inventory(
    calculation, molar_masses, liquid_settings, *, derived_evidence=None, provisional_water=False
):
    """Screen the actual nutrient inventory at explicitly supplied liquid temperatures.

    A measured pH applies only at the current temperature. At other temperatures
    a closed-carbon charge-balance calculation needs an explicit residual charge.
    The 5 C grid is a sampled scenario, not proof of a continuous worst case.
    """
    liquid_settings = liquid_settings or {}
    evidence = {**(derived_evidence or {})}
    evidence.update(
        {key: value for key, value in (liquid_settings.get("chemistry_evidence") or {}).items() if value is not None}
    )
    current = liquid_settings.get("temperature_c")
    low = liquid_settings.get("temperature_min_c")
    high = liquid_settings.get("temperature_max_c")
    temperatures = {value for value in (low, current, high) if value is not None}
    if low is not None and high is not None:
        temperatures.update(value for value in range(5, 46, 5) if low <= value <= high)
    samples = []
    worst = {}
    snapshot = calculation.to_dict()
    for temperature in sorted(temperatures):
        measured_ph = evidence.get("measured_ph") if temperature == current else None
        residual = evidence.get("residual_charge_eq_per_kg_water")
        settings = {
            "temperature_c": temperature,
            "solvent_kg_per_l": evidence.get("solvent_kg_per_l"),
            "inorganic_carbon_mmol_per_l": evidence.get("inorganic_carbon_mmol_per_l"),
            "allocate_solids": evidence.get("allocate_solids", False),
            "phase_scope": evidence.get("phase_scope", "selected"),
            "measured_final_ph": measured_ph,
        }
        if residual is not None:
            settings["residual_charge_eq_per_kg_water"] = residual
        if measured_ph is None and residual is None:
            missing = ["residual_charge_eq_per_kg_water"]
            missing.extend(key for key in ("solvent_kg_per_l", "inorganic_carbon_mmol_per_l") if settings[key] is None)
            report = {"status": "insufficient_evidence", "missing": missing}
        else:
            report = solution_chemistry_report(calculation, molar_masses, settings, provisional_water=provisional_water)
        if provisional_water and report["status"] == "screened":
            report["model_limitations"] = (
                *report["model_limitations"],
                {"code": "source_water_derived_preparation_estimate"},
            )
        samples.append({"temperature_c": temperature, **report})
        if report["status"] != "screened":
            continue
        phases = {name: {"saturation_index": si} for name, si in report["all_phase_saturation_indices"].items()}
        for phase, item in phases.items():
            si = item["saturation_index"]
            if si is not None and (phase not in worst or si > worst[phase]["saturation_index"]):
                worst[phase] = {"temperature_c": temperature, "saturation_index": si}
    detected = any(item["saturation_index"] > 1e-7 for item in worst.values())
    full = bool(samples) and all(item["status"] == "screened" and not item.get("model_limitations") for item in samples)
    return {
        "status": "supersaturation_detected" if detected else "sampled_no_supersaturation" if full else "incomplete",
        "coverage": "sampled_points_only",
        "physical_approval": False,
        "temperature_min_c": low,
        "temperature_c": current,
        "temperature_max_c": high,
        "missing": [] if temperatures else ["temperature_c"],
        "material_quality": audit_materials(calculation.used_materials, molar_masses),
        "known_elements_mg_per_l": snapshot["elements_mg_per_l"],
        "fertilizer_elements_mg_per_l": snapshot["fertilizer_elements_mg_per_l"],
        "water_data_status": snapshot["water_data_status"],
        "water_basis": snapshot["water_blend"],
        "samples": samples,
        "worst_checked_by_phase": worst,
    }


def derive_complete_mix_evidence(streams, final_liters):
    """Derive solvent and carbon inventory from delivered stream volumes.

    This is an ideal completely mixed, additive-volume, closed-carbon batch.
    No injection order, local mixing time or pipe geometry is inferred.
    """
    if not streams or any(
        evidence.get("solvent_kg_per_l") is None or evidence.get("inorganic_carbon_mmol_per_l") is None
        for _, _, evidence in streams
    ):
        return {"status": "insufficient_evidence", "missing": ["stream_solvent_mass_or_inorganic_carbon"]}

    def finite_number(value):
        try:
            return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)
        except OverflowError:
            return False

    if (
        not finite_number(final_liters)
        or final_liters <= 0
        or len({name for name, _, _ in streams}) != len(streams)
        or any(
            not finite_number(volume)
            or volume <= 0
            or not finite_number(evidence["solvent_kg_per_l"])
            or evidence["solvent_kg_per_l"] <= 0
            or not finite_number(evidence["inorganic_carbon_mmol_per_l"])
            or evidence["inorganic_carbon_mmol_per_l"] < 0
            or (
                evidence.get("residual_charge_eq_per_kg_water") is not None
                and not finite_number(evidence["residual_charge_eq_per_kg_water"])
            )
            for _, volume, evidence in streams
        )
    ):
        return {"status": "inconsistent_stream_inventory", "reason": "invalid_or_duplicate_stream"}

    invalid_arithmetic = {"status": "inconsistent_stream_inventory", "reason": "nonfinite_or_zero_solvent_inventory"}
    try:
        delivered_liters = math.fsum(volume for _, volume, _ in streams)
        if not math.isfinite(delivered_liters):
            return invalid_arithmetic
        if not math.isclose(delivered_liters, final_liters, rel_tol=1e-9, abs_tol=1e-9):
            return {
                "status": "inconsistent_stream_inventory",
                "reason": "stream_volume_balance_failed",
                "delivered_liters": delivered_liters,
                "final_liters": final_liters,
            }
        masses = {name: volume * evidence["solvent_kg_per_l"] for name, volume, evidence in streams}
        if any(not math.isfinite(mass) or mass <= 0 for mass in masses.values()):
            return invalid_arithmetic
        total = math.fsum(masses.values())
        carbon = math.fsum(volume * evidence["inorganic_carbon_mmol_per_l"] for _, volume, evidence in streams)
        derived = {"solvent_kg_per_l": total / final_liters, "inorganic_carbon_mmol_per_l": carbon / final_liters}
        if all(evidence.get("residual_charge_eq_per_kg_water") is not None for _, _, evidence in streams):
            derived["residual_charge_eq_per_kg_water"] = (
                math.fsum(masses[name] * evidence["residual_charge_eq_per_kg_water"] for name, _, evidence in streams)
                / total
            )
        if not all(map(math.isfinite, derived.values())) or derived["solvent_kg_per_l"] <= 0:
            return invalid_arithmetic
    except (OverflowError, ValueError, ZeroDivisionError):
        return invalid_arithmetic
    return {
        "status": "derived",
        "basis": "ideal_complete_mix_closed_carbon_additive_volume",
        "stream_solvent_kg": masses,
        "derived_evidence": derived,
    }
