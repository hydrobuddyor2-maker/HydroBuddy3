"""Adapt Horticalc's final nutrient inventory to the aqueous chemistry kernel."""

from __future__ import annotations

from math import isclose

from .material_quality import audit_materials
from .measured_water import balance_water_analysis
from .nutrient_diagnostics import water_data_state
from .solution_equilibrium import DeliveryError, assess_solution, number

COMPONENTS = {
    "Ca": ("Ca+2", "Ca"),
    "Mg": ("Mg+2", "Mg"),
    "K": ("K+", "K"),
    "Na": ("Na+", "Na"),
    "Cl": ("Cl-", "Cl"),
    "N_NO3": ("NO3-", "N"),
    "N_NH4": ("NH4+", "N"),
    "S": ("SO4-2", "S"),
    "P": ("PO4-3", "P"),
    "B": ("H3BO3", "B"),
    "Mn": ("Mn+2", "Mn"),
    "Zn": ("Zn+2", "Zn"),
    "Cu": ("Cu+2", "Cu"),
    "Mo": ("MoO4-2", "Mo"),
}


def validate_solution_chemistry_schema(settings):
    if not isinstance(settings, dict):
        raise ValueError("solution_chemistry must be an object")
    allowed = {
        "allocate_solids",
        "phase_scope",
        "temperature_c",
        "measured_final_ph",
        "solvent_kg_per_l",
        "inorganic_carbon_mmol_per_l",
        "residual_charge_eq_per_kg_water",
    }
    if set(settings) - allowed:
        raise ValueError("Unsupported solution_chemistry option")

    if not isinstance(settings.get("allocate_solids", False), bool):
        raise ValueError("solution_chemistry.allocate_solids must be boolean")
    if settings.get("phase_scope", "selected") not in ("selected", "all_supported"):
        raise ValueError("solution_chemistry.phase_scope must be selected or all_supported")
    return dict(settings)


def solution_chemistry_report(calculation, molar_masses, settings, *, provisional_water=False):
    if settings is None:
        return None
    settings = validate_solution_chemistry_schema(settings)

    quality = audit_materials(calculation.used_materials, molar_masses)
    if any(item["blocks_equilibrium"] for item in quality.values()):
        return {"status": "not_screened", "reason": "material_identity_not_qualified", "material_quality": quality}

    allocate_solids = settings.get("allocate_solids", False)
    phase_scope = settings.get("phase_scope", "selected")
    temperature = settings.get("temperature_c")
    density = settings.get("solvent_kg_per_l")
    carbon = settings.get("inorganic_carbon_mmol_per_l")
    missing = [
        key
        for key, value in (
            ("temperature_c", temperature),
            ("solvent_kg_per_l", density),
            ("inorganic_carbon_mmol_per_l", carbon),
        )
        if value is None
    ]
    unknown_water = [
        key
        for key in (*COMPONENTS, "Fe")
        if water_data_state(
            key,
            calculation.water_input_mg_l,
            calculation.osmosis_percent,
            calculation.ro_water_input_mg_l,
        )
        not in {"reported", "assumed_zero_ro"}
    ]
    if not provisional_water:
        missing.extend(unknown_water)
    if missing:
        return {"status": "insufficient_evidence", "missing": missing, "material_quality": quality}

    values = calculation.elements_mg_l
    if any(values.get(key, 0) > 0 for key in ("Fe", "N_UREA", "Si", "Se")):
        return {
            "status": "unsupported_inventory",
            "reason": "The recipe inventory does not identify iron valence, ligand, or unsupported species adequately.",
            "components": [key for key in ("Fe", "N_UREA", "Si", "Se") if values.get(key, 0) > 0],
            "material_quality": quality,
        }

    try:
        solvent = number(density, "solvent_kg_per_l", positive=True)
        total_carbon = number(carbon, "inorganic_carbon_mmol_per_l")
        residual = number(settings.get("residual_charge_eq_per_kg_water", 0), "residual_charge", minimum=None)
        totals = {
            species: (values.get(key, 0.0) / molar_masses[mass_key]) / (1000 * solvent)
            for key, (species, mass_key) in COMPONENTS.items()
        }
        totals["CO3-2"] = total_carbon / (1000 * solvent)
        report = assess_solution(
            totals,
            temperature_c=number(temperature, "temperature_c", minimum=None),
            measured_ph=settings.get("measured_final_ph"),
            residual_charge=residual,
            allocate_solids=allocate_solids,
            phase_scope=phase_scope,
        )
        report["water_basis"] = calculation.water_blend_report()
        report["material_quality"] = quality
        unknown = [name for name, item in quality.items() if item["status"] == "identity_unknown"]
        if unknown:
            report["model_limitations"] = (
                *report["model_limitations"],
                {"code": "unverified_material_identity_declared_forms_only", "materials": unknown},
            )
        if provisional_water and unknown_water:
            report["model_limitations"] = (
                *report["model_limitations"],
                {"code": "unreported_water_components", "components": unknown_water},
            )
        return report
    except DeliveryError as exc:
        return {"status": "not_screened", "reason": exc.code, "details": str(exc)}


def _analysis_alkalinity(source, mm, *, bicarbonate_only=False):
    """Return eq/L and analytical basis, never double-count reporting units."""
    source = source or {}

    def known(key):
        return isinstance(source.get(key), (int, float)) and not isinstance(source.get(key), bool)

    proxies = [key for key in ("CaCO3", "KH") if known(key)]
    if len(proxies) == 2 or (proxies and any(known(key) and source[key] > 0 for key in ("HCO3", "CO3"))):
        raise DeliveryError("ambiguous_alkalinity", "Supply one alkalinity basis")
    if proxies:
        value = source[proxies[0]] * (17.848 if proxies[0] == "KH" else 1)
        return value / (500 * mm["CaCO3"]), "total_alkalinity"
    if known("HCO3") and known("CO3"):
        return (source["HCO3"] / mm["HCO3"] + 2 * source["CO3"] / mm["CO3"]) / 1000, "carbonate_alkalinity"
    if bicarbonate_only and known("HCO3") and source.get("CO3") is None:
        return source["HCO3"] / (1000 * mm["HCO3"]), "bicarbonate_only_approximation"
    raise DeliveryError("missing_alkalinity", "Supply titrated alkalinity or both measured bicarbonate and carbonate")


def source_water_chemistry(calculation, mm, evidence, *, temperature_c=25.0, allow_bicarbonate_approximation=False):
    """Derive chemistry inputs from the actual carrier water and routine pH/alkalinity."""
    ph = evidence.get("measured_ph")
    if ph is None:
        return {"status": "insufficient_evidence", "missing": ["measured_source_ph"]}
    try:
        ph = number(ph, "measured_ph", maximum=14)
        supplied_solvent = evidence.get("solvent_kg_per_l")
        solvent = number(1 if supplied_solvent is None else supplied_solvent, "solvent_kg_per_l", positive=True)
        measured_carbon = evidence.get("inorganic_carbon_mmol_per_l")
        measured_alk = evidence.get("alkalinity_mg_l_as_caco3")
        if measured_carbon is not None:
            measured_carbon = number(measured_carbon, "inorganic_carbon_mmol_per_l")
        if measured_alk is not None:
            measured_alk = number(measured_alk, "alkalinity_mg_l_as_caco3")
        residual = evidence.get("residual_charge_eq_per_kg_water")
        if residual is not None:
            residual = number(residual, "residual_charge_eq_per_kg_water", minimum=None)
        if measured_carbon is not None and measured_alk is not None:
            raise DeliveryError("ambiguous_carbon", "Supply inorganic carbon or alkalinity, not both")
        values = calculation.water_elements_mg_l
        unsupported = [key for key in ("Fe", "Si", "Se") if values.get(key, 0) > 0]
        if unsupported:
            raise DeliveryError("unsupported_inventory", f"Unresolved water species: {', '.join(unsupported)}")
        unknown = [
            key
            for key in (*COMPONENTS, "Fe")
            if water_data_state(
                key, calculation.water_input_mg_l, calculation.osmosis_percent, calculation.ro_water_input_mg_l
            )
            not in {"reported", "assumed_zero_ro"}
        ]
        totals = {
            species: values.get(key, 0) / (1000 * mm[mass_key] * solvent)
            for key, (species, mass_key) in COMPONENTS.items()
            if key not in unknown or values.get(key, 0) > 0
        }
        alk = None
        basis = None
        if measured_carbon is not None:
            totals["CO3-2"] = measured_carbon / (1000 * solvent)
        elif measured_alk is not None:
            alk = measured_alk / (500 * mm["CaCO3"] * solvent)
            basis = "total_alkalinity"
        else:
            fraction = calculation.osmosis_percent / 100
            sources = [
                (1 - fraction, calculation.water_input_mg_l),
                (fraction, calculation.ro_water_input_mg_l),
            ]
            approximate = allow_bicarbonate_approximation and 0 < ph <= 8.1 and fraction in (0, 1)
            parts = [
                (share, *_analysis_alkalinity(source, mm, bicarbonate_only=approximate))
                for share, source in sources
                if share and source is not None
            ]
            if not parts:
                # This is the existing ion-free RO assumption, not a lab measurement.
                totals["CO3-2"] = 0
            else:
                bases = {kind for _, _, kind in parts}
                if len(bases) != 1:
                    raise DeliveryError("ambiguous_alkalinity", "Blended sources use different alkalinity bases")
                basis = bases.pop()
                alk = sum(share * value for share, value, _ in parts) / solvent
        result = balance_water_analysis(
            totals,
            measured_ph=ph,
            alkalinity_eq_per_kg=alk,
            carbonate_only=basis in {"carbonate_alkalinity", "bicarbonate_only_approximation"},
            temperature_c=temperature_c,
        )
        result["unknown_water_components"] = unknown
        result["solvent_basis"] = "supplied" if evidence.get("solvent_kg_per_l") is not None else "estimated_1_kg_per_l"
        result["derived_evidence"] = {
            "solvent_kg_per_l": solvent,
            "inorganic_carbon_mmol_per_l": result["inorganic_carbon_molal"] * 1000 * solvent,
            "residual_charge_eq_per_kg_water": result["residual_charge_eq"],
        }
        if residual is not None and not isclose(residual, result["residual_charge_eq"], rel_tol=1e-6, abs_tol=1e-9):
            result["status"] = "inconsistent_source_evidence"
            result["reason"] = "measured_pH_and_explicit_charge_disagree"
            result["explicit_residual_charge_eq"] = residual
            result.pop("derived_evidence")
        result["alkalinity_basis"] = basis
        result["alkalinity_eq_per_kg_water"] = alk
        result["physical_approval"] = False
        return result
    except DeliveryError as exc:
        return {"status": "not_screened", "reason": exc.code, "details": str(exc)}
