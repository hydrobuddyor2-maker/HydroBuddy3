import pytest


@pytest.mark.parametrize("mode", ["direct", "ab", "multi"])
def test_operational_temperature_fixed_without_treating_old_ph_as_measured_at_25(api_client, mode):
    evidence = {
        "temperature_min_c": 10,
        "temperature_c": 20,
        "temperature_max_c": 40,
        "chemistry_evidence": {
            "solvent_kg_per_l": 1,
            "inorganic_carbon_mmol_per_l": 0,
            "measured_ph": 6.5,
        },
    }
    settings = {
        "mode": mode,
        "tanks": {"A": {"liters": 10, "factor": 100, **evidence}, "B": {"liters": 10}},
        "assignments": {"KNO₃": "A"},
        "carrier_temperature": evidence,
        "final_temperature": evidence,
    }
    response = api_client.post(
        "/stock-solutions/plan",
        json={
            "recipe": {
                "liters": 1000,
                "fertilizers": [{"name": "KNO₃", "grams": 10}],
                "osmosis_percent": 100,
                "water_mg_l": {},
            },
            "settings": settings,
        },
    )
    assert response.status_code == 200, response.text
    plan = response.json()
    assert plan["delivery"]["preparation_temperature_c"] == 25
    assert plan["delivery"]["temperature_is_assumed"]
    assert plan["settings"]["final_temperature"]["temperature_c"] == 20
    linked = plan["precipitation_chemistry"]["recipe_linked"]
    for state in (linked["carrier"], linked["fully_mixed_final"], *linked["tanks"].values()):
        assert state["temperature_c"] == 25
        assert state["temperature_min_c"] is None
        assert state["temperature_max_c"] is None
        assert len(state["samples"]) == 1
        assert state["samples"][0]["status"] == "insufficient_evidence"
    for tank in plan["tanks"]:
        assert tank["ingredients"][0]["solubility"]["temperature_c"] == 25
        assert "temperature_range" not in tank["ingredients"][0]["solubility"]


def test_fixed_temperature_exports_with_over_reference_warning(api_client):
    response = api_client.post(
        "/stock-solutions/plan",
        json={
            "recipe": {"liters": 1000, "fertilizers": [{"name": "KNO₃", "grams": 10000}]},
            "settings": {
                "mode": "ab",
                "tanks": {"A": {"liters": 10, "factor": 100}, "B": {"liters": 10}},
                "assignments": {"KNO₃": "A"},
            },
        },
    )
    assert response.status_code == 200, response.text
    plan = response.json()
    # AGR-016: copying an arithmetic plan is not approval of its solubility.
    assert plan["exportable"]
    assert plan["ingredients"][0]["reconstructed_batch_amount"] == pytest.approx(10000)
    assert any(
        item["code"] == "solubility_exceeds_screen" and item["tank"] == "A" and item["severity"] == "review"
        for item in plan["findings"]
    )
    assert plan["delivery"]["mixed_stock_solubility"] == "not_verified"
    assert plan["ingredients"][0]["solubility"]["status"] == "above_reference"
    assert plan["ingredients"][0]["solubility"]["temperature_c"] == 25


@pytest.mark.parametrize("temperature", [None, 20, 25])
def test_ph_evidence_is_never_relabelled_as_measured_at_assumed_temperature(api_client, temperature):
    state = {
        "chemistry_evidence": {
            "solvent_kg_per_l": 1,
            "inorganic_carbon_mmol_per_l": 0,
            "measured_ph": 6.5,
        },
    }
    if temperature is not None:
        state["temperature_c"] = temperature
    response = api_client.post(
        "/stock-solutions/plan",
        json={
            "recipe": {"liters": 1000, "water_mg_l": {}, "osmosis_percent": 100},
            "settings": {"mode": "direct", "final_temperature": state},
        },
    )
    assert response.status_code == 200, response.text
    plan = response.json()
    assert plan["delivery"]["manual_ph"]["direct"] == {"measured_ph": 6.5, "temperature_c": temperature}
    sample = plan["precipitation_chemistry"]["recipe_linked"]["fully_mixed_final"]["samples"][0]
    assert sample["temperature_c"] == 25
    if temperature == 25:
        assert sample["ph"] == 6.5
    else:
        assert sample["status"] == "insufficient_evidence"
        assert "residual_charge_eq_per_kg_water" in sample["missing"]
