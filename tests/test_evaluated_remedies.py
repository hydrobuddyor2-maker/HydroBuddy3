"""Regression for actual independent trial solves, not fertilizer recommendations."""

import pytest

from tests.test_agrinest_yara_soil import FERTILIZERS, PROFILE, WATER


def test_lab_21666_map_trial_matches_independent_solve(api_client):
    targets = api_client.get("/nutrient-solutions/" + PROFILE).json()["targets_mg_per_l"]
    allowed = FERTILIZERS + ["MnSO₄·H₂O", "ZnSO₄·7H₂O", "CuSO₄·5H₂O", "H₃BO₃"]
    payload = {
        "liters": 1000,
        "targets": targets,
        "water_profile": {"mg_per_l": {**WATER, "NH4": "Trace", "Mn": "<0.01"}},
        "fertilizers_allowed": allowed,
        "solver_config": {"balanced_nutrients": True},
    }
    baseline = api_client.post("/solve", json=payload)
    evaluated = api_client.post("/solve", json={**payload, "evaluate_remedies": True})
    expanded = api_client.post("/solve", json={**payload, "fertilizers_allowed": [*allowed, "Yara Tera KRISTA MAP"]})
    assert baseline.status_code == evaluated.status_code == expanded.status_code == 200
    primary, reviewed, independent = baseline.json(), evaluated.json(), expanded.json()
    report = reviewed["nutrient_diagnostics"].pop("evaluated_remedies")
    assert reviewed == primary
    assert report["requires_user_confirmation"]
    assert report["evaluations"] <= report["max_evaluations"]
    trial = next(option for option in report["options"] if option["name"] == "Yara Tera KRISTA MAP")
    assert trial["status"] == "evaluated_candidate"
    assert trial["candidate_fertilizers"] == independent["fertilizers"]
    assert trial["feasibility"] == independent["nutrient_diagnostics"]["feasibility"]
    assert trial["feasibility"]["application_status"] == "draft_only"
    assert {"S", "B"} <= set(trial["remaining_constraints"])
    nh4 = trial["comparison"]["N_NH4"]
    assert nh4["basis"] == "known_contribution_only"
    assert nh4["candidate_mg_per_l"] == pytest.approx(10.1675, abs=0.001)
    assert nh4["absolute_error_reduction_mg_per_l"] > 0
    assert trial["comparison"]["N_NH4"]["candidate_constraint"]["status"] == "unknown"
    print("AGRINEST MAP TRIAL", nh4, trial["remaining_constraints"], flush=True)


def test_price_missing_does_not_change_original_economic_constraints(api_client):
    payload = {
        "liters": 1000,
        "targets": {"N_NH4": 10, "P": 40, "Ca": 30},
        "water_profile": {"mg_per_l": {"Ca": 30, "NH4": 0, "P": 0}},
        "fertilizers_allowed": ["Haifa Monokaliumphosphat MKP"],
        "fertilizer_prices_per_kg": {"Haifa Monokaliumphosphat MKP": 10},
        "solver_config": {"balanced_nutrients": True},
        "evaluate_remedies": True,
    }
    response = api_client.post("/solve", json=payload)
    assert response.status_code == 200, response.text
    report = response.json()["nutrient_diagnostics"]["evaluated_remedies"]
    assert report["evaluations"] == 0
    assert report["options"]
    assert all(option["reason"] == "additional_product_price_required" for option in report["options"])
