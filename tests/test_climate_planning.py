import pytest


def test_light_interval_integral_and_spectral_conversion(api_client):
    intervals = [
        {"start_minute": 0, "end_minute": 360, "value": 0, "unit": "ppfd"},
        {"start_minute": 360, "end_minute": 1080, "value": 27000, "unit": "lux", "spectrum": "sunlight"},
        {"start_minute": 1080, "end_minute": 1440, "value": 0, "unit": "ppfd"},
    ]
    data = {
        "intervals": intervals,
        "measurement_location": "canopy",
        "crop": "pepper",
        "target_dli": 20,
        "target_reference": "Grower documented target",
        "supplemental_ppfd": 200,
        "available_lighting_hours": 8,
    }
    response = api_client.post("/climate/light", json=data)
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["intervals"][1]["canopy_ppfd"] == 500
    assert result["dli_mol_m2_day"] == pytest.approx(21.6)
    assert result["target_met_percent"] == pytest.approx(108)
    assert result["deficit_mol_m2_day"] == 0
    assert result["optical_shade_required_percent"] == pytest.approx(100 * (1 - 20 / 21.6))
    assert result["field_use_approved"] is False
    assert result["automatic_actuator_commands"] == []
    partial = api_client.post("/climate/light", json={**data, "intervals": intervals[1:2]}).json()
    assert partial["dli_mol_m2_day"] is None
    assert partial["deficit_mol_m2_day"] is None
    assert partial["coverage_percent"] == 50
    assert partial["integrated_partial_mol_m2"] == pytest.approx(21.6)
    outdoor = api_client.post(
        "/climate/light",
        json={**data, "measurement_location": "outdoor", "greenhouse_transmission_percent": 60},
    ).json()
    assert outdoor["dli_mol_m2_day"] == pytest.approx(12.96)
    assert outdoor["deficit_mol_m2_day"] == pytest.approx(7.04)
    assert outdoor["supplemental_hours_required"] == pytest.approx(7.04 / 0.72)
    assert outdoor["within_available_lighting_hours"] is False


@pytest.mark.parametrize("spectrum", [None, "led", "mixed", "calibrated"])
def test_unqualified_lux_rejected(api_client, spectrum):
    data = {
        "intervals": [{"start_minute": 0, "end_minute": 60, "value": 10000, "unit": "lux", "spectrum": spectrum}],
        "measurement_location": "canopy",
    }
    assert api_client.post("/climate/light", json=data).status_code == 422


def test_engineering_balance_and_no_automatic_control(api_client):
    data = {
        "volume_m3": 5000,
        "floor_area_m2": 1000,
        "indoor_temp_c": 25,
        "indoor_rh_percent": 70,
        "leaf_temp_c": 23,
        "outdoor_temp_c": 10,
        "outdoor_rh_percent": 80,
        "pressure_kpa": 101.3,
        "target_temp_c": 25,
        "target_rh_percent": 70,
        "envelope_ua_w_k": 6000,
        "net_sensible_gain_kw": 0,
        "background_airflow_m3_h": 1000,
        "moisture_generation_kg_h": 20,
        "dehumidifier_kg_h": 0,
        "calibrated_vent_airflow_full_m3_h": 10000,
        "vent_calibration_reference": "Measured ventilation curve",
        "max_allowed_open_percent": 40,
        "heating_efficiency_percent": 90,
        "fuel_lhv_kwh_per_unit": 10,
        "operating_hours": 5,
        "fuel_price_per_unit": 2,
    }
    response = api_client.post("/climate/engineering", json=data)
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["physics"]["air_vpd_kpa"] == pytest.approx(0.950333, rel=0.001)
    assert result["physics"]["leaf_vpd_kpa"] == pytest.approx(0.592, rel=0.003)
    assert result["conduction_heat_loss_kw"] == 90
    assert result["background_ach"] == 0.2
    assert result["extra_drying_airflow_m3_h"] > 0
    assert result["vent_linear_capacity_fraction_percent"] == pytest.approx(result["extra_drying_airflow_m3_h"] / 100)
    assert result["fuel_cost_for_hours"] == pytest.approx(result["fuel_units_per_hour"] * 10)
    assert result["automatic_actuator_commands"] == []
    assert result["field_use_approved"] is False


def test_local_reference_and_expert_correction(api_client):
    bank = api_client.get("/climate/reference-bank").json()
    assert len(bank["crop_dli"]) == 17
    assert len(bank["greenhouse_climate_profiles"]) == 9
    assert len(bank["lux_per_ppfd"]) == 7
    assert api_client.get("/climate/light/capabilities").json()["crop_ranges"] == bank["crop_dli"]
    data = {
        "timestamp": "2026-12-06T12:00:00+03:30",
        "zone_id": "A",
        "crop": "pepper",
        "period": "day",
        "air_temp_c": 25,
        "rh_percent": 85,
        "leaf_temp_c": 23,
        "leaf_vpd_target_min_kpa": 0.6,
        "leaf_vpd_target_max_kpa": 1.0,
        "leaf_vpd_target_reference": "Grower documented target",
    }
    response = api_client.post("/climate/manual-reading", json=data)
    assert response.status_code == 200, response.text
    result = response.json()
    expert = result["expert"]
    assert expert["kind"] == "offline_rule_based_expert_system"
    rh = next(row for row in expert["diagnoses"] if row["metric"] == "rh_percent")
    assert rh["status"] == "above"
    assert rh["max"] == 70
    action = next(row for row in expert["actions"] if row["code"] == "vpd_rh_correction")
    assert action["target"] <= 70
    assert action["adjustment"] == pytest.approx(action["target"] - 85)
    corrected = api_client.post("/climate/manual-reading", json={**data, "rh_percent": action["target"]}).json()
    assert corrected["physics"]["leaf_vpd_kpa"] == pytest.approx(0.6, abs=1e-8)
    assert expert["automatic_actuator_commands"] == []
    assert api_client.post("/climate/manual-reading", json={**data, "crop": "invalid"}).status_code == 422


@pytest.mark.parametrize(
    ("ppfd", "expected_target", "status"),
    [(100, 20, "below"), (250, 21.6, "within"), (500, 30, "above")],
)
def test_automatic_light_correction_at_crop_boundaries(api_client, ppfd, expected_target, status):
    payload = {
        "measurement_location": "canopy",
        "crop": "pepper",
        "intervals": [{"start_minute": 0, "end_minute": 1440, "value": ppfd, "unit": "ppfd"}],
    }
    response = api_client.post("/climate/light", json=payload)
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["target_dli"] == pytest.approx(expected_target)
    assert result["crop_reference_status"] == status
    assert result["crop_minimum_met_percent"] == pytest.approx(ppfd * 0.0864 / 20 * 100)
    assert result["crop_excess_mol_m2_day"] == pytest.approx(max(0, ppfd * 0.0864 - 30))
    assert result["deficit_mol_m2_day"] == pytest.approx(max(0, expected_target - ppfd * 0.0864))
