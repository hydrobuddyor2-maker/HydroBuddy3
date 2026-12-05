import numpy as np
import pytest

from horticalc.nutrient_diagnostics import assess_target_feasibility, build_nutrient_diagnostics


def test_zero_cannot_be_reached_when_water_alone_exceeds_it():
    water = {"B": 1.5e-7}
    rows = build_nutrient_diagnostics({"B": 0.0}, water, water, water, 0.0)["elements"]
    result = assess_target_feasibility(
        rows, np.array([[1e-9]]), np.array([0.0]), np.array([True]), np.array([np.inf]), {"B": {"maximum": 1}}
    )

    assert result["status"] == "infeasible"
    assert result["application_status"] == "draft_only"
    assert result["constraint_checks"]["B"]["status"] == "outside"


@pytest.mark.parametrize("boron,expected", [(0.04, "within"), (0.06, "outside"), (None, "unknown")])
def test_api_checks_incidental_nutrient_against_declared_ceiling(api_client, boron, expected):
    response = api_client.post(
        "/solve",
        json={
            "liters": 1000,
            "targets": {"K": 100},
            "fertilizers_allowed": ["Kaliumnitrat Multi-K RECI 13,5 - 0 - 46,5"],
            "water_profile": {"mg_per_l": {"K": 0, "B": boron}},
            "nutrient_bounds_mg_per_l": {"B": {"maximum": 0.05}},
        },
    )
    assert response.status_code == 200, response.text
    feasibility = response.json()["nutrient_diagnostics"]["feasibility"]
    assert feasibility["constraint_checks"]["B"]["status"] == expected
    assert (feasibility["application_status"] == "verified_targets") is (expected == "within")


def test_feasible_constraints_do_not_certify_the_emitted_candidate():
    water = {"K": 0.0}
    rows = build_nutrient_diagnostics({"K": 100}, water, water, {"K": 110}, 0)["elements"]
    result = assess_target_feasibility(
        rows,
        np.array([[1.0]]),
        np.array([0.0]),
        np.array([True]),
        np.array([np.inf]),
        {"K": {"minimum": 95, "maximum": 105}},
    )

    assert result["status"] == "feasible"
    assert result["application_status"] == "draft_only"
    assert result["constraint_checks"]["K"]["status"] == "outside"
