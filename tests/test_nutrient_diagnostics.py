import pytest

from horticalc.chemistry import ALLOWED_TARGET_KEYS
from horticalc.data_io import Fertilizer, load_molar_masses
from horticalc.solver import solve_recipe_data
from tests.test_agrinest_yara_soil import FERTILIZERS, PROFILE, WATER


@pytest.mark.parametrize("model", ["nnls_tuning", "mass_nnls", "hierarchical"])
def test_excess_and_unknown_are_reported_outside_objective(model):
    masses = load_molar_masses()
    fertilizer = Fertilizer(name="K", liquid=False, weight_factor=1.0, comp={"K2O": 1.0})
    result = solve_recipe_data(
        {
            "liters": 1000,
            "targets": {"K": 100, "S": 32, "B": 0.108, "Na": 0, "Ca": 80, "Mg": 0},
            "fertilizers_allowed": ["K"],
            "solver_config": {"solver_model": model},
        },
        ferts={"K": fertilizer},
        mm=masses,
        water_profile_data={"mg_per_l": {"SO4": 125, "B": 0.6, "Na": 57.5, "Mg": 0, "K": 0}},
    )
    report = result.to_dict()["nutrient_diagnostics"]
    rows = report["elements"]
    assert rows["S"]["water_mg_per_l"] == pytest.approx(125 * masses["S"] / masses["SO4"])
    assert rows["B"]["water_excess_mg_per_l"] == pytest.approx(0.492)
    assert rows["Na"]["target_state"] == "explicit_zero"
    assert rows["Na"]["delta_percent"] is None
    assert rows["Na"]["water_excess_mg_per_l"] == pytest.approx(57.5, abs=1e-12)
    assert rows["Ca"]["water_mg_per_l"] is None
    assert rows["Ca"]["net_need_mg_per_l"] is None
    assert rows["Mg"]["water_mg_per_l"] == 0
    assert rows["Mg"]["target_mg_per_l"] == 0
    assert rows["Cl"]["target_mg_per_l"] is None
    assert rows["Cl"]["water_exceeds_target"] is None
    assert {"S", "B", "Na"} <= set(report["water_target_exceeded"])
    assert rows["K"]["fertilizer_mg_per_l"] == pytest.approx(result.achieved_elements_mg_l["K"])


def test_partial_nitrogen_and_osmosis_use_same_water_mass():
    fertilizer = Fertilizer(name="K", liquid=False, weight_factor=1.0, comp={"K2O": 1.0})
    masses = load_molar_masses()
    result = solve_recipe_data(
        {"liters": 1000, "targets": {"K": 100, "N_total": 1}, "fertilizers_allowed": ["K"]},
        ferts={"K": fertilizer},
        mm=masses,
        water_profile_data={"mg_per_l": {"NO3": 62}, "osmosis_percent": 50},
    )
    rows = result.nutrient_diagnostics["elements"]
    assert rows["N_total"]["water_state"] == "partial"
    assert rows["N_total"]["water_mg_per_l"] is None
    assert rows["N_total"]["water_exceeds_target"] is True
    assert rows["N_NO3"]["water_mg_per_l"] == pytest.approx(31 * masses["N"] / masses["NO3"])


def test_actual_lab_21666_yara_soil_diagnostics(api_client):
    targets = api_client.get("/nutrient-solutions/" + PROFILE).json()["targets_mg_per_l"]
    response = api_client.post(
        "/solve",
        json={
            "liters": 1000,
            "targets": targets,
            "water_profile": {"mg_per_l": WATER},
            "fertilizers_allowed": FERTILIZERS + ["MnSO₄·H₂O", "ZnSO₄·7H₂O", "CuSO₄·5H₂O", "H₃BO₃"],
        },
    )
    assert response.status_code == 200, response.text
    solved = response.json()
    report = solved["nutrient_diagnostics"]
    rows = report["elements"]
    assert set(rows) >= ALLOWED_TARGET_KEYS
    assert rows["S"]["water_excess_mg_per_l"] == pytest.approx(9.72409, abs=0.001)
    assert rows["B"]["water_excess_mg_per_l"] == pytest.approx(0.492)
    assert rows["Mn"]["water_mg_per_l"] is None
    assert rows["N_NH4"]["water_mg_per_l"] is None
    assert rows["Mo"]["target_mg_per_l"] == 0
    calc = api_client.post(
        "/calculate",
        json={"liters": 1000, "water_mg_l": WATER, "fertilizers": solved["fertilizers"]},
    ).json()
    for key in ALLOWED_TARGET_KEYS:
        row = rows[key]
        assert row["fertilizer_mg_per_l"] == pytest.approx(calc["fertilizer_elements_mg_per_l"].get(key, 0))
        assert row["final_known_contribution_mg_per_l"] == pytest.approx(calc["elements_mg_per_l"].get(key, 0))
    print("AGR002 LAB21666", report["water_target_exceeded"], rows["S"], rows["B"], flush=True)


def test_calculate_preserves_zero_and_unknown(api_client):
    response = api_client.post("/calculate", json={"water_mg_l": {"Ca": 0, "Mg": 10}})
    assert response.status_code == 200
    states = response.json()["water_data_status"]
    assert states["Ca"] == "reported"
    assert states["Mg"] == "reported"
    assert states["S"] == "unknown"


def test_water_profile_roundtrip_preserves_zero_and_unknown(api_client):
    response = api_client.post("/water-profiles", json={"name": "AGR002 sparse", "mg_per_l": {"Ca": 0, "B": 0.6}})
    assert response.status_code == 200, response.text
    loaded = api_client.get("/water-profiles/" + response.json()["filename"]).json()
    assert loaded["mg_per_l"] == {"Ca": 0.0, "B": 0.6}


def test_every_active_profile_reports_all_explicit_targets(api_client):
    listed = api_client.get("/nutrient-solutions")
    assert listed.status_code == 200
    entries = listed.json()
    assert len(entries) == 88
    for entry in entries:
        profile = api_client.get("/nutrient-solutions/" + entry["filename"])
        assert profile.status_code == 200, entry
        targets = profile.json()["targets_mg_per_l"]
        result = api_client.post(
            "/solve",
            json={
                "liters": 1000,
                "targets": targets,
                "water_profile": {"mg_per_l": WATER},
                "fertilizers_allowed": FERTILIZERS + ["MnSO₄·H₂O", "ZnSO₄·7H₂O", "CuSO₄·5H₂O", "H₃BO₃"],
            },
        )
        assert result.status_code == 200, (entry, result.text)
        rows = result.json()["nutrient_diagnostics"]["elements"]
        assert set(rows) >= ALLOWED_TARGET_KEYS
        for key, value in targets.items():
            assert rows[key]["target_mg_per_l"] == value
            assert rows[key]["target_state"] == ("explicit_zero" if value == 0 else "specified")
        assert rows["Mn"]["water_mg_per_l"] is None
        assert rows["N_NH4"]["water_mg_per_l"] is None
    print("AGR002 ALL ACTIVE PROFILES", len(entries), flush=True)


@pytest.mark.parametrize("model", ["nnls_tuning", "mass_nnls", "hierarchical"])
def test_full_formula_feasibility_proves_incompatible_coupled_targets(model):
    salt = Fertilizer(name="KP", liquid=False, weight_factor=1.0, comp={"K2O": 0.5, "P2O5": 0.5})
    result = solve_recipe_data(
        {
            "liters": 1000,
            "targets": {"K": 100, "P": 0},
            "fertilizers_allowed": ["KP"],
            "solver_config": {"solver_model": model},
        },
        ferts={"KP": salt},
        mm=load_molar_masses(),
        water_profile_data={"mg_per_l": {"K": 0, "P": 0}},
    )
    diagnostics = result.nutrient_diagnostics
    assert diagnostics["feasibility"]["status"] == "infeasible"
    assert diagnostics["elements"]["P"]["target_state"] == "explicit_zero"
    assert diagnostics["elements"]["P"]["water_value_state"] == "explicit_zero"
    assert diagnostics["elements"]["P"]["final_exceeds_target"] is True
    assert diagnostics["elements"]["P"]["fertilizer_mg_per_l"] > 0
    assert "P" in diagnostics["feasibility"]["tested_targets"]


def test_unknown_water_cannot_prove_deficiency_or_feasibility():
    salt = Fertilizer(name="K", liquid=False, weight_factor=1.0, comp={"K2O": 1.0})
    result = solve_recipe_data(
        {"liters": 1000, "targets": {"K": 100, "Ca": 80}, "fertilizers_allowed": ["K"]},
        ferts={"K": salt},
        mm=load_molar_masses(),
        water_profile_data={"mg_per_l": {"K": 0}},
    )
    diagnostics = result.nutrient_diagnostics
    ca = diagnostics["elements"]["Ca"]
    assert ca["water_mg_per_l"] is None
    assert ca["final_deficit_mg_per_l"] is None
    assert diagnostics["feasibility"]["status"] == "undetermined_missing_water"
    assert {"code": "missing_water_analysis", "element": "Ca"} in diagnostics["feasibility"]["warnings"]


def test_known_water_excess_proves_infeasibility_despite_other_missing_values():
    salt = Fertilizer(name="K", liquid=False, weight_factor=1.0, comp={"K2O": 1.0})
    result = solve_recipe_data(
        {"liters": 1000, "targets": {"K": 100, "Na": 0, "Ca": 80}, "fertilizers_allowed": ["K"]},
        ferts={"K": salt},
        mm=load_molar_masses(),
        water_profile_data={"mg_per_l": {"K": 0, "Na": 20}},
    )
    assert result.nutrient_diagnostics["feasibility"]["status"] == "infeasible"
    assert any(
        w["code"] == "water_excess" and w["element"] == "Na"
        for w in result.nutrient_diagnostics["feasibility"]["warnings"]
    )


def test_known_feasible_formula_with_only_one_salt():
    salt = Fertilizer(name="K", liquid=False, weight_factor=1.0, comp={"K2O": 1.0})
    result = solve_recipe_data(
        {"liters": 1000, "targets": {"K": 100}, "fertilizers_allowed": ["K"]},
        ferts={"K": salt},
        mm=load_molar_masses(),
        water_profile_data={"mg_per_l": {"K": 0}},
    )
    assert result.nutrient_diagnostics["feasibility"]["status"] == "feasible"


@pytest.mark.parametrize(
    ("element", "form", "factor"),
    [
        ("S", "SO4", 1),
        ("P", "PO4", 1),
        ("P", "P2O5", 2),
        ("K", "K2O", 2),
        ("Ca", "CaO", 1),
        ("Mg", "MgO", 1),
        ("Na", "Na2O", 2),
    ],
)
def test_equivalent_water_forms_do_not_double_count(element, form, factor):
    from horticalc.core import compute_solution

    mm = load_molar_masses()
    value = 20.0
    alternate = value * mm[form] / (factor * mm[element])
    recipe = {"liters": 1000, "fertilizers": []}
    result = compute_solution(recipe, {}, mm, {element: value, form: alternate})
    assert result.water_elements_mg_l[element] == pytest.approx(value)
    with pytest.raises(ValueError, match="Conflicting water measurements"):
        compute_solution(recipe, {}, mm, {element: value, form: alternate * 2})
    with pytest.raises(ValueError, match="Conflicting water measurements"):
        compute_solution(recipe, {}, mm, {element: 0, form: alternate}, osmosis_percent=100)


def test_api_rejects_conflicting_water_analytical_bases(api_client):
    water = {"S": 20, "SO4": 200}
    response = api_client.post("/calculate", json={"liters": 1000, "water_mg_l": water})
    assert response.status_code == 400, response.text
    assert "Conflicting water measurements" in response.text
    response = api_client.post("/water-profiles", json={"name": "Conflicting water", "mg_per_l": water})
    assert response.status_code == 400, response.text


def test_explicit_unknown_trace_and_detection_limit_roundtrip(api_client):
    water = {"Ca": 0, "Mg": None, "NH4": "Trace", "Mn": "<0.01", "K": 2}
    saved = api_client.post("/water-profiles", json={"name": "AGR002 evidence", "mg_per_l": water})
    assert saved.status_code == 200, saved.text
    loaded = api_client.get("/water-profiles/" + saved.json()["filename"]).json()
    assert loaded["mg_per_l"] == water
    response = api_client.post("/calculate", json={"water_mg_l": water})
    assert response.status_code == 200, response.text
    calculated = response.json()
    assert calculated["water_evidence"]["Ca"]["status"] == "explicit_zero"
    assert calculated["water_evidence"]["Mn"]["status"] == "below_detection_limit"
    assert calculated["water_elements_verified_mg_per_l"]["Ca"] == 0
    assert calculated["water_elements_verified_mg_per_l"]["Mg"] is None
    assert calculated["final_elements_verified_mg_per_l"]["N_NH4"] is None
    assert calculated["water_calculation_provisional"] is True
    response = api_client.post(
        "/solve",
        json={
            "liters": 1000,
            "targets": {"K": 100, "Mn": 0.1, "N_NH4": 5},
            "water_profile": {"mg_per_l": water},
            "fertilizers_allowed": ["KNO₃", "MnSO₄·H₂O"],
        },
    )
    assert response.status_code == 200, response.text
    diagnostics = response.json()["nutrient_diagnostics"]
    assert diagnostics["elements"]["Mn"]["water_state"] == "below_detection_limit"
    assert diagnostics["elements"]["N_NH4"]["water_state"] == "trace"
    assert diagnostics["elements"]["Mn"]["net_need_mg_per_l"] is None
    assert diagnostics["feasibility"]["application_status"] == "draft_only"


def test_verified_solution_and_unattained_feasible_result_have_different_application_status(api_client):
    response = api_client.post(
        "/solve",
        json={
            "liters": 1000,
            "targets": {"K": 100},
            "water_profile": {"mg_per_l": {"K": 0}},
            "fertilizers_allowed": ["KNO₃"],
        },
    )
    assert response.status_code == 200, response.text
    result = response.json()["nutrient_diagnostics"]["feasibility"]
    assert result["status"] == "feasible"
    assert result["result_matches_targets"] is True
    assert result["application_status"] == "verified_targets"


def test_unattained_result_is_not_released_even_if_feasible():
    import numpy as np

    from horticalc.nutrient_diagnostics import assess_target_feasibility, build_nutrient_diagnostics

    rows = build_nutrient_diagnostics({"K": 100}, {"K": 0.0}, {"K": 0.0}, {"K": 75.0}, 0.0)["elements"]
    assessment = assess_target_feasibility(
        rows, np.array([[1.0]]), np.array([0.0]), np.array([True]), np.array([np.inf])
    )
    assert assessment["status"] == "feasible"
    assert assessment["application_status"] == "draft_only"
    assert assessment["result_matches_targets"] is False


def test_default_water_is_unknown_not_a_measured_zero(api_client):
    profile = api_client.get("/water-profiles/default").json()
    assert profile["mg_per_l"] == {}
    response = api_client.post("/calculate", json={"water_profile_name": "default"})
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["water_elements_verified_mg_per_l"]["K"] is None
    assert result["water_calculation_provisional"] is True
    response = api_client.post(
        "/solve",
        json={"targets": {"K": 100}, "fertilizers_allowed": ["KNO₃"]},
    )
    assert response.status_code == 200, response.text
    diagnostic = response.json()["nutrient_diagnostics"]
    assert diagnostic["elements"]["K"]["water_mg_per_l"] is None
    assert diagnostic["feasibility"]["application_status"] == "draft_only"


def test_water_excess_is_reported_inside_recipe_tolerance():
    result = solve_recipe_data(
        {"liters": 1000, "targets": {"K": 100}, "fertilizers_allowed": ["K"]},
        ferts={"K": Fertilizer(name="K", liquid=False, weight_factor=1, comp={"K2O": 1})},
        mm=load_molar_masses(),
        water_profile_data={"mg_per_l": {"K": 100.1}},
    )
    report = result.nutrient_diagnostics
    row = report["elements"]["K"]
    assert row["water_prevents_exact_target"] is True
    assert row["water_delta_mg_per_l"] == pytest.approx(0.1)
    assert row["final_mg_per_l"] == pytest.approx(row["water_mg_per_l"] + row["fertilizer_mg_per_l"])
    feasibility = report["feasibility"]
    assert feasibility["status"] == "feasible"
    warning = next(w for w in feasibility["warnings"] if w["code"] == "water_excess")
    assert warning["element"] == "K"
    assert warning["amount_mg_per_l"] == pytest.approx(0.1)


def test_npktools_extended_nutrient_ratios_preserve_unknowns_and_explicit_zero():
    fertilizer = Fertilizer(name="K", liquid=False, weight_factor=1.0, comp={"K2O": 1.0})
    result = solve_recipe_data(
        {
            "liters": 1000,
            "targets": {"N_total": 120, "K": 200, "Mg": 40, "S": 30, "P": 0},
            "fertilizers_allowed": ["K"],
        },
        ferts={"K": fertilizer},
        mm=load_molar_masses(),
        water_profile_data={"mg_per_l": {"NO3": 62, "NH4": 0, "Mg": 20, "K": 0, "S": "unknown", "P": 0}},
    )
    report = result.nutrient_diagnostics
    ratios = report["nutrient_ratios"]
    rows = report["elements"]
    assert len(ratios) == 7
    assert ratios["nitrogen_potassium"]["target"] == pytest.approx(0.6)
    assert ratios["potassium_magnesium"]["target"] == pytest.approx(5)
    assert ratios["nitrogen_sulfur"]["target"] == pytest.approx(4)
    assert ratios["nitrogen_phosphorus"]["target"] is None
    assert ratios["nitrogen_sulfur"]["final"] is None
    assert ratios["nitrogen_phosphorus"]["final"] is None
    assert ratios["nitrate_ammonium"]["final"] is None
    assert ratios["nitrogen_potassium"]["final"] == pytest.approx(
        rows["N_total"]["final_mg_per_l"] / rows["K"]["final_mg_per_l"]
    )
    assert ratios["potassium_magnesium"]["final"] == pytest.approx(rows["K"]["final_mg_per_l"] / 20)


@pytest.mark.parametrize("side", ["minimum", "maximum"])
def test_nutrient_bounds_reject_unrepresentable_integer(side):
    from horticalc.nutrient_diagnostics import normalize_nutrient_bounds

    with pytest.raises(ValueError, match="Nutrient bounds must be finite and nonnegative for K"):
        normalize_nutrient_bounds({"K": {side: 10**400}})
