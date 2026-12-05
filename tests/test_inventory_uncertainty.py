import pytest


def test_inventory_bounds_keep_trace_unbounded_and_lod_finite(api_client):
    response = api_client.post(
        "/calculate",
        json={
            "liters": 1000,
            "fertilizers": [{"name": "KNO₃", "grams": 100}],
            "water_mg_l": {"K": 20, "NH4": "Trace", "Mn": "<0.01"},
            "inventory_uncertainty": {
                "solid_weighing_error_g": 2,
                "liquid_dosing_error_ml": 0,
                "volume_error_liters": 10,
                "water_relative_error": 0.1,
            },
        },
    )
    assert response.status_code == 200, response.text
    data = response.json()
    report = data["inventory_uncertainty"]
    potassium = data["fertilizer_elements_mg_per_l"]["K"]
    assert report["elements"]["K"]["lower_mg_per_l"] == pytest.approx(18 + potassium * 0.98 / 1.01)
    assert report["elements"]["K"]["upper_mg_per_l"] == pytest.approx(22 + potassium * 1.02 / 0.99)
    assert report["elements"]["Mn"]["upper_mg_per_l"] == pytest.approx(0.01)
    assert report["elements"]["N_NH4"]["upper_mg_per_l"] is None
    assert report["elements"]["N_total"]["upper_mg_per_l"] is None
    assert "injection_flow_error" in report["not_assessed"]


def test_recipe_retains_explicit_inventory_error_bounds(api_client):
    options = {
        "solid_weighing_error_g": 2,
        "liquid_dosing_error_ml": 0,
        "volume_error_liters": 10,
        "water_relative_error": 0.1,
    }
    payload = {"name": "inventory_roundtrip", "liters": 1000, "inventory_uncertainty": options}
    saved = api_client.post("/recipes", json=payload)
    assert saved.status_code == 200, saved.text
    recipe = api_client.get("/recipes/inventory_roundtrip").json()
    assert recipe["inventory_uncertainty"] == options
    for invalid in ({**options, "water_relative_error": 2}, {"volume_error_liters": 10}):
        response = api_client.post("/recipes", json={**payload, "inventory_uncertainty": invalid})
        assert response.status_code == 400, response.text
    assert api_client.get("/recipes/inventory_roundtrip").json()["inventory_uncertainty"] == options
