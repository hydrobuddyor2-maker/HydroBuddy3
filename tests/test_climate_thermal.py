import pytest


def test_thermal_screen_energy_balance(api_client):
    data = {
        "indoor_temp_c": 20,
        "outdoor_temp_c": 0,
        "open_ua_w_k": 5000,
        "closed_ua_w_k": 3000,
        "other_heat_loss_kw": 10,
        "heating_capacity_kw": 80,
        "operating_hours": 10,
        "heating_efficiency_percent": 80,
        "energy_price_per_kwh": 2,
        "measured_reference": "Site measured UA comparison",
    }
    response = api_client.post("/climate/thermal-screen", json=data)
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["open_heating_kw"] == 110
    assert result["closed_heating_kw"] == 70
    assert result["saved_heating_percent"] == pytest.approx(4000 / 110)
    assert result["saved_input_kwh"] == 500
    assert result["saved_cost"] == 1000
    assert result["capacity_status"] == "closed_sufficient"
    assert result["automatic_actuator_commands"] == []
    assert api_client.post("/climate/thermal-screen", json={**data, "closed_ua_w_k": 6000}).status_code == 422
