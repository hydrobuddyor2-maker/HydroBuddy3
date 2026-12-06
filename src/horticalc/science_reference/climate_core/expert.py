"""Deterministic local expert system: measured inputs, numerical constraints, ranked actions."""
from math import log
from .climate import _svp
from .reference_bank import classify, profile, reference_bank

def _row(metric, value, limits, unit):
    nearest = min(max(value, limits["min"]), limits["max"])
    return {"metric":metric,"value":value,"min":limits["min"],"max":limits["max"],
            "unit":unit,"status":classify(value,limits),"target":nearest,
            "adjustment":nearest-value}

def _inverse_svp(p):
    z = log(p/0.6108)
    return 237.3*z/(17.27-z)

def diagnose(reading, physics, target_rh):
    rows = []
    actions = []
    required = []
    conflict = False
    if reading.crop is not None:
        limits = profile(reading.crop)
        rows = [_row("air_temp_c",reading.air_temp_c,limits[reading.period+"_air_temp_c"],"°C"),
                _row("rh_percent",reading.rh_percent,limits["rh_percent"],"%")]
    if physics["leaf_condensation_possible"]:
        actions.append({"priority":1,"code":"avoid_condensation","metric":"leaf_temp_c",
                        "current":reading.leaf_temp_c,"target":physics["dewpoint_c"],
                        "relation":"greater_than","unit":"°C"})
    if reading.leaf_temp_c is None:
        required.append("leaf_temp_c")
    vpd_limits = None
    if reading.leaf_vpd_target_min_kpa is not None:
        vpd_limits = {"min":reading.leaf_vpd_target_min_kpa,"max":reading.leaf_vpd_target_max_kpa}
        vpd = _row("leaf_vpd_kpa",physics["leaf_vpd_kpa"],vpd_limits,"kPa")
        rows.append(vpd)
        if target_rh is not None:
            lo,hi = target_rh["min_percent"],target_rh["max_percent"]
            if reading.crop is not None:
                lo=max(lo,limits["rh_percent"]["min"])
                hi=min(hi,limits["rh_percent"]["max"])
            if lo<=hi:
                rh_row=_row("rh_percent",reading.rh_percent,{"min":lo,"max":hi},"%")
                if rh_row["adjustment"]:
                    actions.append({"priority":2,"code":"vpd_rh_correction","metric":"rh_percent",
                                    "current":reading.rh_percent,"target":rh_row["target"],
                                    "adjustment":rh_row["adjustment"],"min":lo,"max":hi,"unit":"%",
                                    "holds":"air_and_leaf_temperature"})
            else:
                conflict=True
        else:
            conflict=True
        if conflict or vpd["status"]!="within":
            # Leaf temperature alternative at fixed air temperature and RH; not an air heater setpoint.
            vapor = _svp(reading.air_temp_c)*reading.rh_percent/100
            lo=_inverse_svp(vapor+vpd_limits["min"]) if vapor+vpd_limits["min"]>0 else None
            hi=_inverse_svp(vapor+vpd_limits["max"])
            if lo is not None and -40<=lo<=hi<=70:
                row=_row("leaf_temp_c",reading.leaf_temp_c,{"min":lo,"max":hi},"°C")
                if row["adjustment"]:
                    actions.append({"priority":3,"code":"vpd_leaf_temperature_alternative","metric":"leaf_temp_c",
                                    "current":row["value"],"target":row["target"],"adjustment":row["adjustment"],
                                    "min":lo,"max":hi,"unit":"°C","holds":"air_temperature_and_rh"})
    for row in rows:
        if row["metric"]=="leaf_vpd_kpa" or not row["adjustment"]:
            continue
        if row["metric"]=="rh_percent" and vpd_limits is not None:
            # Do not issue mutually incompatible humidity advice.
            continue
        actions.append({"priority":4,"code":"crop_range_correction","metric":row["metric"],
                        "current":row["value"],"target":row["target"],"adjustment":row["adjustment"],
                        "min":row["min"],"max":row["max"],"unit":row["unit"]})
    return {"kind":"offline_rule_based_expert_system","bank_version":reference_bank()["version"],
            "crop":reading.crop,"period":reading.period,"diagnoses":rows,
            "actions":sorted(actions,key=lambda a:a["priority"]),
            "required_measurements":required,"constraint_conflict":conflict,
            "automatic_actuator_commands":[]}
