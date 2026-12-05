import pytest

from horticalc.data_io import Fertilizer, load_molar_masses
from horticalc.solver import solve_recipe_data

CONFIGS = [
    {"solver_model": "nnls_tuning"},
    {"solver_model": "mass_nnls"},
    {"solver_model": "hierarchical"},
    {"solver_model": "relative_minimax"},
    {"balanced_nutrients": True},
]


def solve(config, *, water, bounds, targets=None, stock=None, prices=None, **extra):
    ferts = {
        "Calcium": Fertilizer(name="Calcium", liquid=False, weight_factor=1, comp={"CaO": 0.265}),
        "Potassium": Fertilizer(name="Potassium", liquid=False, weight_factor=1, comp={"K2O": 0.46}),
    }
    recipe = {
        "liters": 1000,
        "targets": targets or {"Ca": 100, "K": 80},
        "fertilizers_allowed": list(ferts),
        "solver_config": config,
        "nutrient_bounds_mg_per_l": bounds,
        **extra,
    }
    if stock is not None:
        recipe["fertilizer_stock_kg"] = stock
    if prices is not None:
        recipe["fertilizer_prices_per_kg"] = prices
    return solve_recipe_data(recipe, ferts=ferts, mm=load_molar_masses(), water_profile_data={"mg_per_l": water})


@pytest.mark.parametrize("config", CONFIGS)
def test_independent_minimum_and_maximum_with_water(config):
    result = solve(config, water={"Ca": 10, "K": 0}, bounds={"Ca": {"maximum": 60}, "K": {"minimum": 90}})
    assert result.achieved_elements_mg_l["Ca"] == pytest.approx(60, abs=1e-3)
    assert result.achieved_elements_mg_l["K"] == pytest.approx(90, abs=1e-3)
    assert result.nutrient_diagnostics["feasibility"]["application_status"] == "draft_only"
    assert result.nutrient_diagnostics["manual_nutrient_limits"]["target_deviations"] == ["Ca", "K"]
    assert result.nutrient_diagnostics["manual_nutrient_limits"]["can_export_with_warning"]
    # The explicit report flag cannot change doses, feasibility or elemental results.
    legacy = solve(
        config,
        water={"Ca": 10, "K": 0},
        bounds={"Ca": {"maximum": 60}, "K": {"minimum": 90}},
        advisory_nutrient_bounds=True,
    )
    assert result.to_dict() == legacy.to_dict()


@pytest.mark.parametrize("config", CONFIGS)
def test_impossible_water_bound_does_not_stop_other_nutrient_fit(config):
    result = solve(
        config, water={"Ca": 70, "K": 0}, bounds={"Ca": {"maximum": 60}}, stock={"Calcium": 1, "Potassium": 1}
    )
    assert result.achieved_elements_mg_l["Ca"] == pytest.approx(70, abs=1e-7)
    assert result.achieved_elements_mg_l["K"] == pytest.approx(80, abs=1e-5)
    assert {item["name"] for item in result.fertilizers} == {"Potassium"}
    assert result.nutrient_diagnostics["constraint_fit"]["status"] == "constraints_infeasible"
    assert result.nutrient_diagnostics["manual_nutrient_limits"]["violations"] == ["Ca"]
    assert result.nutrient_diagnostics["feasibility"]["application_status"] == "draft_only"


@pytest.mark.parametrize("config", CONFIGS)
def test_zero_stock_and_unknown_water_cannot_be_overridden(config):
    result = solve(
        config,
        water={"Ca": "Trace", "K": 0},
        bounds={"Ca": {"minimum": 30}},
        stock={"Calcium": 0, "Potassium": 0},
        advisory_nutrient_bounds=True,
    )
    assert not result.fertilizers
    assert result.nutrient_diagnostics["feasibility"]["application_status"] == "draft_only"
    assert result.nutrient_diagnostics["elements"]["Ca"]["final_mg_per_l"] is None
    assert not result.nutrient_diagnostics["manual_nutrient_limits"]["can_export_with_warning"]


def test_cost_cannot_sacrifice_target_accuracy_inside_wide_declared_limit():
    result = solve(
        {"solver_model": "mass_nnls"},
        water={"Ca": 0, "K": 0},
        bounds={"Ca": {"maximum": 200}},
        prices={"Calcium": 1, "Potassium": 1},
    )
    assert result.achieved_elements_mg_l["Ca"] >= 99.8 - 1e-7
    assert result.nutrient_diagnostics["feasibility"]["application_status"] == "verified_targets"
