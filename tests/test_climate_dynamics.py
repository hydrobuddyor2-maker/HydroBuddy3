import math

import pytest


def test_two_opening_wind_balance(api_client):
    opening = {
        "length_m": 10,
        "width_m": 1,
        "count": 1,
        "discharge_coefficient": 0.6,
        "max_open_percent": 100,
        "geometry": "rollup",
    }
    data = {
        "volume_m3": 500,
        "indoor_temp_c": 25,
        "outdoor_temp_c": 25,
        "wind_m_s": 2,
        "lower_minus_upper_wind_cp": 0.5,
        "vertical_separation_m": 0,
        "lower_opening": opening,
        "upper_opening": opening,
        "desired_airflow_m3_h": 10800,
        "coefficients_reference": "Measured test coefficients",
    }
    response = api_client.post("/climate/ventilation-plan", json=data)
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["maximum_airflow_m3_h"] == pytest.approx(21600)
    assert result["lower_opening"]["travel_percent"] == pytest.approx(50)
    assert result["upper_opening"]["travel_percent"] == pytest.approx(50)
    assert result["airflow_m3_h"] == pytest.approx(10800)
    assert result["ach"] == pytest.approx(21.6)
    assert result["automatic_actuator_commands"] == []
    impossible = api_client.post("/climate/ventilation-plan", json={**data, "wind_m_s": 0}).json()
    assert impossible["feasible"] is False
    assert impossible["unmet_airflow_m3_h"] == 10800
    assert impossible["flow_direction"] == "none"


def test_dynamic_analytic_cooling_and_saturation_stop(api_client):
    data = {
        "volume_m3": 500,
        "thermal_capacity_kwh_k": 10,
        "envelope_ua_kw_k": 5,
        "pressure_kpa": 101.3,
        "indoor_temp_c": 30,
        "indoor_rh_percent": 20,
        "leaf_air_offset_c": -2,
        "calibration_reference": "Measured effective thermal mass",
        "steps": [
            {
                "duration_minutes": 60,
                "outside_temp_c": 20,
                "outside_rh_percent": 40,
                "airflow_m3_h": 0,
                "net_sensible_gain_kw": 0,
                "net_water_vapor_kg_h": 0,
            }
        ],
    }
    response = api_client.post("/climate/scenario", json=data)
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["completed_minutes"] == 60
    assert result["termination"] is None
    assert result["series"][-1]["air_temp_c"] == pytest.approx(20 + 10 * math.exp(-0.5))
    assert result["series"][-1]["rh_percent"] > 20
    assert result["series"][-1]["leaf_vpd_kpa"] is not None
    assert result["automatic_actuator_commands"] == []
    wet = {**data, "indoor_rh_percent": 100}
    stopped = api_client.post("/climate/scenario", json=wet).json()
    assert stopped["termination"]["reason"] == "condensation_model_required"
    assert stopped["completed_minutes"] == 0


@pytest.mark.parametrize("exchange", [0.0, 1e-16, 1e-12, 1e-9])
def test_dynamic_balance_continuous_at_zero_exchange(exchange):
    from horticalc.science_reference.climate_core.dynamics import _advance

    # As exchange approaches zero, a 10 kW gain over 1 hour with
    # capacity 10 kWh/K increases temperature by 1 K.
    assert _advance(30, 20, 10, exchange, 10, 1) == pytest.approx(31, abs=2e-9, rel=0)
    assert _advance(30, 20, 0, exchange, 10, 1) == pytest.approx(30, abs=2e-9, rel=0)


def test_dynamic_tiny_exchange_preserves_heating_in_api(api_client):
    response = api_client.post(
        "/climate/scenario",
        json={
            "volume_m3": 500,
            "thermal_capacity_kwh_k": 10,
            "envelope_ua_kw_k": 1e-16,
            "pressure_kpa": 101.3,
            "indoor_temp_c": 30,
            "indoor_rh_percent": 20,
            "calibration_reference": "Measured effective thermal mass",
            "steps": [
                {
                    "duration_minutes": 60,
                    "outside_temp_c": 20,
                    "outside_rh_percent": 40,
                    "airflow_m3_h": 0,
                    "net_sensible_gain_kw": 10,
                    "net_water_vapor_kg_h": 0,
                },
            ],
        },
    )
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["termination"] is None
    assert result["completed_minutes"] == 60
    assert result["series"][-1]["air_temp_c"] == pytest.approx(31, abs=1e-10)
    assert result["automatic_actuator_commands"] == []
