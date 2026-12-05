import pytest


def test_recipe_linked_stock_and_complete_mix_use_delivered_inventory(api_client):
    temperatures = {
        "temperature_min_c": 15,
        "temperature_c": 25,
        "temperature_max_c": 40,
        "chemistry_evidence": {
            "solvent_kg_per_l": 1,
            "inorganic_carbon_mmol_per_l": 0,
            "residual_charge_eq_per_kg_water": 0,
        },
    }
    name = "KNO₃"
    response = api_client.post(
        "/stock-solutions/plan",
        json={
            "recipe": {
                "liters": 1000,
                "fertilizers": [{"name": name, "grams": 10}],
                "water_mg_l": {},
                "osmosis_percent": 100,
            },
            "settings": {
                "mode": "ab",
                "temperature_policy": "research_range",
                "tanks": {"A": {"liters": 10, "factor": 100, **temperatures}, "B": {"liters": 10}},
                "assignments": {name: "A"},
                "carrier_temperature": temperatures,
                "final_temperature": {"temperature_min_c": 15, "temperature_c": 25, "temperature_max_c": 40},
            },
        },
    )
    assert response.status_code == 200, response.text
    plan = response.json()
    linked = plan["precipitation_chemistry"]["recipe_linked"]
    tank, final = linked["tanks"]["A"], linked["fully_mixed_final"]
    assert tank["known_elements_mg_per_l"]["K"] == pytest.approx(100 * final["known_elements_mg_per_l"]["K"])
    assert linked["complete_mix"]["stream_solvent_kg"] == pytest.approx({"carrier": 990, "A": 10})
    assert linked["complete_mix"]["derived_evidence"]["solvent_kg_per_l"] == pytest.approx(1)
    assert max(map(abs, linked["complete_mix"]["known_component_balance_residuals_mg_per_l"].values())) < 1e-8
    for inventory in (tank, final, linked["carrier"]):
        assert [sample["temperature_c"] for sample in inventory["samples"]] == [15, 20, 25, 30, 35, 40]
        assert all(sample["status"] == "screened" for sample in inventory["samples"])
        assert not inventory["physical_approval"]


def test_current_measured_ph_is_not_reused_at_other_temperatures(api_client):
    response = api_client.post(
        "/stock-solutions/plan",
        json={
            "recipe": {"liters": 1000, "water_mg_l": {}, "osmosis_percent": 100},
            "settings": {
                "mode": "direct",
                "temperature_policy": "research_range",
                "final_temperature": {
                    "temperature_min_c": 15,
                    "temperature_c": 25,
                    "temperature_max_c": 40,
                    "chemistry_evidence": {
                        "solvent_kg_per_l": 1,
                        "inorganic_carbon_mmol_per_l": 0,
                        "measured_ph": 6.5,
                    },
                },
            },
        },
    )
    assert response.status_code == 200, response.text
    report = response.json()["precipitation_chemistry"]["recipe_linked"]["fully_mixed_final"]
    samples = {row["temperature_c"]: row for row in report["samples"]}
    assert samples[25]["ph"] == 6.5
    assert samples[15]["status"] == samples[40]["status"] == "insufficient_evidence"
    assert report["status"] == "incomplete"
