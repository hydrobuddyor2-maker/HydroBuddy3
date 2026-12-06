"""Real API/solver acceptance for independent soil and tissue numerical priorities."""

import pytest


def test_independent_laboratories_change_actual_optimizer_and_preserve_targets(api_client):
    base = {
        "targets": {"N_total": 100.0, "K": 50.0},
        "liters": 10.0,
        "water_profile": {"mg_per_l": {}, "osmosis_percent": 0.0},
        "fertilizers_allowed": ["KNO₃"],
        "solver_config": {"solver_model": "relative_minimax"},
    }
    soil = {
        "profile": "fao_mediterranean_greenhouse",
        "crop": "pepper",
        "stage": "vegetative",
        "sample_depth_cm": [0, 30],
        "measurements": {"K": {"value": 1000, "method": "acetic_acid", "unit": "mg/kg_dry_soil"}},
    }
    tissue = {
        "reference_id": "pepper_veg",
        "composition": {"N": 2.0},
        "sample_matches_reference": True,
        "possible_spray_contamination": False,
    }

    def solve(context=None):
        payload = base if context is None else {**base, "lab_context": context}
        response = api_client.post("/solve", json=payload)
        assert response.status_code == 200, response.text
        return response.json()

    baseline = solve()
    soil_only = solve({"soil": soil})
    tissue_only = solve({"tissue": tissue})
    both = solve({"soil": soil, "tissue": tissue})
    assert soil_only["target_priorities"]["K"]["over"] == 1
    assert tissue_only["target_priorities"]["N_total"]["under"] == 1
    assert both["target_priorities"]["K"]["over"] == 1
    assert both["target_priorities"]["N_total"]["under"] == 1
    assert soil_only["achieved_elements_mg_per_l"]["K"] < baseline["achieved_elements_mg_per_l"]["K"]
    assert tissue_only["achieved_elements_mg_per_l"]["N_total"] > baseline["achieved_elements_mg_per_l"]["N_total"]
    for result in (soil_only, tissue_only, both):
        assert result["targets_mg_per_l"] == base["targets"]
        review = result["nutrient_diagnostics"]["lab_priority_review"]
        assert review["numeric_fertilizer_adjustment_mg_per_l"] is None
        assert review["field_use_approved"] is False
        assert result["nutrient_diagnostics"]["feasibility"]["application_status"] != "verified_targets"
        assert result.get("delivery_plan") is None
    assert "lab_priority_review" not in solve()["nutrient_diagnostics"]


@pytest.mark.parametrize("method", ["unknown", "kjeldahl"])
def test_soil_unknown_or_unavailable_nitrogen_does_not_infer_target(api_client, method):
    soil = {"measurements": {"N_total": {"value": 0.08, "method": method, "unit": "%"}}}
    response = api_client.post(
        "/solve",
        json={"targets": {"N_total": 100}, "fertilizers_allowed": ["KNO₃"], "lab_context": {"soil": soil}},
    )
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["targets_mg_per_l"] == {"N_total": 100}
    assert result["nutrient_diagnostics"]["lab_priority_review"]["decisions"] == []
