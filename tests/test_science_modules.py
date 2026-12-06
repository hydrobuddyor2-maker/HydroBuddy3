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


# Anonymized numerical regression cases from three actual laboratory reports.
@pytest.mark.parametrize(
    "values,expected",
    [
        (
            [2.85, 7.44, 0.39, 0.04, 48.16, 300, 4.89, 3.18, 0.84, 5.77, 3, 82, 12, 6],
            [
                "slight_salinity",
                "slightly_alkaline",
                "very_low",
                "very_low",
                "adequate",
                "adequate",
                "high",
                "low",
                "adequate",
                "low",
                "lime_low",
            ],
        ),
        (
            [2.38, 7.52, 0.43, 0.04, 49.74, 355, 3.96, 8.32, 1.04, 3.12, 7.5, 76, 14, 10],
            [
                "slight_salinity",
                "alkaline",
                "low",
                "very_low",
                "adequate",
                "adequate",
                "adequate",
                "low",
                "adequate",
                "low",
                "lime_low",
            ],
        ),
        (
            [7.92, 8, 3.74, 0.37, 202.67, 800, 6.55, 14.85, 3.94, 25.22, 24.5, 66, 24, 10],
            [
                "moderate_salinity",
                "alkaline",
                "adequate",
                "adequate",
                "high",
                "high",
                "high",
                "high",
                "high",
                "high",
                "lime_high",
            ],
        ),
    ],
)
def test_iran_laboratory_report_real_samples(api_client, values, expected):
    keys = ["EC", "pH", "OC", "N_total", "P", "K", "Zn", "Fe", "Cu", "Mn", "TNV", "sand", "silt", "clay"]
    methods = [
        "saturated_paste_extract_25c",
        "saturated_paste_extract",
        "walkley_black",
        "kjeldahl",
        "olsen",
        "lab_reported_flame_photometry",
        *["lab_reported_atomic_absorption"] * 4,
        "back_titration",
        *["hydrometer"] * 3,
    ]
    units = ["dS/m", "pH", "%", "%", *["mg/kg_dry_soil"] * 6, *["%"] * 4]
    data = {
        "profile": "iran_lab_general",
        "sample_depth_cm": [0, 30],
        "measurements": {k: measurement(v, m, u) for k, v, m, u in zip(keys, values, methods, units, strict=True)},
    }
    response = api_client.post("/soil-test/diagnose", json={"data": data})
    assert response.status_code == 200, response.text
    result = response.json()
    rows = {r["key"]: r for r in result["laboratory_report"]["rows"]}
    assert [rows[k]["status"] for k in keys[:11]] == expected
    assert all(not r["toxicity_confirmed"] for r in rows.values())
    assert result["laboratory_report"]["summary_fa"]
    assert result["laboratory_report"]["recommendations_fa"]
    assert result["numeric_fertilizer_recommendation"] is None


@pytest.mark.parametrize("value,status", [(24.99, "low"), (25, "adequate"), (50, "adequate"), (50.01, "high")])
def test_iran_lab_phosphorus_boundaries(api_client, value, status):
    data = {"profile": "iran_lab_general", "measurements": {"P": measurement(value, "olsen")}}
    response = api_client.post("/soil-test/diagnose", json={"data": data})
    assert response.status_code == 200, response.text
    assert response.json()["laboratory_report"]["rows"][0]["status"] == status


def test_iran_lab_does_not_infer_extraction_method(api_client):
    response = api_client.post(
        "/soil-test/diagnose",
        json={"data": {"profile": "iran_lab_general", "measurements": {"Zn": measurement(4.89, "unknown")}}},
    )
    assert response.status_code == 200, response.text
    assert response.json()["laboratory_report"]["rows"][0]["status"] == "unknown"


@pytest.mark.parametrize("ph,limit,status", [(6, 1, "metal_above"), (7, 1, "metal_above"), (8, 5, "metal_below")])
def test_iran_lab_cadmium_limits(api_client, ph, limit, status):
    data = {
        "profile": "iran_lab_general",
        "measurements": {
            "pH": measurement(ph, "saturated_paste_extract", "pH"),
            "Cd_total": measurement(2, "validated_total_soil"),
        },
    }
    response = api_client.post("/soil-test/diagnose", json={"data": data})
    assert response.status_code == 200, response.text
    result = response.json()
    row = next(r for r in result["laboratory_report"]["rows"] if r["key"] == "Cd_total")
    assert row["status"] == status
    assert row["bands"][0]["upper"] == limit
    assert result["metal_assessments"]["Cd_total"]["limit"] == limit


@pytest.mark.parametrize("profile", [None, "iran_lab_general", "iran_calcareous_olsen", "fao_mediterranean_greenhouse"])
@pytest.mark.parametrize(
    "oc,nitrogen,oc_status,n_status",
    [
        (0.39, 0.04, "very_low", "very_low"),
        (0.43, 0.04, "low", "very_low"),
        (1.49, 0.099, "low", "low"),
        (1.5, 0.1, "adequate", "adequate"),
        (2.0, 0.2, "adequate", "adequate"),
        (3.74, 0.37, "adequate", "adequate"),
    ],
)
def test_shared_lab_reserve_ratings(api_client, profile, oc, nitrogen, oc_status, n_status):
    data = {
        "measurements": {
            "OC": measurement(oc, "walkley_black", "%"),
            "N_total": measurement(nitrogen, "kjeldahl", "%"),
            "P": measurement(48.16, "olsen"),
        }
    }
    if profile is not None:
        data["profile"] = profile
    response = api_client.post("/soil-test/diagnose", json={"data": data})
    assert response.status_code == 200, response.text
    rows = {row["key"]: row for row in response.json()["laboratory_report"]["rows"]}
    assert rows["OC"]["status"] == oc_status
    assert rows["N_total"]["status"] == n_status
    assert rows["P"]["status"] == "adequate"
    assert rows["OC"]["value"] == oc
    assert rows["N_total"]["value"] == nitrogen
    assert not rows["OC"]["toxicity_confirmed"]
    assert not rows["N_total"]["toxicity_confirmed"]


# Generalization checks: change measured values, never the sample name or report text.
@pytest.mark.parametrize(
    "changes,expected,required,excluded",
    [
        (
            {},
            {"EC": "moderate_salinity", "OC": "adequate", "N_total": "adequate", "P": "high"},
            ["اولویت اصلاح شوری", "مصرف تقویتی این عنصر متوقف"],
            [],
        ),
        ({"EC": 8.2}, {"EC": "strong_salinity", "P": "high"}, ["اولویت اصلاح شوری"], []),
        ({"EC": 1.5}, {"EC": "non_saline", "P": "high"}, ["مصرف تقویتی این عنصر متوقف"], ["اولویت اصلاح شوری"]),
        ({"P": 18}, {"P": "low", "K": "high"}, ["کود فسفاته متناسب با نیاز محصول"], []),
        (
            {"OC": 0.43, "N_total": 0.04},
            {"OC": "low", "N_total": "very_low"},
            ["کمپوست بالغ کم‌نمک", "ذخیره نیتروژن کم است"],
            [],
        ),
        (
            {
                "EC": 1.4,
                "pH": 7.0,
                "OC": 1.8,
                "N_total": 0.15,
                "P": 35,
                "K": 320,
                "Zn": 3,
                "Fe": 10,
                "Cu": 1,
                "Mn": 12,
                "TNV": 5,
            },
            {
                "EC": "non_saline",
                "pH": "adequate",
                "OC": "adequate",
                "N_total": "adequate",
                "P": "adequate",
                "K": "adequate",
                "Zn": "adequate",
                "Fe": "adequate",
                "Cu": "adequate",
                "Mn": "adequate",
                "TNV": "lime_low",
            },
            [],
            ["اولویت اصلاح شوری", "مصرف تقویتی این عنصر متوقف", "ذخیره نیتروژن کم است"],
        ),
    ],
    ids=["original", "salt-up", "salt-down", "phosphorus-low", "reserves-low", "balanced"],
)
def test_soil_report_generalizes_to_new_numbers(api_client, capsys, changes, expected, required, excluded):
    keys = ["EC", "pH", "OC", "N_total", "P", "K", "Zn", "Fe", "Cu", "Mn", "TNV", "sand", "silt", "clay"]
    values = dict(
        zip(keys, [7.92, 8, 3.74, 0.37, 202.67, 800, 6.55, 14.85, 3.94, 25.22, 24.5, 66, 24, 10], strict=True)
    )
    values.update(changes)
    methods = [
        "saturated_paste_extract_25c",
        "saturated_paste_extract",
        "walkley_black",
        "kjeldahl",
        "olsen",
        "lab_reported_flame_photometry",
        *["lab_reported_atomic_absorption"] * 4,
        "back_titration",
        *["hydrometer"] * 3,
    ]
    units = ["dS/m", "pH", "%", "%", *["mg/kg_dry_soil"] * 6, *["%"] * 4]
    data = {
        "profile": "iran_lab_general",
        "sample_depth_cm": [0, 30],
        "measurements": {k: measurement(values[k], m, u) for k, m, u in zip(keys, methods, units, strict=True)},
    }
    response = api_client.post("/soil-test/diagnose", json={"data": data})
    assert response.status_code == 200, response.text
    lab = response.json()["laboratory_report"]
    rows = {r["key"]: r for r in lab["rows"]}
    assert all(rows[k]["status"] == v for k, v in expected.items())
    assert all(rows[k]["value"] == values[k] for k in keys)
    advice = " ".join(lab["recommendations_fa"])
    assert all(fragment in advice for fragment in required)
    assert all(fragment not in advice for fragment in excluded)
    assert lab["summary_fa"]
    with capsys.disabled():
        print("\nSOIL REPORT INPUT:", changes)
        print("SOIL REPORT SUMMARY:", lab["summary_fa"])
        print("SOIL REPORT ACTIONS:", advice)


@pytest.mark.parametrize("method, expected", [("hydrometer", "sandy_loam"), ("unknown", None)])
def test_soil_texture_uses_consistent_method_gate(api_client, method, expected):
    data = {
        "profile": "iran_lab_general",
        "measurements": {
            "sand": measurement(66, "hydrometer", "%"),
            "silt": measurement(24, method, "%"),
            "clay": measurement(10, "hydrometer", "%"),
        },
    }
    response = api_client.post("/soil-test/diagnose", json={"data": data})
    assert response.status_code == 200, response.text
    report = response.json()
    assert report["derived_metrics"].get("texture_usda") == expected
    assert (report["laboratory_report"]["texture_fa"] is not None) == (expected is not None)
    codes = {item["code"] for item in report["findings"]}
    assert ("texture_method_unconfirmed" in codes) == (expected is None)


@pytest.mark.parametrize("method", ["ammonium_acetate", "ammonium_acetate_1n"])
def test_soil_exchangeable_sodium_accepts_documented_method_alias(api_client, method):
    data = {
        "measurements": {
            "EC": measurement(5, "saturated_paste_extract_25c", "dS/m"),
            "CEC": measurement(20, method, "cmolc/kg"),
            "Na_exchangeable": measurement(4, method, "cmolc/kg"),
        }
    }
    response = api_client.post("/soil-test/diagnose", json={"data": data})
    assert response.status_code == 200, response.text
    report = response.json()
    assert report["derived_metrics"]["ESP_used_percent"] == pytest.approx(20)
    assert report["sodium_report"]["classification"] == "saline_sodic"
    assert report["measurements"]["CEC"]["method"] == method
    assert report["sodium_report"]["gypsum_dose"] is None
