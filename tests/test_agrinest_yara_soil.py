"""Baseline characterization, not an irrigation recommendation (lab 21666)."""

import json
import subprocess
import sys
from pathlib import Path

import pytest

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
PROFILE = "AGR001_Yara2026_p53_Base"


def test_yara_soil_real_water(api_client):
    profile = api_client.get("/nutrient-solutions/" + PROFILE)
    assert profile.status_code == 200, profile.text
    targets = profile.json()["targets_mg_per_l"]
    assert targets["N_total"] == 131 and targets["K"] == 156
    allowed = FERTILIZERS + ["MnSO₄·H₂O", "ZnSO₄·7H₂O", "CuSO₄·5H₂O", "H₃BO₃"]
    water = api_client.post(
        "/calculate", json={"liters": 1000, "fertilizers": [], "water_mg_l": WATER, "osmosis_percent": 0}
    )
    assert water.status_code == 200, water.text
    print("YARA_SOIL_WATER", water.text, flush=True)
    for name, config in (
        ("default", {}),
        ("N_forms_and_S", {"nitrogen_objective_mode": "n_forms_only", "s_objective_enabled": True}),
    ):
        response = api_client.post(
            "/solve",
            json={
                "liters": 1000,
                "targets": targets,
                "water_profile": {"mg_per_l": WATER, "osmosis_percent": 0},
                "fertilizers_allowed": allowed,
                "fixed_grams": {},
                "urea_as_nh4": False,
                "solver_config": config,
            },
        )
        assert response.status_code == 200, response.text
        solved = response.json()
        print("YARA_SOIL_RESULT", name, json.dumps(solved, ensure_ascii=False), flush=True)
        assert solved["fertilizers"]
        dose = api_client.post(
            "/calculate",
            json={
                "liters": 1000,
                "fertilizers": [{"name": x["name"], "grams": x["grams"]} for x in solved["fertilizers"]],
                "water_mg_l": WATER,
                "osmosis_percent": 0,
            },
        )
        assert dose.status_code == 200, dose.text
        print("YARA_SOIL_FINAL", name, dose.text, flush=True)


def test_three_engine_shared_fixture(api_client):
    root = Path(__file__).resolve().parents[1]
    fixture = json.loads(
        subprocess.check_output([sys.executable, str(root / "scripts/prepare_lab_fixture.py")], text=True)
    )
    names = [item["name"] for item in fixture["products"]]
    assert names == FERTILIZERS + ["MnSO₄·H₂O", "ZnSO₄·7H₂O", "CuSO₄·5H₂O", "H₃BO₃", "Yara Tera KRISTA MAP"]
    profile = api_client.get("/nutrient-solutions/" + PROFILE)
    assert profile.status_code == 200, profile.text
    assert profile.json()["targets_mg_per_l"] == fixture["profile"]["targets_mg_per_l"]
    raw = fixture["water_raw"]
    assert raw == {**WATER, "NH4": "Trace", "Mn": "<0.01"}
    liters = fixture["liters"]
    water = api_client.post("/calculate", json={"liters": liters, "fertilizers": [], "water_mg_l": raw})
    assert water.status_code == 200, water.text
    measured = water.json()["water_elements_mg_per_l"]
    for symbol, value in fixture["water"].items():
        assert measured[symbol] == pytest.approx(value, abs=1e-9)
    # Verify the same elemental assay in the existing core for each product.
    for product in fixture["products"]:
        response = api_client.post(
            "/calculate", json={"liters": liters, "fertilizers": [{"name": product["name"], "grams": liters}]}
        )
        assert response.status_code == 200, response.text
        actual = response.json()["fertilizer_elements_mg_per_l"]
        for symbol, percentage in product["elements"].items():
            assert actual[symbol] == pytest.approx(percentage * 10, abs=1e-9)
    config = {"balanced_nutrients": True}
    print("HORTICALC_INPUT", json.dumps(fixture, ensure_ascii=False), flush=True)
    print("HORTICALC_SETTINGS", json.dumps(config), flush=True)
    solved = api_client.post(
        "/solve",
        json={
            "liters": liters,
            "targets": fixture["profile"]["targets_mg_per_l"],
            "water_profile": {"mg_per_l": raw, "osmosis_percent": 0},
            "fertilizers_allowed": names,
            "solver_config": config,
        },
    )
    assert solved.status_code == 200, solved.text
    result = solved.json()
    print("HORTICALC_RESULT", json.dumps(result, ensure_ascii=False), flush=True)
    rows = result["nutrient_diagnostics"]["elements"]
    assert rows["S"]["water_excess_mg_per_l"] == pytest.approx(9.7240944967136)
    assert rows["B"]["water_excess_mg_per_l"] == pytest.approx(0.492)
    assert rows["N_NH4"]["water_mg_per_l"] is None
    assert rows["Mn"]["water_mg_per_l"] is None
    assert all(item["name"] in names and item["grams"] >= 0 for item in result["fertilizers"])
    final = api_client.post(
        "/calculate", json={"liters": liters, "fertilizers": result["fertilizers"], "water_mg_l": raw}
    )
    assert final.status_code == 200, final.text
    print("HORTICALC_FINAL", final.text, flush=True)
    # Independent linear inventory check, using the shared fixture percentages.
    doses = {item["name"]: item["grams"] for item in result["fertilizers"]}
    achieved = final.json()["elements_mg_per_l"]
    for symbol in fixture["profile"]["targets_mg_per_l"]:
        forms = ("N_NO3", "N_NH4", "N_UREA") if symbol == "N_total" else (symbol,)
        expected = sum(fixture["water"].get(form, 0) for form in forms)
        expected += sum(
            doses.get(product["name"], 0) * 10 / liters * sum(product["elements"].get(form, 0) for form in forms)
            for product in fixture["products"]
        )
        assert achieved.get(symbol, 0) == pytest.approx(expected, abs=1e-8)


def test_priority06_reference_baseline_and_optional_chemistry(api_client):
    """Priority 6.1: capture real baseline and protect nominal nutrient inventory."""
    from horticalc.solver_history import snapshot_fingerprint

    root = Path(__file__).resolve().parents[1]
    fixture = json.loads(
        subprocess.check_output([sys.executable, str(root / "scripts/prepare_lab_fixture.py")], text=True)
    )
    payload = {
        "liters": fixture["liters"],
        "targets": fixture["profile"]["targets_mg_per_l"],
        "water_profile": {"mg_per_l": fixture["water_raw"], "osmosis_percent": 0},
        "fertilizers_allowed": [item["name"] for item in fixture["products"]],
        "solver_config": {"balanced_nutrients": True},
    }
    assert payload["liters"] == 1000 and len(payload["fertilizers_allowed"]) == 12
    assert payload["fertilizers_allowed"][-1] == "Yara Tera KRISTA MAP"
    assert payload["water_profile"]["mg_per_l"]["NH4"] == "Trace"
    assert payload["water_profile"]["mg_per_l"]["Mn"] == "<0.01"

    def post(endpoint, data):
        response = api_client.post(endpoint, json=data)
        assert response.status_code == 200, response.text
        return response.json()

    baseline = post("/solve", payload)
    recipe = {
        "liters": payload["liters"],
        "fertilizers": baseline["fertilizers"],
        "water_mg_l": fixture["water_raw"],
        "osmosis_percent": 0,
    }
    nominal = post("/calculate", recipe)
    plan = post("/stock-solutions/plan", {"recipe": recipe, "settings": {"schema_version": 2, "mode": "direct"}})
    assert plan["complete"]
    assert plan["final_solution"]["elements_mg_per_l"] == pytest.approx(nominal["elements_mg_per_l"])
    snapshot = {
        "inputs": payload,
        "doses": baseline["fertilizers"],
        "achieved_elements_mg_per_l": baseline["achieved_elements_mg_per_l"],
        "delivery_settings": plan["settings"],
    }
    print(
        "PRIORITY06_BASELINE",
        json.dumps(
            {
                "snapshot": snapshot,
                "fingerprint": snapshot_fingerprint(snapshot),
                "nominal": nominal["elements_mg_per_l"],
                "water": nominal["water_elements_mg_per_l"],
                "fertilizer": nominal["fertilizer_elements_mg_per_l"],
                "delivery": plan["delivery"],
                "errors_mg_per_l": baseline["errors_mg_per_l"],
                "chemistry": plan["precipitation_chemistry"],
            },
            ensure_ascii=False,
        ),
        flush=True,
    )
    # No invented final-solution pH, carbon inventory, or missing water measurements.
    for chemistry in ({}, {"temperature_c": 25, "allocate_solids": True}):
        compared = post("/solve", {**payload, "solution_chemistry": chemistry})
        assert compared["fertilizers"] == baseline["fertilizers"]
        assert compared["achieved_elements_mg_per_l"] == pytest.approx(baseline["achieved_elements_mg_per_l"])
        report = compared["nutrient_diagnostics"]["solution_chemistry"]
        assert report["status"] in {"insufficient_evidence", "not_screened", "unsupported_inventory"}
        calc = post("/calculate", {**recipe, "solution_chemistry": chemistry})
        for key in ("elements_mg_per_l", "water_elements_mg_per_l", "fertilizer_elements_mg_per_l"):
            assert calc[key] == pytest.approx(nominal[key])
        print("PRIORITY06_CHEMISTRY", json.dumps(report, ensure_ascii=False), flush=True)


def test_priority06_equilibrium_status_does_not_destroy_nominal_result(api_client, monkeypatch):
    from horticalc import solution_chemistry
    from horticalc.solution_equilibrium import DeliveryError

    recipe = {
        "liters": 1000,
        "fertilizers": [{"name": "KNO₃", "grams": 10}],
        "water_mg_l": {},
        "osmosis_percent": 100,
    }
    evidence = {
        "temperature_c": 25,
        "solvent_kg_per_l": 1,
        "inorganic_carbon_mmol_per_l": 0,
        "measured_final_ph": 7,
    }

    def calculate(settings):
        response = api_client.post("/calculate", json={**recipe, "solution_chemistry": settings})
        assert response.status_code == 200, response.text
        return response.json()

    baseline = calculate(None)
    valid = calculate(evidence)
    assert valid["solution_chemistry"]["status"] == "screened"
    missing = calculate({"temperature_c": 25})
    assert missing["solution_chemistry"]["status"] == "insufficient_evidence"
    outside = calculate({**evidence, "temperature_c": 46})
    assert outside["solution_chemistry"]["reason"] == "temperature_out_of_range"

    # Exercise the error propagation contract with a controlled numerical failure.
    # This is not an actual failed equilibrium run and does not modify the solver.
    def no_convergence(*args, **kwargs):
        raise DeliveryError("nonconvergent", "controlled test of numerical failure")

    monkeypatch.setattr(solution_chemistry, "assess_solution", no_convergence)
    failed = calculate(evidence)
    assert failed["solution_chemistry"]["reason"] == "nonconvergent"
    for result in (valid, missing, outside, failed):
        for key in ("elements_mg_per_l", "fertilizer_elements_mg_per_l", "water_elements_mg_per_l"):
            assert result[key] == pytest.approx(baseline[key])
    saved = api_client.post("/recipes", json={**recipe, "name": "Priority 6 nominal recipe"})
    assert saved.status_code == 200, saved.text
    reopened = api_client.get("/recipes/" + saved.json()["filename"])
    assert reopened.status_code == 200, reopened.text
    assert reopened.json()["fertilizers"] == recipe["fertilizers"]
    print("PRIORITY06_STATUS", valid["solution_chemistry"]["status"], missing["solution_chemistry"]["status"])
    print("PRIORITY06_FAILURES", outside["solution_chemistry"]["reason"], failed["solution_chemistry"]["reason"])
