"""Priority 3: independent analytical source accounting, not pH dosing."""

import pytest

from horticalc.core import compute_solution
from horticalc.data_io import load_fertilizers, load_molar_masses
from tests.test_agrinest_yara_soil import FERTILIZERS, PROFILE, WATER

ACID = "Phosphorsäure 15%"
MKP = "Haifa Monokaliumphosphat MKP"


def test_source_evidence_mass_and_adjuster_are_disjoint(api_client):
    response = api_client.post(
        "/calculate",
        json={
            "liters": 1000,
            "water_mg_l": {"K": 120, "NH4": "Trace", "Mn": "<0.01", "B": 0},
            "ro_mg_per_l": {"K": 4, "NH4": 0, "Mn": 0, "B": 0},
            "osmosis_percent": 65,
            "fertilizers": [{"name": ACID, "grams": 10}, {"name": MKP, "grams": 20}],
            "ph_adjuster_names": [ACID],
        },
    )
    assert response.status_code == 200, response.text
    result = response.json()
    balance = result["contribution_balance"]
    mm = load_molar_masses()
    acid = load_fertilizers()[ACID]
    acid_p = 10 * acid.weight_factor * acid.comp["P2O5"] * 2 * mm["P"] / mm["P2O5"]
    assert balance["water_sources"]["well"]["input_evidence"]["NH4"]["status"] == "trace"
    assert balance["water_sources"]["well"]["input_evidence"]["Mn"]["value"] == "<0.01"
    assert balance["water_sources"]["ro"]["input_evidence"]["Mn"]["status"] == "explicit_zero"
    assert balance["water_sources"]["well"]["known_contribution_mg"]["K"] == pytest.approx(42000)
    assert balance["water_sources"]["ro"]["known_contribution_mg"]["K"] == pytest.approx(2600)
    assert balance["material_sources"][ACID]["role"] == "ph_adjuster"
    assert balance["material_sources"][ACID]["dose_unit"] == "mL"
    assert balance["material_sources"][ACID]["contribution_mg"]["P"] == pytest.approx(acid_p * 1000)
    row = balance["elements"]["P"]
    assert row["ph_adjuster_contribution_mg_per_l"] == pytest.approx(acid_p)
    assert row["fertilizer_contribution_mg_per_l"] == pytest.approx(
        result["fertilizer_elements_mg_per_l"]["P"] - acid_p
    )
    assert row["known_sum_mg_per_l"] == pytest.approx(result["elements_mg_per_l"]["P"])
    assert balance["balanced"]


def test_fixed_adjuster_counts_once_in_solver(api_client):
    body = {
        "liters": 1000,
        "water_profile": {"mg_per_l": {"P": 0}},
        "targets": {"P": 16},
        "fertilizers_allowed": [ACID, MKP],
        "fixed_grams": {ACID: 10},
        "ph_adjuster_names": [ACID],
    }
    response = api_client.post("/solve", json=body)
    assert response.status_code == 200, response.text
    balance = response.json()["nutrient_diagnostics"]["contribution_balance"]
    assert balance["material_sources"][ACID]["dose"] == 10
    p = balance["elements"]["P"]
    assert p["ph_adjuster_contribution_mg_per_l"] > 0
    assert p["fertilizer_contribution_mg_per_l"] + p["ph_adjuster_contribution_mg_per_l"] == pytest.approx(16)
    assert balance["balanced"]
    body["fixed_grams"] = {}
    assert api_client.post("/solve", json=body).status_code == 400


def test_independent_reconstruction_detects_corrupted_aggregate():
    result = compute_solution(
        {"liters": 1000, "fertilizers": [{"name": MKP, "grams": 20}]},
        load_fertilizers(),
        load_molar_masses(),
        {"P": 0},
    )
    expected = result.fertilizer_elements_mg_l["P"]
    result.material_forms_mg_l[MKP]["P2O5"] = 0
    assert result.fertilizer_contributions()[MKP]["P"] == pytest.approx(expected)
    result.fertilizer_elements_mg_l["P"] += 1
    assert not result.contribution_balance()["balanced"]


def test_lab_21666_without_ro_retains_unavoidable_excess(api_client):
    targets = api_client.get("/nutrient-solutions/" + PROFILE).json()["targets_mg_per_l"]
    response = api_client.post(
        "/solve",
        json={
            "liters": 1000,
            "targets": targets,
            "water_profile": {"mg_per_l": {**WATER, "NH4": "Trace", "Mn": "<0.01"}, "osmosis_percent": 0},
            "fertilizers_allowed": FERTILIZERS
            + ["MnSO₄·H₂O", "ZnSO₄·7H₂O", "CuSO₄·5H₂O", "H₃BO₃", "Yara Tera KRISTA MAP"],
            "solver_config": {"balanced_nutrients": True},
        },
    )
    assert response.status_code == 200, response.text
    diagnostics = response.json()["nutrient_diagnostics"]
    assert diagnostics["elements"]["S"]["water_excess_mg_per_l"] == pytest.approx(9.724094496713597)
    assert diagnostics["elements"]["B"]["water_excess_mg_per_l"] == pytest.approx(0.492)
    balance = diagnostics["contribution_balance"]
    assert balance["water_sources"]["ro"]["data_status"]["B"] == "not_used"
    assert balance["water_sources"]["well"]["input_evidence"]["CO3"]["status"] == "explicit_zero"
    assert balance["elements"]["N_NH4"]["verified_sum_mg_per_l"] is None
    assert balance["balanced"]


def test_flahax_water_fixture_on_explicit_one_kg_per_litre_basis(api_client):
    mm = load_molar_masses()
    molal = {"K": 0.0001, "Ca": 0.0004, "Mg": 0.00015, "NO3": 0.0002, "P": 0.00002, "SO4": 0.0001}
    water = {key: value * mm[key] * 1000 for key, value in molal.items()}
    response = api_client.post(
        "/calculate",
        json={"liters": 10, "water_mg_l": water, "ro_mg_per_l": dict.fromkeys(water, 0), "osmosis_percent": 20},
    )
    assert response.status_code == 200, response.text
    rows = response.json()["contribution_balance"]["elements"]
    for key, value in molal.items():
        output, atomic = {"NO3": ("N_NO3", "N"), "SO4": ("S", "S")}.get(key, (key, key))
        expected_mg_l = value * 8 / 10 * 1000 * mm[atomic]
        assert rows[output]["verified_sum_mg_per_l"] == pytest.approx(expected_mg_l)
        assert rows[output]["known_sum_mg"] == pytest.approx(expected_mg_l * 10)


def test_declared_adjuster_survives_stock_reconstruction(api_client):
    recipe = {
        "liters": 1000,
        "water_mg_l": {"P": 0},
        "fertilizers": [{"name": ACID, "grams": 10}, {"name": MKP, "grams": 20}],
        "ph_adjuster_names": [ACID],
    }
    direct = api_client.post("/calculate", json=recipe)
    stock = api_client.post(
        "/stock-solutions/plan", json={"recipe": recipe, "settings": {"schema_version": 2, "mode": "direct"}}
    )
    assert stock.status_code == 200, stock.text
    assert direct.status_code == 200, direct.text
    before = direct.json()["contribution_balance"]["elements"]["P"]
    after = stock.json()["final_solution"]["contribution_balance"]["elements"]["P"]
    assert after["ph_adjuster_contribution_mg_per_l"] == pytest.approx(before["ph_adjuster_contribution_mg_per_l"])
    assert after["known_sum_mg"] == pytest.approx(before["known_sum_mg"])


def test_adjuster_role_roundtrips_solver_profile(api_client):
    response = api_client.post(
        "/nutrient-solutions",
        json={
            "name": "Priority 3 role roundtrip",
            "targets_mg_per_l": {"P": 16},
            "fertilizers_allowed": [ACID, MKP],
            "fixed_grams": {ACID: 10},
            "ph_adjuster_names": [ACID],
        },
    )
    assert response.status_code == 200, response.text
    filename = response.json()["filename"]
    loaded = api_client.get("/nutrient-solutions/" + filename)
    assert loaded.status_code == 200, loaded.text
    assert loaded.json()["ph_adjuster_names"] == [ACID]
    invalid = api_client.post(
        "/nutrient-solutions",
        json={
            "name": "Priority 3 invalid role",
            "fertilizers_allowed": [ACID, MKP],
            "fixed_grams": {ACID: 10},
            "ph_adjuster_names": [MKP],
        },
    )
    assert invalid.status_code == 400
