"""Independent analysis of source-water laboratory reports."""

from horticalc.science_reference.soil_threshold_engine import BANK, water_thresholds
from horticalc.water_evidence import evidence_status, parse_water_value

ION_FIELDS = (
    "Ca",
    "Mg",
    "Na",
    "K",
    "Cl",
    "HCO3",
    "CO3",
    "CaCO3",
    "KH",
    "SO4",
    "S",
    "NO3",
    "NH4",
    "PO4",
    "P",
    "B",
    "Fe",
    "Mn",
    "Cu",
    "Zn",
    "Mo",
    "SiO2",
)
OTHER_FIELDS = {
    "NO3_N": "mg/L",
    "NH4_N": "mg/L",
    "SAR": "ratio",
    "hardness": "mg/L as CaCO3",
    "turbidity": "NTU",
    "F": "mg/L",
    "Al": "mg/L",
    "As": "mg/L",
    "Cd": "mg/L",
    "Cr": "mg/L",
    "Ni": "mg/L",
    "Pb": "mg/L",
    "Se": "mg/L",
    "Hg": "mg/L",
    "Be": "mg/L",
    "Co": "mg/L",
    "Li": "mg/L",
    "V": "mg/L",
    "temperature": "°C",
    "sulfide": "mg/L",
    "suspended_solids": "mg/L",
}
UNITS = {
    "ECw": "dS/m",
    "pH": "pH",
    "TDS": "mg/L",
    **dict.fromkeys(ION_FIELDS, "mg/L"),
    **OTHER_FIELDS,
    "KH": "°dKH",
    "CaCO3": "mg/L as CaCO3",
}
USES = ("hydroponic", "surface", "sprinkler", "drip", "unspecified")
IRRIGATION_KEYS = {"ECw", "pH", "TDS", "B", "NO3_N", "Cl", "Na", "Ca", "Mg", "HCO3", "CO3", "SAR"}
ION_CHARGES = {"Cl": 1, "Na": 1, "Ca": 2, "Mg": 2, "HCO3": 1, "CO3": 2}


# FAO Irrigation and Drainage Paper 29 rev. 1, table 21. Continuous use
# at one site and a reference application rate of 10,000 m³/ha/year.
TRACE_LIMITS = {
    "Al": 5.0,
    "As": 0.1,
    "Be": 0.1,
    "Cd": 0.01,
    "Co": 0.05,
    "Cr": 0.1,
    "Cu": 0.2,
    "F": 1.0,
    "Fe": 5.0,
    "Li": 2.5,
    "Mn": 0.2,
    "Mo": 0.01,
    "Ni": 0.2,
    "Pb": 5.0,
    "Se": 0.02,
    "V": 0.1,
    "Zn": 2.0,
}


def _nitrogen_conflicts(quantified, mm):
    conflicts = []
    for molecule in ("NO3", "NH4"):
        if molecule in quantified and molecule + "_N" in quantified:
            direct = quantified[molecule]
            converted = quantified[molecule + "_N"] * mm[molecule] / mm["N"]
            if abs(direct - converted) > max(direct, converted) * 0.03:
                conflicts.append(molecule)
    return conflicts


def _reference_bands(screening, use):
    rules = {
        rule["key"]: rule["bands"]
        for rule in BANK["water_rules"]
        if not rule.get("irrigation") or rule["irrigation"] == use
    }
    rules["RSC"] = BANK["water_rsc"]["bands"]
    rules["ECw_iran_historical"] = BANK["water_iran_ec"]
    for row in screening["results"]:
        key = row["key"]
        if key == "pH":
            row["usual_range"] = [6.5, 8.4]
            row["status"] = "usual" if 6.5 <= row["value"] <= 8.4 else "outside_usual"
        elif key == "infiltration":
            low, high = screening["metrics"]["infiltration_ec_limits"]
            row["bands"] = [
                {"max": low, "status": "severe", "inclusive": False},
                {"max": high, "status": "moderate", "inclusive": True},
                {"max": None, "status": "none", "inclusive": False},
            ]
        elif key in rules:
            row["bands"] = rules[key]


def _trace_results(values):
    rows = []
    for key, maximum in TRACE_LIMITS.items():
        value = values.get(key)
        if isinstance(value, float):
            status = "above_trace_max" if value > maximum else "within_trace_max"
        elif isinstance(value, str) and value.startswith("<"):
            status = "within_trace_max" if float(value[1:]) <= maximum else "trace_limit_unresolved"
        else:
            continue
        rows.append(
            {
                "key": key,
                "value": value,
                "unit": "mg/L",
                "status": status,
                "maximum": maximum,
                "source": BANK["sources"]["fao_trace"]["url"],
            }
        )
    return rows


def interpret_water_sample(measurements, use, mm):
    if use not in USES:
        raise ValueError("Invalid water use")
    if not measurements or measurements.keys() - UNITS.keys():
        raise ValueError("Enter water measurements using supported parameters")
    values = {key: parse_water_value(value, key) for key, value in measurements.items()}
    if not any(value is not None and value != "unknown" for value in values.values()):
        raise ValueError("Enter at least one reported measurement")
    quantified = {key: value for key, value in values.items() if isinstance(value, float)}
    if "pH" in quantified and quantified["pH"] > 14:
        raise ValueError("pH must be between 0 and 14")

    conflicts = _nitrogen_conflicts(quantified, mm)

    screening_input = {
        key: {"value": value, "unit": UNITS[key]} for key, value in quantified.items() if key in IRRIGATION_KEYS
    }
    for key, charge in ION_CHARGES.items():
        if key in quantified:
            screening_input[key] = {"value": quantified[key] * charge / mm[key], "unit": "meq/L"}
    if "NO3_N" not in screening_input and "NO3" in quantified:
        screening_input["NO3_N"] = {"value": quantified["NO3"] * mm["N"] / mm["NO3"], "unit": "mg/L"}
    if "NO3" in conflicts:
        screening_input.pop("NO3_N", None)

    screening = None
    if screening_input:
        irrigation = use if use in ("surface", "sprinkler", "drip") else None
        screening = water_thresholds({"measurements": screening_input, "irrigation": irrigation})
    if screening:
        _reference_bands(screening, use)
        if screening["metrics"].get("SAR_conflict"):
            conflicts.append("SAR")
    metrics = dict(screening["metrics"]) if screening else {}
    if "Ca" in quantified and "Mg" in quantified:
        metrics["hardness_calculated"] = mm["CaCO3"] * (quantified["Ca"] / mm["Ca"] + quantified["Mg"] / mm["Mg"])

    results = screening["results"] if screening and use != "hydroponic" else []
    if use != "hydroponic":
        results.extend(_trace_results(values))
    return {
        "use": use,
        "measurements": [
            {"key": key, "value": values[key], "unit": UNITS[key], "status": evidence_status(values[key])}
            for key in UNITS
            if key in values
        ],
        "results": results,
        "metrics": metrics,
        "conflicts": conflicts,
    }
