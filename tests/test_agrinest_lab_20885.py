"""Independent 20885/P53 comparison; preserves the 21666 acceptance cases."""

import json
import subprocess
import sys
from pathlib import Path

import pytest


def test_lab_20885_shared_inventory_and_actual_solver(api_client):
    root = Path(__file__).resolve().parents[1]
    fixture = json.loads(
        subprocess.check_output(
            [sys.executable, str(root / "scripts/prepare_lab_fixture.py"), "--lab", "20885"],
            text=True,
        )
    )
    water = fixture["water_raw"]
    products = fixture["products"]
    names = [product["name"] for product in products]
    assert len(names) == len(set(names)) == 13
    assert names.count("Yara Tera KRISTA MAP") == 1
    assert "NH₄NO₃" in names
    assert water == {
        "Ca": 60,
        "Mg": 31.2,
        "Na": 131,
        "Cl": 188,
        "CO3": 0.0,
        "HCO3": 73.2,
        "SO4": 202.0,
        "NO3": 0.28 * 62.0049 / 14.0067,
        "P": 0.002,
        "K": 3.4,
        "Fe": 0.120,
        "Zn": 0.059,
        "Mn": 0.004,
        "Cu": 0.009,
        "B": 0.49,
    }
    assert fixture["metadata"]["pH"] == 7.15 and fixture["metadata"]["EC"] == 0.97
    targets = fixture["profile"]["targets_mg_per_l"]
    profile = api_client.get("/nutrient-solutions/AGR001_Yara2026_p53_Base")
    assert profile.status_code == 200 and profile.json()["targets_mg_per_l"] == targets
    liters = fixture["liters"]
    assert liters == 1000

    def post(path, payload):
        response = api_client.post(path, json=payload)
        assert response.status_code == 200, response.text
        return response.json()

    measured = post("/calculate", {"liters": liters, "fertilizers": [], "water_mg_l": water})
    for symbol, value in fixture["water"].items():
        assert measured["water_elements_mg_per_l"][symbol] == pytest.approx(value, abs=1e-9)
    for product in products:
        actual = post("/calculate", {"liters": liters, "fertilizers": [{"name": product["name"], "grams": liters}]})
        for symbol, percentage in product["elements"].items():
            assert actual["fertilizer_elements_mg_per_l"][symbol] == pytest.approx(percentage * 10, abs=1e-9)
    print("HORTICALC_20885_INPUT", json.dumps(fixture, ensure_ascii=False), flush=True)
    for label, config in (
        ("balanced", {"balanced_nutrients": True}),
        ("N_forms_and_S", {"nitrogen_objective_mode": "n_forms_only", "s_objective_enabled": True}),
    ):
        result = post(
            "/solve",
            {
                "liters": liters,
                "targets": targets,
                "water_profile": {"mg_per_l": water, "osmosis_percent": 0},
                "fertilizers_allowed": names,
                "solver_config": config,
            },
        )
        rows = result["nutrient_diagnostics"]["elements"]
        assert rows["S"]["water_excess_mg_per_l"] == pytest.approx(202 * 32.065 / 96.0626 - 32)
        assert rows["B"]["water_excess_mg_per_l"] == pytest.approx(0.382)
        assert rows["Mn"]["water_mg_per_l"] == pytest.approx(0.004)
        assert all(item["name"] in names and item["grams"] >= 0 for item in result["fertilizers"])
        assert result["fertilizers"]
        final = post(
            "/calculate",
            {"liters": liters, "fertilizers": result["fertilizers"], "water_mg_l": water},
        )
        doses = {item["name"]: item["grams"] for item in result["fertilizers"]}
        for symbol in targets:
            forms = ("N_NO3", "N_NH4", "N_UREA") if symbol == "N_total" else (symbol,)
            expected = sum(fixture["water"].get(form, 0) for form in forms)
            expected += sum(
                doses.get(product["name"], 0) * 10 / liters * sum(product["elements"].get(form, 0) for form in forms)
                for product in products
            )
            assert final["elements_mg_per_l"].get(symbol, 0) == pytest.approx(expected, abs=1e-8)
        print("HORTICALC_20885_RESULT", label, json.dumps(result, ensure_ascii=False), flush=True)
        print("HORTICALC_20885_FINAL", label, json.dumps(final, ensure_ascii=False), flush=True)
