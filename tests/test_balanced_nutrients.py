import pytest

from tests.test_agrinest_yara_soil import FERTILIZERS, PROFILE, WATER


def test_balanced_fit_on_original_21666_improves_relative_deviation(api_client):
    targets = api_client.get("/nutrient-solutions/" + PROFILE).json()["targets_mg_per_l"]
    payload = {
        "liters": 1000,
        "targets": targets,
        "water_profile": {"mg_per_l": {**WATER, "NH4": "Trace", "Mn": "<0.01"}, "osmosis_percent": 0},
        "fertilizers_allowed": FERTILIZERS + ["MnSO₄·H₂O", "ZnSO₄·7H₂O", "CuSO₄·5H₂O", "H₃BO₃"],
    }
    baseline = api_client.post("/solve", json=payload)
    balanced = api_client.post("/solve", json={**payload, "solver_config": {"balanced_nutrients": True}})
    assert baseline.status_code == balanced.status_code == 200
    old, new = baseline.json(), balanced.json()
    keys = ("N_NO3", "N_NH4", "P", "K", "Ca", "Mg", "Fe", "Mn", "Zn", "Cu")

    def score(result):
        return sum(abs(result["achieved_elements_mg_per_l"][key] / targets[key] - 1) for key in keys)

    assert score(new) < score(old)
    assert {"N_NO3", "N_NH4", "S"} <= set(new["objective_elements"])
    assert "N_total" not in new["objective_elements"]
    assert new["nutrient_diagnostics"]["balanced_nutrients"]["status"] == "optimized"
    assert new["nutrient_diagnostics"]["feasibility"]["application_status"] == "draft_only"


@pytest.mark.parametrize("maximum, expected", [(80, "optimized"), (20, "constraints_infeasible")])
def test_balanced_fit_respects_explicit_calcium_ceiling(api_client, maximum, expected):
    response = api_client.post(
        "/solve",
        json={
            "liters": 1000,
            "targets": {"Ca": 100},
            "water_profile": {"mg_per_l": {"Ca": 30}},
            "fertilizers_allowed": ["Yara Tera CALCINIT"],
            "nutrient_bounds_mg_per_l": {"Ca": {"maximum": maximum}},
            "solver_config": {"balanced_nutrients": True},
        },
    )
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["nutrient_diagnostics"]["balanced_nutrients"]["status"] == expected
    if expected == "optimized":
        assert result["achieved_elements_mg_per_l"]["Ca"] == pytest.approx(80)
    else:
        assert not result["fertilizers"]
        assert result["nutrient_diagnostics"]["feasibility"]["application_status"] == "draft_only"


def test_ammonium_bank_screen_and_expanded_pool(api_client):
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
    expanded = api_client.post("/solve", json={**payload, "fertilizers_allowed": [*allowed, "Yara Tera KRISTA MAP"]})
    assert baseline.status_code == expanded.status_code == 200
    rows = baseline.json()["nutrient_diagnostics"]["balanced_nutrients"]["ammonium_source_options"]
    candidate = next(row for row in rows if row["name"] == "Yara Tera KRISTA MAP")
    assert candidate["limiting_nutrient"] == "P"
    assert "Ca" not in candidate["co_nutrients"]
    result = expanded.json()
    assert result["achieved_elements_mg_per_l"]["N_NH4"] == pytest.approx(10.1675, abs=0.001)
    assert result["nutrient_diagnostics"]["feasibility"]["application_status"] == "draft_only"


def test_fertilizer_preflight_detects_original_ammonium_bottleneck(api_client):
    targets = api_client.get("/nutrient-solutions/" + PROFILE).json()["targets_mg_per_l"]
    allowed = FERTILIZERS + ["MnSO₄·H₂O", "ZnSO₄·7H₂O", "CuSO₄·5H₂O", "H₃BO₃"]
    request = {
        "liters": 1000,
        "targets": targets,
        "water_profile": {"mg_per_l": {**WATER, "NH4": "Trace", "Mn": "<0.01"}},
        "fertilizers_allowed": allowed,
        "solver_config": {"balanced_nutrients": True},
    }
    response = api_client.post("/solve/fertilizer-screen", json=request)
    assert response.status_code == 200, response.text
    report = response.json()
    assert report["status"] == "shortfall_on_quantified_inputs"
    assert report["selected_ammonium_upper_bound_mg_per_l"] == pytest.approx(2.9599, abs=0.001)
    assert any(option["name"] == "Yara Tera KRISTA MAP" for option in report["ammonium_source_options"])
    expanded = api_client.post(
        "/solve/fertilizer-screen",
        json={
            **request,
            "fertilizers_allowed": [*allowed, "Yara Tera KRISTA MAP"],
        },
    )
    assert expanded.status_code == 200, expanded.text
    assert expanded.json()["selected_ammonium_upper_bound_mg_per_l"] == pytest.approx(10.1675, abs=0.002)


@pytest.mark.parametrize(
    "config",
    [
        {"solver_model": "nnls_tuning"},
        {"solver_model": "mass_nnls"},
        {"solver_model": "hierarchical"},
        {"solver_model": "relative_minimax"},
        {"balanced_nutrients": True},
    ],
)
def test_declared_limits_remain_hard_regardless_of_legacy_report_flag(api_client, config):
    payload = {
        "liters": 1000,
        "targets": {"Ca": 100},
        "water_profile": {"mg_per_l": {"Ca": 10}},
        "fertilizers_allowed": ["Yara Tera CALCINIT"],
        "solver_config": config,
        "nutrient_bounds_mg_per_l": {"Ca": {"maximum": 60}},
    }
    strict = api_client.post("/solve", json=payload)
    warned = api_client.post("/solve", json={**payload, "advisory_nutrient_bounds": True})
    assert strict.status_code == warned.status_code == 200, warned.text
    body = warned.json()
    assert body == strict.json()
    assert body["achieved_elements_mg_per_l"]["Ca"] == pytest.approx(60, abs=0.001)
    diagnostics = body["nutrient_diagnostics"]
    assert diagnostics["feasibility"]["constraint_checks"]["Ca"]["status"] == "within"
    assert diagnostics["feasibility"]["application_status"] == "draft_only"
    assert diagnostics["elements"]["Ca"]["delta_mg_per_l"] == pytest.approx(-40, abs=0.001)
    assert diagnostics["manual_nutrient_limits"] == {
        "status": "within",
        "violations": [],
        "target_deviations": ["Ca"],
        "can_export_with_warning": True,
    }


def test_manual_advisory_limits_keep_unknown_water_unverified(api_client):
    response = api_client.post(
        "/solve",
        json={
            "liters": 1000,
            "targets": {"Ca": 100},
            "water_profile": {"mg_per_l": {"Ca": "Trace"}},
            "fertilizers_allowed": ["Yara Tera CALCINIT"],
            "nutrient_bounds_mg_per_l": {"Ca": {"maximum": 60}},
            "advisory_nutrient_bounds": True,
        },
    )
    assert response.status_code == 200, response.text
    diagnostics = response.json()["nutrient_diagnostics"]
    assert diagnostics["feasibility"]["application_status"] == "draft_only"
    assert not diagnostics["manual_nutrient_limits"]["can_export_with_warning"]


def test_manual_report_eligibility_does_not_authorize_delivery(api_client):
    response = api_client.post(
        "/solve",
        json={
            "liters": 1000,
            "targets": {"Ca": 100},
            "water_profile": {"mg_per_l": {"Ca": 10}},
            "fertilizers_allowed": ["Yara Tera CALCINIT"],
            "nutrient_bounds_mg_per_l": {"Ca": {"maximum": 60}},
            "advisory_nutrient_bounds": True,
            "stock_settings": {"mode": "direct", "tanks": {}},
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["delivery_plan"]["exportable"]
    assert not body["delivery_checks"]["can_apply"]
    assert body["delivery_checks"]["can_export_manual"]
    assert not body["delivery_checks"]["delivered_bound_violations_mg_per_l"]
    assert body["nutrient_diagnostics"]["elements"]["Ca"]["delta_mg_per_l"] == pytest.approx(-40, abs=0.001)
