from math import exp

import pytest


def measurement(value, method, unit="mg/kg_dry_soil"):
    return {"value": value, "method": method, "unit": unit}


SOIL_CASES = [
    ("K", 100, "acetic_acid", "low"),
    ("K", 120, "acetic_acid", "adequate"),
    ("K", 500, "acetic_acid", "adequate"),
    ("K", 1000, "acetic_acid", "high"),
    ("P", 5, "olsen", "low"),
    ("P", 20, "olsen", "adequate"),
    ("P", 60, "olsen", "high"),
    ("Fe", 2, "dtpa", "low"),
    ("Fe", 20, "dtpa", "adequate"),
    ("Fe", 200, "dtpa", "high"),
    ("Mn", 1, "dtpa", "low"),
    ("Mn", 20, "dtpa", "adequate"),
    ("Zn", 3, "dtpa", "high"),
    ("Cu", 0.1, "dtpa", "low"),
    ("B", 2, "hot_water", "high"),
]


@pytest.mark.parametrize("key,value,method,status", SOIL_CASES)
def test_soil_nutrient_classes(api_client, key, value, method, status):
    payload = {
        "profile": "fao_mediterranean_greenhouse",
        "measurements": {key: measurement(value, method)},
    }
    response = api_client.post("/soil-test/diagnose", json={"data": payload})
    assert response.status_code == 200, response.text
    result = response.json()
    row = next(item for item in result["threshold_results"] if item["rule_id"] == "fao_gh_" + key)
    assert row["status"] == status
    assert result["field_use_approved"] is False
    assert result["numeric_fertilizer_recommendation"] is None


@pytest.mark.parametrize(
    "ec,sar,expected",
    [
        (3.99, 12.99, "below_classification_thresholds"),
        (4, 12.99, "saline"),
        (3.99, 13, "sodic"),
        (4, 13, "saline_sodic"),
    ],
)
def test_soil_sodicity(api_client, ec, sar, expected):
    data = {
        "measurements": {
            "EC": measurement(ec, "saturated_paste_extract_25c", "dS/m"),
            "SAR": measurement(sar, "saturated_paste_extract", "ratio"),
        }
    }
    response = api_client.post("/soil-test/diagnose", json={"data": data})
    assert response.status_code == 200, response.text
    assert response.json()["sodium_report"]["classification"] == expected
    assert response.json()["sodium_report"]["gypsum_dose"] is None


def test_soil_rejects_wrong_unit(api_client):
    response = api_client.post(
        "/soil-test/diagnose", json={"data": {"measurements": {"P": measurement(10, "olsen", "mg/L")}}}
    )
    assert response.status_code == 422


def saturation(temperature):
    return 0.6108 * exp(17.27 * temperature / (temperature + 237.3))


@pytest.mark.parametrize("temperature", [5, 15, 25, 35, 45])
@pytest.mark.parametrize("humidity", [0, 40, 70, 100])
def test_climate_physics_grid(api_client, temperature, humidity):
    data = {
        "timestamp": "2026-11-28T12:00:00+03:30",
        "zone_id": "test",
        "air_temp_c": temperature,
        "rh_percent": humidity,
        "leaf_temp_c": temperature - 2,
    }
    response = api_client.post("/climate/manual-reading", json=data)
    assert response.status_code == 200, response.text
    result = response.json()
    actual = saturation(temperature) * humidity / 100
    assert result["physics"]["air_vpd_kpa"] == pytest.approx(saturation(temperature) - actual)
    assert result["physics"]["leaf_vpd_kpa"] == pytest.approx(saturation(temperature - 2) - actual)
    assert result["automatic_actuator_commands"] == []
    assert result["forecast"] is None


def test_science_schema(api_client):
    response = api_client.get("/soil-test/schema")
    assert response.status_code == 200
    assert response.json()["measurements"]["P"]["unit"] == "mg/kg_dry_soil"
    assert api_client.get("/climate/capabilities").status_code == 200


def test_climate_journal_keeps_days_zones_and_stations_separate(api_client, isolated_app_root):
    reading = {
        "timestamp": "2026-12-06T00:15:00+03:30",
        "zone_id": "سالن الف",
        "station_id": "شرق",
        "air_temp_c": 25,
        "rh_percent": 50,
        "leaf_temp_c": 23,
    }
    query = {"day": "2026-12-06", "zone": "سالن الف", "station": "شرق"}
    path = "/climate/journal"
    assert api_client.post("/climate/manual-reading", json=reading).json()["stored"] is False
    assert api_client.get(path, params=query).json()["entries"] == []

    for row in [reading, {**reading, "zone_id": "B"}, {**reading, "station_id": "غرب"}]:
        response = api_client.post(path, json=row)
        assert response.status_code == 200 and response.json()["inserted"] is True
    assert (isolated_app_root / "user/climate_journal/2026-12-06.json").exists()
    retry = api_client.post(path, json=reading)
    assert retry.json()["stored"] is True and retry.json()["inserted"] is False
    assert api_client.post(path, json={**reading, "rh_percent": 51}).status_code == 409
    assert api_client.post(path, json={**reading, "rh_percent": 101}).status_code == 422

    entries = api_client.get(path, params=query).json()["entries"]
    assert len(entries) == 1 and entries[0]["reading"] == reading
    assert entries[0]["physics"]["leaf_vpd_kpa"] == pytest.approx(1.2255487636)
    assert api_client.get(path, params={**query, "day": "2026-12-05"}).json()["entries"] == []


@pytest.mark.parametrize("value,expected", [(6, "below_risk_screen"), (6.01, "possible_toxicity")])
def test_hot_water_boron_risk_not_confirmed_toxicity(api_client, value, expected):
    response = api_client.post(
        "/soil-test/diagnose", json={"data": {"measurements": {"B": measurement(value, "hot_water")}}}
    )
    assert response.status_code == 200, response.text
    result = response.json()
    row = next(item for item in result["threshold_results"] if item["rule_id"] == "nmsu_risk_B")
    assert row["status"] == expected
    assert row["toxicity_confirmed"] is False
    assert result["numeric_fertilizer_recommendation"] is None


def test_soil_ph_and_carbon_numeric_screening(api_client):
    data = {
        "measurements": {
            "pH": measurement(8.1, "saturated_paste_extract", "pH"),
            "OC": measurement(0.42, "walkley_black", "%"),
        }
    }
    response = api_client.post("/soil-test/diagnose", json={"data": data})
    assert response.status_code == 200, response.text
    result = response.json()
    findings = {row["code"]: row["message_fa"] for row in result["findings"]}
    assert "7.5" in findings["ph"]
    assert "خیلی کم" in findings["oc_screen"]
    assert result["numeric_fertilizer_recommendation"] is None
