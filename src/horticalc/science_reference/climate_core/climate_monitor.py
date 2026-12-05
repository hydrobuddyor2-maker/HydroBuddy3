"""Mobile-friendly climate time-series QA and agronomic decision support.

No hard-coded cultivar setpoints, hardware control or physical field certification.
Sources: FAO-56 vapour pressure; Virginia Tech SPES-720 / Purdue HO-238 DLI.
The model intentionally does not infer crop ETc or irrigation from indoor ET0.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timedelta, timezone
from math import exp, isfinite, log
from typing import Any

from .climate import _svp

MAX_OBSERVATIONS = 5000
MAX_GAP_MINUTES_DEFAULT = 30
ALLOWED_NUMERICS = {
    "air_temp_c": (-40, 70), "rh_percent": (0, 100),
    "leaf_temp_c": (-40, 70), "ppfd_umol_m2_s": (0, 10000),
    "co2_ppm": (0, 10000), "rootzone_temp_c": (-20, 65),
    "rootzone_vwc_percent": (0, 100),
}
ALLOWED_BOUNDS = {"air_temp_c", "rh_percent", "vpd_kpa", "leaf_vpd_kpa",
                  "ppfd_umol_m2_s", "co2_ppm", "rootzone_temp_c",
                  "rootzone_vwc_percent", "dli_mol_m2_day"}
ALLOWED_OBS = {"timestamp", "zone_id", "sensor_id", *ALLOWED_NUMERICS}


def _bounded(value: Any, name: str, lo: float, hi: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a JSON finite number")
    x = float(value)
    if not isfinite(x) or x < lo or x > hi:
        raise ValueError(f"{name} must be within [{lo},{hi}]")
    return x


def _stamp(value: Any, name: str = "timestamp") -> datetime:
    if not isinstance(value, str) or len(value) > 50:
        raise ValueError(f"{name} must be ISO-8601 with timezone")
    try:
        t = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (ValueError, TypeError) as exc:
        raise ValueError(f"{name} must be a valid ISO-8601 timestamp") from exc
    if t.tzinfo is None or t.utcoffset() is None:
        raise ValueError(f"{name} requires explicit UTC offset or Z")
    if abs(t.utcoffset().total_seconds()) > 14 * 3600:
        raise ValueError("UTC offset outside ±14 hours")
    return t


def pressure_and_psychrometric_from_elevation(elevation_m: float) -> dict:
    """FAO-56 barometric pressure and psychrometric constant at supplied elevation."""
    elevation = _bounded(elevation_m, "site_elevation_m", -400, 6000)
    pressure = 101.3 * ((293 - 0.0065 * elevation) / 293) ** 5.26
    return {"elevation_m": elevation, "atmospheric_pressure_kpa": pressure,
            "psychrometric_constant_kpa_per_c": 0.000665 * pressure,
            "method": "FAO-56 approximate elevation-pressure relation",
            "not_an_in_situ_barometer_measurement": True}


def saturation_vapor_pressure_slope_kpa_per_c(air_c: float) -> float:
    t = _bounded(air_c, "air_c", -40, 70)
    return 4098 * _svp(t) / (t + 237.3) ** 2


def dewpoint_c(air_c: float, rh_percent: float) -> float | None:
    """Invert FAO-56 saturation pressure relation. Zero RH has no finite dewpoint."""
    _svp(air_c)
    rh = _bounded(rh_percent, "rh_percent", 0, 100)
    if rh == 0:
        return None
    # Accurate to the same precision as the FAO-56 0.6108 kPa approximation.
    ea = _svp(air_c) * rh / 100
    z = log(ea / 0.6108)
    return 237.3 * z / (17.27 - z)


def climate_reading(air_temp_c: float, rh_percent: float,
                    leaf_temp_c: float | None = None) -> dict:
    t = _bounded(air_temp_c, "air_temp_c", -40, 70)
    rh = _bounded(rh_percent, "rh_percent", 0, 100)
    leaf = None if leaf_temp_c is None else _bounded(leaf_temp_c, "leaf_temp_c", -40, 70)
    ea = _svp(t) * rh / 100
    dew = dewpoint_c(t, rh)
    leaf_vpd = None if leaf is None else _svp(leaf) - ea
    # A negative leaf VPD denotes leaf-surface supersaturation, not a negative transpiration demand.
    return {"air_vpd_kpa": _svp(t) - ea, "leaf_vpd_kpa": leaf_vpd,
            "dewpoint_c": dew, "leaf_dewpoint_margin_c": None if leaf is None or dew is None else leaf - dew,
            "leaf_condensation_possible": None if leaf is None or dew is None else bool(leaf <= dew + 1e-8),
            "leaf_temp_measured": leaf is not None,
            "physics_reference": "FAO-56 saturation vapor pressure; leaf saturation approximation"}


def _reading(record: Any, i: int) -> dict:
    if not isinstance(record, dict) or set(record) - ALLOWED_OBS:
        raise ValueError(f"observation[{i}] must be an object with recognized keys")
    stamp = _stamp(record.get("timestamp"), f"observation[{i}].timestamp")
    zone = record.get("zone_id")
    sensor = record.get("sensor_id")
    for name, v in (("zone_id", zone), ("sensor_id", sensor)):
        if not isinstance(v, str) or not 1 <= len(v.strip()) <= 80:
            raise ValueError(f"observation[{i}].{name} required (1-80 characters)")
    if any(key in record for key in ("air_temp_c", "rh_percent", "leaf_temp_c")):
        if "air_temp_c" not in record or "rh_percent" not in record:
            raise ValueError(f"observation[{i}] air temperature and RH must arrive as a pair")
    if not any(k in record for k in ALLOWED_NUMERICS):
        raise ValueError(f"observation[{i}] needs at least one measurement")
    output = {"timestamp": stamp.isoformat(), "zone_id": zone.strip(), "sensor_id": sensor.strip(),
              "_timestamp": stamp}
    for key, (lo, hi) in ALLOWED_NUMERICS.items():
        if key in record:
            output[key] = _bounded(record[key], f"observation[{i}].{key}", lo, hi)
    if "air_temp_c" in output:
        output["physics"] = climate_reading(output["air_temp_c"], output["rh_percent"],
                                            output.get("leaf_temp_c"))
    else:
        output["physics"] = None
    return output


def _source_thresholds(value: Any, context: dict) -> tuple[dict, str | None]:
    if value is None:
        return {}, None
    if not isinstance(value, dict) or set(value) != {"reference", "ranges"}:
        raise ValueError("thresholds require exact reference and ranges")
    ref = value["reference"]
    if not isinstance(ref, dict) or set(ref) != {"source", "crop", "growth_stage", "system"}:
        raise ValueError("threshold reference requires source, crop, growth_stage and system")
    if not isinstance(ref["source"], str) or len(ref["source"].strip()) < 8:
        raise ValueError("threshold source must be identifiable")
    for key in ("crop", "growth_stage", "system"):
        if context.get(key) != ref[key]:
            raise ValueError(f"threshold source {key} must match the current crop context")
    bounds = value["ranges"]
    if not isinstance(bounds, dict) or not bounds or set(bounds) - ALLOWED_BOUNDS:
        raise ValueError("Unsupported climate threshold metric")
    normalized_bounds = {}
    for key, r in bounds.items():
        if not isinstance(r, dict) or set(r) != {"min", "max"}:
            raise ValueError(f"{key} requires min and max")
        rmin = _bounded(r["min"], f"{key}.min", -100, 100000)
        rmax = _bounded(r["max"], f"{key}.max", -100, 100000)
        if rmin >= rmax:
            raise ValueError(f"{key}.min must be less than max")
        if key in ("rh_percent", "rootzone_vwc_percent") and (rmin < 0 or rmax > 100):
            raise ValueError(f"{key} limits must be percentages 0..100")
        normalized_bounds[key] = {"min": rmin, "max": rmax}
    return normalized_bounds, ref["source"].strip()


def _compare(key: str, value: float | None, bounds: dict, source: str | None, target: str) -> dict | None:
    if value is None or key not in bounds:
        return None
    minimum, maximum = bounds[key]["min"], bounds[key]["max"]
    result = "below_reference" if value < minimum else "above_reference" if value > maximum else "within_reference"
    return {"metric": key, "observed": value, "reference_min": minimum,
            "reference_max": maximum, "status": result, "reference": source,
            "scope": target, "control_action_authorized": False}


def _daily_group(items: list[dict], *, max_gap_s: float, min_coverage: float,
                 bounds: dict, source: str | None) -> list[dict]:
    days: dict[str, list[dict]] = defaultdict(list)
    for item in items:
        days[item["_timestamp"].date().isoformat()].append(item)
    results = []
    for date, rows in sorted(days.items()):
        values = [float(r["air_temp_c"]) for r in rows if "air_temp_c" in r]
        rh_values = [float(r["rh_percent"]) for r in rows if "rh_percent" in r]
        light = 0.0
        light_seconds = 0.0
        climate_seconds = 0.0
        vpd_integral = 0.0
        warnings = []
        for a, b in zip(rows, rows[1:]):
            dt = (b["_timestamp"] - a["_timestamp"]).total_seconds()
            if dt <= 0 or dt > max_gap_s:
                if dt > max_gap_s:
                    warnings.append("sampling_gap_larger_than_allowed")
                continue
            if "ppfd_umol_m2_s" in a and "ppfd_umol_m2_s" in b:
                light += (a["ppfd_umol_m2_s"] + b["ppfd_umol_m2_s"]) * 0.5 * dt / 1e6
                light_seconds += dt
            pa, pb = a["physics"], b["physics"]
            if pa is not None and pb is not None:
                vpd_integral += (pa["air_vpd_kpa"] + pb["air_vpd_kpa"]) / 2 * dt
                climate_seconds += dt
        coverage = min(1.0, light_seconds / 86400)
        # Measured daily total is only named when the day has almost continuous samples.
        complete = coverage >= min_coverage
        if light_seconds and not complete:
            warnings.append("partial_light_coverage_not_daily_dli")
        if not light_seconds:
            warnings.append("no_integrable_ppfd_intervals")
        mean_vpd = vpd_integral / climate_seconds if climate_seconds > 0 else None
        record = {
            "local_date": date, "sample_count": len(rows),
            "mean_air_temp_c_sampled": sum(values)/len(values) if values else None,
            "min_air_temp_c_sampled": min(values) if values else None,
            "max_air_temp_c_sampled": max(values) if values else None,
            "mean_rh_percent_sampled": sum(rh_values)/len(rh_values) if rh_values else None,
            "time_weighted_air_vpd_kpa": mean_vpd,
            "climate_time_coverage_fraction": round(climate_seconds/86400, 6),
            "light_time_coverage_fraction": round(coverage, 6),
            "integrated_light_partial_mol_m2": light if light_seconds > 0 else None,
            "dli_mol_m2_day": light if complete else None,
            "dli_status": "near_full_day_estimate" if complete else "partial_or_missing_light_data",
            "warnings": sorted(set(warnings)),
        }
        cmp = _compare("dli_mol_m2_day", record["dli_mol_m2_day"], bounds, source, "daily")
        record["reference_comparison"] = cmp
        results.append(record)
    return results


def climate_capabilities() -> dict:
    return {
        "version": "0.3.20", "mode": "scientific_climate_observation_and_decision_support",
        "data_contract": "ISO-8601 offset timestamps, numeric JSON values, zone_id and sensor_id",
        "sensors": ["air_temp_c", "rh_percent", "leaf_temp_c", "ppfd_umol_m2_s",
                    "co2_ppm", "rootzone_temp_c", "rootzone_vwc_percent"],
        "derived": ["site_elevation_pressure", "air_vpd_kpa", "leaf_vpd_kpa", "dewpoint_c", "leaf_condensation_possible",
                    "dli_mol_m2_day_with_coverage_gate", "time_weighted_air_vpd_kpa"],
        "realtime_actuator_control": False, "crop_universal_thresholds": False,
        "manual_and_timestamped_sensor_input": True, "physical_sensor_drivers": "adapter_required",
        "mobile_contract": "JSON compatible Android/iOS/Windows; device app not yet certified",
        "field_use_approved": False,
    }


def analyze_climate_timeseries(data: dict) -> dict:
    """Analyze bounded measurements per sensor; no silent blending across zones."""
    if not isinstance(data, dict):
        raise ValueError("Climate payload must be an object")
    allowed = {"observations", "crop", "growth_stage", "system", "thresholds",
               "max_gap_minutes", "min_daily_light_coverage", "evaluated_at", "max_age_minutes",
               "site_elevation_m", "sensor_provenance"}
    if set(data) - allowed:
        raise ValueError("Unrecognized climate fields: " + str(sorted(set(data) - allowed)))
    elevation = (pressure_and_psychrometric_from_elevation(data["site_elevation_m"])
                 if "site_elevation_m" in data else None)
    provenance = data.get("sensor_provenance", {})
    if not isinstance(provenance, dict) or len(provenance) > 100:
        raise ValueError("sensor_provenance must be a bounded mapping")
    validated_provenance = {}
    for sensor_key, item in provenance.items():
        if not isinstance(sensor_key, str) or not 1 <= len(sensor_key) <= 160:
            raise ValueError("Invalid sensor registry key")
        if not isinstance(item, dict) or set(item) != {"calibrated_at", "calibration_reference"}:
            raise ValueError("sensor provenance needs calibrated_at and calibration_reference")
        if not isinstance(item["calibration_reference"], str) or len(item["calibration_reference"].strip()) < 8:
            raise ValueError("A documented calibration reference is required")
        validated_provenance[sensor_key] = {
           "calibrated_at": _stamp(item["calibrated_at"], "calibrated_at"),
           "calibration_reference": item["calibration_reference"].strip()}
    observations = data.get("observations")
    if not isinstance(observations, list) or not 1 <= len(observations) <= MAX_OBSERVATIONS:
        raise ValueError(f"Provide 1..{MAX_OBSERVATIONS} observations")
    gap_minutes = _bounded(data.get("max_gap_minutes", MAX_GAP_MINUTES_DEFAULT), "max_gap_minutes", 1, 240)
    coverage = _bounded(data.get("min_daily_light_coverage", 0.97), "min_daily_light_coverage", 0.90, 0.999)
    max_age = _bounded(data.get("max_age_minutes", 30), "max_age_minutes", 1, 10080)
    context = {key: data.get(key) for key in ("crop", "growth_stage", "system")}
    bounds, source = _source_thresholds(data.get("thresholds"), context)
    evaluated = _stamp(data["evaluated_at"], "evaluated_at") if "evaluated_at" in data else None
    by_sensor = defaultdict(list)
    seen = set()
    for i, raw in enumerate(observations):
        record = _reading(raw, i)
        sensor_key = (record["zone_id"], record["sensor_id"])
        k = (*sensor_key, record["_timestamp"].astimezone(timezone.utc))
        if k in seen:
            raise ValueError("Duplicate sensor timestamp: " + str(k))
        seen.add(k)
        by_sensor[sensor_key].append(record)
    if len(by_sensor) > 100:
        raise ValueError("Too many independent sensor streams")
    streams = []
    for (zone, sensor), records in sorted(by_sensor.items()):
        rows = sorted(records, key=lambda r: r["_timestamp"])
        # Fixed-offset day boundary: a DST transition requires two explicitly separated series.
        offsets = {r["_timestamp"].utcoffset() for r in rows}
        if len(offsets) > 1:
            raise ValueError(f"Mixed timezone offsets in {zone}/{sensor}; split at DST transition")
        last = rows[-1]
        latest = {key: val for key, val in last.items() if key != "_timestamp"}
        last_delta_min = (evaluated - last["_timestamp"]).total_seconds() / 60 if evaluated else None
        if last_delta_min is not None and last_delta_min < -5:
            raise ValueError("Sensor timestamp later than evaluated_at by over 5 minutes")
        timely = "unknown_evaluation_time" if evaluated is None else (
            "stale" if last_delta_min > max_age else "current_within_declared_age")
        derived = latest.get("physics") or {}
        comparisons = []
        if timely != "stale":
            values = dict(latest)
            values["vpd_kpa"] = derived.get("air_vpd_kpa")
            values["leaf_vpd_kpa"] = derived.get("leaf_vpd_kpa")
            for field in sorted(ALLOWED_BOUNDS - {"dli_mol_m2_day"}):
                cmp = _compare(field, values.get(field), bounds, source, "latest_observation")
                if cmp:
                    comparisons.append(cmp)
        days = _daily_group(rows, max_gap_s=gap_minutes*60, min_coverage=coverage,
                            bounds=bounds, source=source)
        warnings = []
        provenance_key = zone + "/" + sensor
        calibration = validated_provenance.get(provenance_key)
        if calibration is None:
            warnings.append("sensor_calibration_documentation_not_provided")
        elif calibration["calibrated_at"] > last["_timestamp"]:
            raise ValueError("Calibration cannot postdate last observed measurement")
        if timely == "stale": warnings.append("sensor_data_stale_no_live_reference_alerts")
        if derived.get("leaf_condensation_possible") is True:
            warnings.append("possible_leaf_surface_condensation_verify_temperature_sensor")
        if last.get("leaf_temp_c") is None:
            warnings.append("leaf_condensation_unknown_without_measured_leaf_temperature")
        if len(rows) == 1:
            warnings.append("single_snapshot_no_daily_trends")
        if not bounds:
            warnings.append("no_crop_stage_specific_reference_thresholds_provided")
        streams.append({"zone_id": zone, "sensor_id": sensor, "samples": len(rows),
                        "latest": latest,
                        "series": [{"timestamp": row["timestamp"],
                                    "air_vpd_kpa": (row["physics"] or {}).get("air_vpd_kpa"),
                                    "leaf_condensation_possible": (row["physics"] or {}).get("leaf_condensation_possible")}
                                   for row in rows],
                        "timeliness_status": timely,
                        "latest_age_minutes": last_delta_min,
                        "calibration_status": "user_documented_not_independently_verified" if calibration else "undocumented",
                        "calibration_reference": calibration["calibration_reference"] if calibration else None,
                        "reference_comparisons": comparisons,
                        "daily": days, "warnings": warnings})
    return {"status": "measured_climate_analyzed_requires_local_validation",
            "sources": {"vpd": "FAO-56", "dli": "Virginia Tech SPES-720 / Purdue HO-238"},
            "streams": streams, "stream_count": len(streams),
            "reference_source": source, "reference_reviewed_by_expert": False,
            "site_physics": elevation,
            "automatic_heating_cooling_fogging_co2_control": False,
            "field_use_approved": False}
