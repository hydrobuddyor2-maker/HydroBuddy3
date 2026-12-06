"""Reference FlahaX measured-water tests and operational source-water integration."""

import pytest

from horticalc.measured_water import balance_water_analysis, total_alkalinity
from horticalc.solution_equilibrium import calculate_equilibrium_ph, solve

# Shomar et al. 2024, Groundwater, DOI 10.1111/gwat.13411, station 104.
STATION = {
    "Na+": 680 / 22.98977e3,
    "K+": 44.2 / 39.0983e3,
    "Ca+2": 244 / 40.078e3,
    "Mg+2": 100.8 / 24.305e3,
    "Cl-": 1280.4 / 35.45e3,
    "SO4-2": 723.3 / 96.06e3,
    "NO3-": 15.38 / 62.004e3,
    "CO3-2": 38.75 / 12.011e3,
}


def test_reference_measured_water_balance_preserves_all_ions():
    result = balance_water_analysis(STATION, measured_ph=7.8)
    assert result["imbalance_percent"] == pytest.approx(-3.52, abs=0.01)
    assert result["analytical_totals_mol_per_kg_water"] == STATION
    assert result["model_totals_mol_per_kg_water"] == STATION
    assert result["balance_adjustment_molal"] == 0
    state = calculate_equilibrium_ph(STATION, phases=[], residual_charge=result["residual_charge_eq"])
    assert state.ph == pytest.approx(7.8, abs=1e-6)
    alkalinity = total_alkalinity(solve(STATION, 7.8))
    inferred = balance_water_analysis(
        {key: value for key, value in STATION.items() if key != "CO3-2"},
        measured_ph=7.8,
        alkalinity_eq_per_kg=alkalinity,
    )
    assert inferred["inorganic_carbon_molal"] == pytest.approx(STATION["CO3-2"], rel=1e-9)
    assert inferred["model_totals_mol_per_kg_water"]["Cl-"] == STATION["Cl-"]


@pytest.mark.parametrize("mode", ["direct", "ab", "multi"])
def test_routine_lab_water_automatically_supplies_final_chemistry(api_client, mode):
    water = {"Ca": 30, "Mg": 14.4, "Na": 57.5, "Cl": 46.2, "SO4": 125, "NO3": 17.27, "K": 2.3}
    response = api_client.post(
        "/stock-solutions/plan",
        json={
            "recipe": {"liters": 1000, "fertilizers": [{"name": "KNO₃", "grams": 10}], "water_mg_l": water},
            "settings": {
                "mode": mode,
                "tanks": {"A": {"liters": 10, "factor": 100}, "B": {"liters": 10}},
                "assignments": {"KNO₃": "A"},
                "carrier_temperature": {
                    "temperature_c": 25,
                    "chemistry_evidence": {"measured_ph": 6, "alkalinity_mg_l_as_caco3": 60},
                },
            },
        },
    )
    assert response.status_code == 200, response.text
    plan = response.json()
    linked = plan["precipitation_chemistry"]["recipe_linked"]
    balanced = linked["carrier"]["source_water_balance"]
    assert balanced["status"] == "calculated", balanced
    assert balanced["balance_adjustment_molal"] == 0
    assert balanced["inorganic_carbon_molal"] > 0
    assert balanced["unknown_water_components"]
    assert linked["carrier"]["samples"][0]["ph"] == 6
    final = linked["fully_mixed_final"]["samples"][0]
    assert final["status"] == "screened", final
    assert final["ph_basis"] == "closed_carbon_charge_balance"
    assert final["model_limitations"]
    assert not linked["physical_approval"]
    assert plan["settings"]["source_water"]["mg_per_l"] == water


def test_partial_blend_retains_the_known_contribution(api_client):
    response = api_client.post(
        "/stock-solutions/plan",
        json={
            "recipe": {
                "liters": 1000,
                "water_mg_l": {"Ca": 30, "CaCO3": 100},
                "ro_mg_per_l": {"Mg": 0, "CaCO3": 0},
                "osmosis_percent": 50,
            },
            "settings": {
                "mode": "direct",
                "carrier_temperature": {"temperature_c": 25, "chemistry_evidence": {"measured_ph": 7.5}},
            },
        },
    )
    assert response.status_code == 200, response.text
    plan = response.json()
    carrier = plan["precipitation_chemistry"]["recipe_linked"]["carrier"]
    water = carrier["source_water_balance"]
    assert water["status"] == "calculated", water
    assert "Ca" in water["unknown_water_components"]
    assert water["analytical_totals_mol_per_kg_water"]["Ca+2"] == pytest.approx(15 / 40078)
    assert carrier["known_elements_mg_per_l"]["Ca"] == pytest.approx(15)
    assert water["alkalinity_eq_per_kg_water"] == pytest.approx(50 / (500 * 100.0869), rel=1e-4)


def test_conflicting_source_charge_prevents_automatic_propagation(api_client):
    response = api_client.post(
        "/stock-solutions/plan",
        json={
            "recipe": {"liters": 1000, "water_mg_l": {"Ca": 30}},
            "settings": {
                "mode": "direct",
                "carrier_temperature": {
                    "temperature_c": 25,
                    "chemistry_evidence": {
                        "measured_ph": 7,
                        "alkalinity_mg_l_as_caco3": 100,
                        "residual_charge_eq_per_kg_water": 0.01,
                    },
                },
            },
        },
    )
    assert response.status_code == 200, response.text
    linked = response.json()["precipitation_chemistry"]["recipe_linked"]
    balance = linked["carrier"]["source_water_balance"]
    assert balance["status"] == "inconsistent_source_evidence"
    assert "derived_evidence" not in balance
    assert "source_water_estimate" not in linked["complete_mix"]


@pytest.mark.parametrize("temperature", [None, 20])
@pytest.mark.parametrize("mode", ["direct", "ab", "multi"])
def test_source_water_ph_without_matching_temperature_cannot_supply_final_chemistry(api_client, mode, temperature):
    state = {"chemistry_evidence": {"measured_ph": 6, "alkalinity_mg_l_as_caco3": 60}}
    if temperature is not None:
        state["temperature_c"] = temperature
    response = api_client.post(
        "/stock-solutions/plan",
        json={
            "recipe": {
                "liters": 1000,
                "fertilizers": [{"name": "KNO₃", "grams": 10}],
                "water_mg_l": {"Ca": 30, "Mg": 14.4, "Na": 57.5, "Cl": 46.2, "SO4": 125, "NO3": 17.27, "K": 2.3},
            },
            "settings": {
                "mode": mode,
                "temperature_policy": "fixed_25",
                "tanks": {"A": {"liters": 10, "factor": 100}, "B": {"liters": 10}},
                "assignments": {"KNO₃": "A"},
                "carrier_temperature": state,
            },
        },
    )
    assert response.status_code == 200, response.text
    plan = response.json()
    saved = plan["settings"]["carrier_temperature"]
    assert saved.get("temperature_c") == temperature
    assert saved["chemistry_evidence"]["measured_ph"] == 6
    linked = plan["precipitation_chemistry"]["recipe_linked"]
    balance = linked["carrier"]["source_water_balance"]
    assert balance["status"] == "insufficient_evidence"
    assert "measured_source_ph" in balance["missing"]
    assert "derived_evidence" not in balance
    assert "source_water_estimate" not in linked["complete_mix"]
    assert linked["carrier"]["samples"][0]["status"] == "insufficient_evidence"
    assert linked["fully_mixed_final"]["samples"][0]["status"] == "insufficient_evidence"
    assert not linked["physical_approval"]


def test_research_range_uses_source_ph_at_its_declared_temperature(api_client):
    response = api_client.post(
        "/stock-solutions/plan",
        json={
            "recipe": {"liters": 1000, "fertilizers": [], "water_mg_l": {}, "osmosis_percent": 100},
            "settings": {
                "mode": "direct",
                "temperature_policy": "research_range",
                "carrier_temperature": {
                    "temperature_c": 20,
                    "chemistry_evidence": {"measured_ph": 7, "inorganic_carbon_mmol_per_l": 0},
                },
                "final_temperature": {"temperature_c": 20},
            },
        },
    )
    assert response.status_code == 200, response.text
    linked = response.json()["precipitation_chemistry"]["recipe_linked"]
    balance = linked["carrier"]["source_water_balance"]
    assert balance["status"] == "calculated", balance
    assert balance["temperature_c"] == 20
    assert balance["measured_ph"] == 7
    assert balance["derived_evidence"]["inorganic_carbon_mmol_per_l"] == 0
    assert linked["carrier"]["samples"][0]["ph"] == 7
    assert not linked["physical_approval"]
