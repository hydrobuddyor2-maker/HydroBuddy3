import pytest

from horticalc.data_io import Fertilizer, load_molar_masses
from horticalc.solver import solve_recipe_data


def test_cost_minimization_respects_final_bounds_and_fixed_doses():
    fertilizers = {
        name: Fertilizer(name=name, liquid=False, weight_factor=1, comp={"K2O": 1}) for name in ("cheap", "expensive")
    }
    result = solve_recipe_data(
        {
            "liters": 1000,
            "targets": {"K": 100},
            "nutrient_bounds_mg_per_l": {"K": {"minimum": 100, "maximum": 100}},
            "fertilizers_allowed": list(fertilizers),
            "fixed_grams": {"expensive": 10},
            "fertilizer_prices_per_kg": {"cheap": 1, "expensive": 10},
        },
        ferts=fertilizers,
        mm=load_molar_masses(),
        water_profile_data={"mg_per_l": {"K": 1}},
    )
    economics = result.nutrient_diagnostics["economics"]
    assert economics["status"] == "cost_optimized"
    assert result.achieved_elements_mg_l["K"] == pytest.approx(100)
    assert {item["name"]: item["grams"] for item in result.fertilizers}["expensive"] == 10
    assert result.nutrient_diagnostics["feasibility"]["application_status"] == "verified_targets"


def test_economics_rejects_missing_price():
    fertilizers = {"K": Fertilizer(name="K", liquid=False, weight_factor=1, comp={"K2O": 1})}
    with pytest.raises(ValueError, match="price per kg"):
        solve_recipe_data(
            {"liters": 1000, "targets": {"K": 100}, "fertilizers_allowed": ["K"], "fertilizer_prices_per_kg": {}},
            ferts=fertilizers,
            mm=load_molar_masses(),
        )


@pytest.mark.parametrize("model", ["nnls_tuning", "relative_minimax"])
def test_price_per_kg_counts_liquid_mass_from_density(model: str) -> None:
    fertilizer = Fertilizer(name="Liquid potassium", liquid=True, weight_factor=1.5, comp={"K2O": 0.2})
    result = solve_recipe_data(
        {
            "liters": 100,
            "targets": {"K": 1},
            "fertilizers_allowed": [fertilizer.name],
            "fixed_grams": {fertilizer.name: 10},
            "fertilizer_prices_per_kg": {fertilizer.name: 50},
            "solver_config": {"solver_model": model},
        },
        ferts={fertilizer.name: fertilizer},
        mm=load_molar_masses(),
        water_profile_data={"mg_per_l": {"K": 0}},
    )

    assert result.fertilizers == [{"name": fertilizer.name, "grams": 10}]
    economics = result.nutrient_diagnostics["economics"]
    assert economics["total_cost"] == pytest.approx(0.75)
    assert economics["cost_per_m3"] == pytest.approx(7.5)
    if model == "relative_minimax":
        assert economics["status"] == "no_variable_doses"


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
def test_stock_caps_use_mass_and_never_allocate_zero_stock(config) -> None:
    materials = {
        "Liquid": Fertilizer(name="Liquid", liquid=True, weight_factor=1.5, comp={"K2O": 0.4}),
        "Empty": Fertilizer(name="Empty", liquid=False, weight_factor=1, comp={"K2O": 0.4}),
    }
    recipe = {
        "liters": 1000,
        "targets": {"K": 100},
        "fertilizers_allowed": list(materials),
        "fertilizer_stock_kg": {"Liquid": 0.015, "Empty": 0},
        "solver_config": config,
    }
    inputs = {"ferts": materials, "mm": load_molar_masses(), "water_profile_data": {"mg_per_l": {"K": 0}}}
    result = solve_recipe_data(recipe, **inputs)
    assert [dose["name"] for dose in result.fertilizers] == ["Liquid"]
    # Lexicographic stages can leave a small amount of slack; exceeding stock is forbidden.
    assert 9.9999 <= result.fertilizers[0]["grams"] <= 10
    assert result.nutrient_diagnostics["feasibility"]["application_status"] == "draft_only"
    with pytest.raises(ValueError, match="Fixed dose exceeds declared stock"):
        solve_recipe_data({**recipe, "fixed_grams": {"Liquid": 11}}, **inputs)


def test_relative_minimax_optimizes_price_after_nutrient_priorities():
    materials = {
        "Concentrated": Fertilizer(name="Concentrated", liquid=False, weight_factor=1, comp={"K2O": 0.5}),
        "Dilute": Fertilizer(name="Dilute", liquid=True, weight_factor=1.5, comp={"K2O": 0.2}),
    }
    recipe = {
        "liters": 1000,
        "targets": {"K": 100},
        "fertilizers_allowed": list(materials),
        "nutrient_bounds_mg_per_l": {"K": {"minimum": 100, "maximum": 100}},
        "solver_config": {"solver_model": "relative_minimax"},
    }
    inputs = {"ferts": materials, "mm": load_molar_masses(), "water_profile_data": {"mg_per_l": {"K": 10}}}
    baseline = solve_recipe_data(recipe, **inputs)
    prices = {"Concentrated": 20, "Dilute": 1}
    optimized = solve_recipe_data({**recipe, "fertilizer_prices_per_kg": prices}, **inputs)
    assert baseline.achieved_elements_mg_l["K"] == pytest.approx(100)
    assert optimized.achieved_elements_mg_l["K"] == pytest.approx(100)
    assert optimized.nutrient_diagnostics["feasibility"]["application_status"] == "verified_targets"
    assert optimized.nutrient_diagnostics["economics"]["status"] == "cost_optimized"
    assert {d["name"] for d in baseline.fertilizers} == {"Concentrated"}
    assert {d["name"] for d in optimized.fertilizers} == {"Dilute"}
    cost = sum(
        d["grams"] * materials[d["name"]].weight_factor * prices[d["name"]] / 1000 for d in optimized.fertilizers
    )
    assert optimized.nutrient_diagnostics["economics"]["total_cost"] == pytest.approx(cost)
    assert cost < baseline.fertilizers[0]["grams"] * prices["Concentrated"] / 1000
    limited = solve_recipe_data(
        {**recipe, "fertilizer_prices_per_kg": prices, "fertilizer_stock_kg": {"Dilute": 0.05}}, **inputs
    )
    doses = {d["name"]: d["grams"] for d in limited.fertilizers}
    assert doses["Dilute"] <= 50 / 1.5
    assert doses["Concentrated"] > 0
    assert limited.achieved_elements_mg_l["K"] == pytest.approx(100)
    assert limited.nutrient_diagnostics["economics"]["cost_per_m3"] > cost


def test_relative_minimax_zero_prices_retain_mass_tie_break():
    materials = {
        name: Fertilizer(name=name, liquid=False, weight_factor=1, comp={"K2O": grade})
        for name, grade in (("Rich", 0.5), ("Lean", 0.2))
    }
    recipe = {
        "liters": 1000,
        "targets": {"K": 100},
        "fertilizers_allowed": list(materials),
        "solver_config": {"solver_model": "relative_minimax"},
    }
    inputs = {"ferts": materials, "mm": load_molar_masses(), "water_profile_data": {"mg_per_l": {"K": 0}}}
    baseline = solve_recipe_data(recipe, **inputs)
    priced = solve_recipe_data({**recipe, "fertilizer_prices_per_kg": {"Rich": 0, "Lean": 0}}, **inputs)
    assert priced.fertilizers == baseline.fertilizers
    assert priced.nutrient_diagnostics["economics"]["total_cost"] == 0
