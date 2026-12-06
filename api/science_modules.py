"""Shared HTTP/WASM adapters for the original AGRINEST scientific engines."""

from datetime import date
from typing import Annotated, Any

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, ConfigDict

from api.climate_cloud import router as cloud_router
from horticalc.climate_journal import JournalConflict, load_day, save_reading
from horticalc.data_io import load_molar_masses
from horticalc.paths import user_dir
from horticalc.science_reference.climate_core.climate_monitor import analyze_climate_timeseries, climate_capabilities
from horticalc.science_reference.climate_core.dynamics import ClimateScenario, VentilationPlan, simulate, vent_plan
from horticalc.science_reference.climate_core.engineering import GreenhouseBalance, greenhouse_balance
from horticalc.science_reference.climate_core.light_planning import LightPlan, calculate_light, light_capabilities
from horticalc.science_reference.climate_core.manual_entry import ManualClimateReading, analyze_manual
from horticalc.science_reference.climate_core.reference_bank import reference_bank
from horticalc.science_reference.climate_core.thermal_screen import ThermalScreen, thermal_screen
from horticalc.science_reference.soil_interpreter import ELEMENTS, METALS_BANK, NAMES, PROPERTIES, diagnose_manual
from horticalc.science_reference.soil_threshold_engine import BANK
from horticalc.soil_report_en import english_report, name_en
from horticalc.water_lab import UNITS, USES, interpret_water_sample

router = APIRouter()
router.include_router(cloud_router)


class SciencePayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    data: dict[str, Any]


@router.get("/soil-test/schema")
def soil_schema() -> dict:
    methods = {}
    for key in sorted(ELEMENTS | set(PROPERTIES)):
        known = sorted(
            {rule["method"] for rule in BANK["soil_rules"] if rule["key"] == key and isinstance(rule["method"], str)}
        )
        extras = {
            "EC": ["saturated_paste_extract_25c"],
            "pH": ["saturated_paste_extract"],
            "OC": ["walkley_black"],
            "N_total": ["kjeldahl"],
            "TNV": ["back_titration"],
            "sand": ["hydrometer"],
            "silt": ["hydrometer"],
            "clay": ["hydrometer"],
            "SAR": ["saturated_paste_extract"],
        }
        if key in METALS_BANK:
            known.append(METALS_BANK[key]["method"])
        methods[key] = {
            "unit": PROPERTIES.get(key, "mg/kg_dry_soil"),
            "methods": ["unknown", *sorted(set(known + extras.get(key, [])))],
            "name_fa": NAMES.get(key, key),
            "name_en": METALS_BANK[key]["name_en"] if key in METALS_BANK else name_en(key),
        }
    return {
        "measurements": methods,
        "profiles": ["iran_lab_general", "iran_calcareous_olsen", "fao_mediterranean_greenhouse"],
        "source": "AGRINEST reference soil engine",
    }


@router.post("/soil-test/diagnose")
def soil_test(payload: SciencePayload) -> dict:
    try:
        result = diagnose_manual(payload.data)
        result["report_en"] = english_report(result)
        return result
    except (ValueError, KeyError, TypeError, ArithmeticError) as exc:
        raise HTTPException(422, detail=str(exc)) from exc


class WaterLabPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    measurements: dict[str, Any]
    use: str


@router.get("/water-test/schema")
def water_test_schema() -> dict:
    return {"measurements": UNITS, "uses": USES}


@router.post("/water-test/diagnose")
def water_test(payload: WaterLabPayload) -> dict:
    try:
        return interpret_water_sample(payload.measurements, payload.use, load_molar_masses())
    except (ValueError, KeyError, TypeError, ArithmeticError) as exc:
        raise HTTPException(422, detail=str(exc)) from exc


@router.post("/climate/manual-reading")
def climate_manual(payload: ManualClimateReading) -> dict:
    return analyze_manual(payload)


@router.post("/climate/journal")
def climate_journal_save(payload: ManualClimateReading) -> dict:
    try:
        result = analyze_manual(payload)
        inserted = save_reading(user_dir(), payload)
    except JournalConflict as exc:
        raise HTTPException(409, detail=str(exc)) from exc
    except (OSError, ValueError) as exc:
        raise HTTPException(503, detail="Climate journal storage unavailable") from exc
    return {**result, "stored": True, "inserted": inserted}


@router.get("/climate/journal")
def climate_journal_day(
    day: date,
    zone: Annotated[str, Query(min_length=1, max_length=80)],
    station: Annotated[str | None, Query(max_length=80)] = None,
) -> dict:
    if not zone.strip():
        raise HTTPException(422, detail="Zone required")
    try:
        return {"day": day.isoformat(), "entries": load_day(user_dir(), day, zone, station)}
    except (OSError, ValueError) as exc:
        raise HTTPException(503, detail="Climate journal storage unavailable") from exc


@router.post("/climate/analyze")
def climate_analyze(payload: SciencePayload) -> dict:
    try:
        return analyze_climate_timeseries(payload.data)
    except (ValueError, KeyError, TypeError, ArithmeticError) as exc:
        raise HTTPException(422, detail=str(exc)) from exc


@router.get("/climate/capabilities")
def climate_schema() -> dict:
    return {
        "physics": climate_capabilities(),
        "native_models": [],
        "native_models_available_in_this_api": False,
        "field_use_approved": False,
    }


@router.get("/climate/light/capabilities")
def climate_light_schema() -> dict:
    return light_capabilities()


@router.post("/climate/light")
def climate_light(payload: LightPlan) -> dict:
    try:
        return calculate_light(payload)
    except ValueError as exc:
        raise HTTPException(422, detail=str(exc)) from exc


@router.post("/climate/engineering")
def climate_engineering(payload: GreenhouseBalance) -> dict:
    try:
        return greenhouse_balance(payload)
    except ValueError as exc:
        raise HTTPException(422, detail=str(exc)) from exc


@router.get("/climate/reference-bank")
def climate_reference_bank() -> dict:
    return reference_bank()


@router.post("/climate/ventilation-plan")
def climate_ventilation_plan(payload: VentilationPlan) -> dict:
    return vent_plan(payload)


@router.post("/climate/scenario")
def climate_scenario(payload: ClimateScenario) -> dict:
    return simulate(payload)


@router.post("/climate/thermal-screen")
def climate_thermal_screen(payload: ThermalScreen) -> dict:
    return thermal_screen(payload)
