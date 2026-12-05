import pytest

from tests.test_agrinest_yara_soil import FERTILIZERS, PROFILE

WATER = {
    "Ca": 60,
    "Mg": 31.2,
    "Na": 131,
    "Cl": 188,
    "CO3": 0,
    "HCO3": 73.2,
    "SO4": 202,
    "NO3": 0.28 * 62.0049 / 14.0067,
    "P": 0.002,
    "K": 3.4,
    "Fe": 0.120,
    "Zn": 0.059,
    "Mn": 0.004,
    "Cu": 0.009,
    "B": 0.49,
}
ALLOWED = FERTILIZERS + [
    "Yara Tera KRISTA MAP",
    "NH₄NO₃",
    "MnSO₄·H₂O",
    "ZnSO₄·7H₂O",
    "CuSO₄·5H₂O",
    "H₃BO₃",
]
CONFIG = {"solver_model": "relative_minimax"}


def test_lab_20885_relative_minimax(api_client):
    targets = api_client.get("/nutrient-solutions/" + PROFILE).json()["targets_mg_per_l"]
    payload = {
        "liters": 1000,
        "targets": targets,
        "water_profile": {"mg_per_l": WATER, "osmosis_percent": 0},
        "fertilizers_allowed": ALLOWED,
    }
    baseline = api_client.post("/solve", json=payload)
    response = api_client.post("/solve", json={**payload, "solver_config": CONFIG})
    assert baseline.status_code == response.status_code == 200, response.text
    old, new = baseline.json(), response.json()
    final = new["achieved_elements_mg_per_l"]
    diag = new["nutrient_diagnostics"]
    rel = diag["relative_minimax"]
    assert rel["status"] == "optimized"
    assert set(rel["unavoidable_water_excess_mg_per_l"]) == {"Mg", "S", "B"}
    assert {"N_total", "N_NO3", "N_NH4", "S"} <= set(new["objective_elements"])
    keys = [k for k, v in targets.items() if v > 0 and k not in {"Mg", "S", "B"}]

    def worst(result):
        return max(abs(result["achieved_elements_mg_per_l"][k] / targets[k] - 1) for k in keys)

    assert worst(new) < worst(old)
    assert worst(new) <= 0.20
    assert final["B"] == pytest.approx(0.49)
    assert diag["feasibility"]["application_status"] == "draft_only"
    rebuilt = api_client.post(
        "/calculate",
        json={"liters": 1000, "fertilizers": new["fertilizers"], "water_mg_l": WATER, "osmosis_percent": 0},
    )
    assert rebuilt.status_code == 200, rebuilt.text
    for key in keys + ["B", "Mg", "S"]:
        assert rebuilt.json()["elements_mg_per_l"][key] == pytest.approx(final[key], abs=1e-6)
    print("LAB20885_RELATIVE", final, rel, new["fertilizers"], flush=True)


@pytest.mark.parametrize("maximum,expected", [(80, "optimized"), (20, "constraints_infeasible")])
def test_relative_hard_bounds(api_client, maximum, expected):
    response = api_client.post(
        "/solve",
        json={
            "liters": 1000,
            "targets": {"Ca": 100},
            "water_profile": {"mg_per_l": {"Ca": 30}},
            "fertilizers_allowed": ["Yara Tera CALCINIT"],
            "nutrient_bounds_mg_per_l": {"Ca": {"maximum": maximum}},
            "solver_config": CONFIG,
        },
    )
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["nutrient_diagnostics"]["relative_minimax"]["status"] == expected
    assert data["achieved_elements_mg_per_l"]["Ca"] == pytest.approx(80 if maximum == 80 else 30)
    if maximum == 20:
        assert not data["fertilizers"]
        assert data["nutrient_diagnostics"]["feasibility"]["application_status"] == "draft_only"


def test_priority_and_fixed_dose_volume_scaling(api_client):
    payload = {
        "liters": 1000,
        "targets": {"Ca": 80, "N_NO3": 100},
        "water_profile": {"mg_per_l": {"Ca": 60, "NO3": 0}},
        "fertilizers_allowed": ["Yara Tera CALCINIT"],
        "solver_config": {
            **CONFIG,
            "target_priorities": {"Ca": {"under": 1, "over": 1}, "N_NO3": {"under": 3, "over": 3}},
        },
    }
    result = api_client.post("/solve", json=payload)
    doubled = api_client.post("/solve", json={**payload, "liters": 2000})
    assert result.status_code == doubled.status_code == 200
    a, b = result.json(), doubled.json()
    assert a["achieved_elements_mg_per_l"]["Ca"] == pytest.approx(80, abs=0.0001)
    assert b["fertilizers"][0]["grams"] == pytest.approx(2 * a["fertilizers"][0]["grams"])
    fixed = api_client.post("/solve", json={**payload, "fixed_grams": {"Yara Tera CALCINIT": 10}})
    assert fixed.status_code == 200, fixed.text
    assert fixed.json()["fertilizers"][0]["grams"] == 10


def test_lab_20885_explicit_no_extra_magnesium(api_client):
    targets = api_client.get("/nutrient-solutions/" + PROFILE).json()["targets_mg_per_l"]
    response = api_client.post(
        "/solve",
        json={
            "liters": 1000,
            "targets": targets,
            "water_profile": {"mg_per_l": WATER, "osmosis_percent": 0},
            "fertilizers_allowed": ALLOWED,
            "nutrient_bounds_mg_per_l": {"Mg": {"maximum": 31.2}, "B": {"maximum": 0.49}},
            "solver_config": CONFIG,
        },
    )
    assert response.status_code == 200, response.text
    data = response.json()
    final = data["achieved_elements_mg_per_l"]
    assert final["Mg"] == pytest.approx(31.2)
    assert final["B"] == pytest.approx(0.49)
    keys = [k for k, v in targets.items() if v > 0 and k not in {"Mg", "S", "B"}]
    assert max(abs(final[k] / targets[k] - 1) for k in keys) <= 0.20
    print("LAB20885_NO_ADDED_MG", final, data["nutrient_diagnostics"]["relative_minimax"], flush=True)


def test_relative_preserves_zero_nitrogen_and_unknown_water(api_client):
    response = api_client.post(
        "/solve",
        json={
            "liters": 1000,
            "targets": {"N_total": 100, "N_NO3": 100, "N_NH4": 0, "N_UREA": 0},
            "water_profile": {"mg_per_l": {"NO3": 0, "NH4": "Trace"}},
            "fertilizers_allowed": ["KNO₃", "Yara Tera CALCINIT"],
            "solver_config": CONFIG,
        },
    )
    assert response.status_code == 200, response.text
    data = response.json()
    assert {"N_total", "N_NO3", "N_NH4", "N_UREA"} <= set(data["objective_elements"])
    assert data["achieved_elements_mg_per_l"].get("N_NH4", 0) == pytest.approx(0, abs=1e-5)
    row = data["nutrient_diagnostics"]["elements"]["N_NH4"]
    assert row["water_mg_per_l"] is None
    assert row["target_state"] == "explicit_zero"
    assert data["nutrient_diagnostics"]["feasibility"]["application_status"] == "draft_only"
