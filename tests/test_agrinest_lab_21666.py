"""Baseline characterization, not an irrigation recommendation (lab 21666)."""

import json
from pathlib import Path

import yaml

# Measured treated water, mg/L. pH 6.00 and measured EC 0.48 dS/m
# are metadata, not supported composition keys of the upstream API.
# N-NO3 = 3.9 mg N/L, convert to NO3 ion mass.
# NH3 trace and Mn <0.01 are not quantified: omit, not measured zero.
WATER = {
    "Ca": 30.0,
    "Mg": 14.4,
    "Na": 57.5,
    "Cl": 46.2,
    "CO3": 0.0,
    "HCO3": 73.2,
    "SO4": 125.0,
    "NO3": 3.9 * 62.0049 / 14.0067,
    "P": 0.01,
    "K": 2.3,
    "Fe": 0.012,
    "Zn": 0.017,
    "Cu": 0.003,
    "B": 0.60,
}
FERTILIZERS = [
    "Yara Tera CALCINIT",
    "Kaliumnitrat Multi-K RECI 13,5 - 0 - 46,5",
    "Haifa Monokaliumphosphat MKP",
    "Haifa MAG Magnesiumnitrat 11-0-0+16MgO",
    "K+S EPSO Top Bittersalz 16-39",
    "Haifa SOP Bio Kaliumsulfat wasserlöslich 0-0-52",
    "Biolchim Eisenchelat Fe EDTA 13%",
]
PROFILE = Path(__file__).resolve().parents[1] / "data/nutrient_solutions/Yeo_2023_Paprika_NIHHS_Coir_Groups1_2.yml"


def test_lab_21666_water_and_solver(api_client):
    report = {
        "lab": 21666,
        "measured_ec_ds_m": 0.48,
        "measured_ph": 6.0,
        "unquantified": {"N-NH3": "Trace", "Mn": "<0.01 mg/L"},
        "api_water": WATER,
        "liters": 1000,
    }
    profile = yaml.safe_load(PROFILE.read_text(encoding="utf-8"))
    report["reference_profile"] = profile
    report["allowed_fertilizers"] = FERTILIZERS

    def request(endpoint, payload):
        response = api_client.post(endpoint, json=payload)
        report[endpoint + "_" + str(len(report))] = {
            "status": response.status_code,
            "body": response.json(),
        }
        print("LAB21666_RESPONSE", endpoint, response.status_code, response.text, flush=True)
        assert response.status_code == 200, response.text
        return response.json()

    water_only = request(
        "/calculate",
        {"liters": 1000, "fertilizers": [], "water_mg_l": WATER, "osmosis_percent": 0},
    )
    assert abs(water_only["elements_mg_per_l"]["Ca"] - 30) < 0.01
    assert abs(water_only["elements_mg_per_l"]["N_NO3"] - 3.9) < 0.01
    for water, label in ((WATER, "measured"), ({}, "zero_water_control")):
        report["case"] = label
        print("LAB21666_CASE", label, flush=True)
        solved = request(
            "/solve",
            {
                "liters": 1000,
                "targets": profile["targets_mg_per_l"],
                "water_profile": {"mg_per_l": water, "osmosis_percent": 0},
                "fertilizers_allowed": FERTILIZERS,
                "fixed_grams": {},
                "urea_as_nh4": False,
            },
        )
        assert solved["liters"] == 1000
    print("LAB21666_REPORT", json.dumps(report, ensure_ascii=False), flush=True)
