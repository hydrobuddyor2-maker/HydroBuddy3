import pytest

from horticalc.core import compute_solution
from horticalc.data_io import load_molar_masses
from horticalc.solution_chemistry import source_water_chemistry
from horticalc.solution_equilibrium import DeliveryError, assess_solution, calculate_equilibrium_ph, number, solve


def test_closed_carbon_calcite_against_flahax_phreeqc_fixture():
    # Dissolved Ca and total inorganic carbon from FlahaX PHREEQC Example 3.
    result = assess_solution({"Ca+2": 0.001656, "CO3-2": 0.003636191}, temperature_c=25)
    assert result["ph"] == pytest.approx(7.306, abs=0.02)
    assert result["charge_balance_eq_per_kg_water"] == pytest.approx(0, abs=1e-10)
    assert result["phases"]["Calcite"]["saturation_index"] == pytest.approx(0, abs=0.08)
    assert result["numerical_diagnostics"]["maximum_relative_balance"] < 1e-8


def test_gypsum_screen_against_flahax_phreeqc_fixture():
    # Dissolved post-equilibration PHREEQC row is inside the Davies range.
    totals = {"Ca+2": 0.01694771622048, "SO4-2": 0.01694771622048, "Na+": 0.01000598249379, "Cl-": 0.01000831809438}
    result = assess_solution(totals, temperature_c=25, measured_ph=5.888072863423)
    assert result["ph"] == pytest.approx(5.888072863423)
    assert result["phases"]["Gypsum"]["saturation_index"] == pytest.approx(0, abs=0.25)

    supersaturated = assess_solution({"Ca+2": 0.02, "SO4-2": 0.02}, temperature_c=25, measured_ph=7)
    assert supersaturated["phases"]["Gypsum"]["status"] == "supersaturated"


def test_calculator_requires_measured_water_evidence_and_does_not_guess_ph(api_client):
    settings = {"temperature_c": 25, "solvent_kg_per_l": 1, "inorganic_carbon_mmol_per_l": 0}
    missing = api_client.post("/calculate", json={"water_mg_l": {}, "solution_chemistry": settings})
    assert missing.status_code == 200
    assert missing.json()["solution_chemistry"]["status"] == "insufficient_evidence"
    pure = api_client.post(
        "/calculate", json={"water_mg_l": {}, "osmosis_percent": 100, "solution_chemistry": settings}
    )
    assert pure.status_code == 200, pure.text
    assert pure.json()["solution_chemistry"]["ph"] == pytest.approx(6.9985, abs=1e-6)


def test_solver_screens_the_emitted_recipe_and_reports_temperature_limit(api_client):
    recipe = {
        "liters": 1000,
        "water_profile": {"mg_per_l": {}, "osmosis_percent": 100},
        "targets": {"K": 100},
        "fertilizers_allowed": ["Kaliumnitrat Multi-K RECI 13,5 - 0 - 46,5"],
        "solution_chemistry": {
            "temperature_c": 25,
            "solvent_kg_per_l": 1,
            "inorganic_carbon_mmol_per_l": 0,
            "measured_final_ph": 6.5,
        },
    }
    response = api_client.post("/solve", json=recipe)
    assert response.status_code == 200, response.text
    result = response.json()["nutrient_diagnostics"]["solution_chemistry"]
    assert result["status"] == "screened"
    assert result["ph_basis"] == "measured_final_solution"
    assert result["species_mol_per_kg_water"]["K+"] > 0
    recipe["solution_chemistry"]["temperature_c"] = 20
    supported = api_client.post("/solve", json=recipe)
    assert supported.status_code == 200, supported.text
    screen = supported.json()["nutrient_diagnostics"]["solution_chemistry"]
    assert screen["status"] == "screened"
    assert screen["model_domain"]["temperature_c"] == 20
    recipe["solution_chemistry"]["temperature_c"] = 46
    other = api_client.post("/solve", json=recipe)
    assert other.status_code == 200
    assert other.json()["nutrient_diagnostics"]["solution_chemistry"]["reason"] == "temperature_out_of_range"


def test_equilibrium_solids_keep_original_screen_and_close_gypsum_balance():
    totals = {"Ca+2": 0.023, "SO4-2": 0.023}
    report = assess_solution(totals, temperature_c=25, measured_ph=7, allocate_solids=True)
    assert report["phases"]["Gypsum"]["status"] == "supersaturated"
    equilibrium = report["solid_equilibrium"]
    assert equilibrium["status"] == "computed"
    solid = equilibrium["solid_mol_per_kg_water"]["Gypsum"]
    assert solid > 0
    assert equilibrium["post_equilibrium_saturation_indices"]["Gypsum"] == pytest.approx(0, abs=1e-8)
    for component in totals:
        assert equilibrium["dissolved_components_mol_per_kg_water"][component] + solid == pytest.approx(
            totals[component]
        )
        assert abs(equilibrium["component_balance_residuals_mol_per_kg_water"][component]) < 1e-9


def test_calculate_exposes_opt_in_solid_equilibrium(api_client):
    r = api_client.post(
        "/calculate",
        json={
            "water_mg_l": {},
            "osmosis_percent": 100,
            "solution_chemistry": {
                "temperature_c": 25,
                "solvent_kg_per_l": 1,
                "inorganic_carbon_mmol_per_l": 0,
                "allocate_solids": True,
            },
        },
    )
    assert r.status_code == 200, r.text
    assert r.json()["solution_chemistry"]["solid_equilibrium"]["status"] == "computed"


@pytest.mark.parametrize(
    "invalid",
    [
        {"solvent_kg_per_l": 0},
        {"solvent_kg_per_l": False},
        {"measured_ph": "7"},
        {"inorganic_carbon_mmol_per_l": False},
        {"alkalinity_mg_l_as_caco3": -1},
        {"residual_charge_eq_per_kg_water": float("nan")},
    ],
)
def test_source_water_rejects_invalid_explicit_evidence(invalid):
    mm = load_molar_masses()
    calculation = compute_solution({}, {}, mm, {}, osmosis_percent=100)
    report = source_water_chemistry(calculation, mm, {"measured_ph": 7, **invalid})
    assert report["status"] == "not_screened"
    assert report["reason"] in {"invalid_value", "out_of_range"}


def test_source_water_estimates_solvent_only_when_missing():
    mm = load_molar_masses()
    calculation = compute_solution({}, {}, mm, {}, osmosis_percent=100)
    evidence = {"measured_ph": 7, "inorganic_carbon_mmol_per_l": 0}
    estimated = source_water_chemistry(calculation, mm, evidence)
    explicit = source_water_chemistry(calculation, mm, {**evidence, "solvent_kg_per_l": 1})
    assert estimated["status"] == explicit["status"] == "calculated"
    assert estimated["solvent_basis"] == "estimated_1_kg_per_l"
    assert explicit["solvent_basis"] == "supplied"
    assert estimated["derived_evidence"] == explicit["derived_evidence"]


@pytest.mark.parametrize("value", [10**400, -(10**400)])
def test_equilibrium_numeric_validation_rejects_unrepresentable_integers(value):
    with pytest.raises(DeliveryError) as error:
        number(value, "test", minimum=None)
    assert error.value.code == "invalid_value"


def test_equilibrium_rejects_unrepresentable_analytical_total_on_both_ph_paths():
    totals = {"CO3-2": 0, "K+": 10**400}
    with pytest.raises(DeliveryError) as fixed:
        solve(totals, 7)
    assert fixed.value.code == "invalid_totals"
    with pytest.raises(DeliveryError) as calculated:
        calculate_equilibrium_ph(totals, phases=())
    assert calculated.value.code == "invalid_totals"


def test_equilibrium_rejects_unrepresentable_residual_charge():
    with pytest.raises(DeliveryError) as error:
        calculate_equilibrium_ph({"CO3-2": 0}, phases=(), residual_charge=10**400)
    assert error.value.code == "invalid_value"
