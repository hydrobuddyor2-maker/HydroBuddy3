import pytest


def test_water_lab_returns_reference_limits_and_preserves_analytical_evidence(api_client):
    schema = api_client.get("/water-test/schema").json()
    assert schema["measurements"]["Ca"] == "mg/L"
    assert schema["measurements"]["ECw"] == "dS/m"
    response = api_client.post(
        "/water-test/diagnose",
        json={
            "measurements": {
                "ECw": 0.7,
                "pH": 7.2,
                "Ca": 80,
                "Mg": 11,
                "Na": 26,
                "NO3": 30,
                "B": "<0.1",
                "Cd": 0.02,
                "As": "<0.2",
                "Fe": 0,
                "Ni": "Trace",
            },
            "use": "surface",
        },
    )
    assert response.status_code == 200, response.text
    report = response.json()
    rows = {row["key"]: row for row in report["results"]}
    measured = {row["key"]: row for row in report["measurements"]}
    assert rows["ECw"]["status"] == "moderate"
    assert [band["max"] for band in rows["ECw"]["bands"]] == [0.7, 3, None]
    assert rows["pH"]["usual_range"] == [6.5, 8.4]
    assert rows["Cd"]["maximum"] == 0.01
    assert rows["Cd"]["status"] == "above_trace_max"
    assert rows["As"]["status"] == "trace_limit_unresolved"
    assert rows["Fe"]["status"] == "within_trace_max"
    assert measured["B"]["value"] == "<0.1"
    assert measured["Fe"]["status"] == "explicit_zero"
    assert measured["Ni"]["status"] == "trace"
    assert "B" not in rows and "Ni" not in rows
    assert rows["NO3_N"]["value"] == pytest.approx(6.78, abs=0.01)
    assert report["metrics"]["SAR_calculated"] == pytest.approx(0.723, abs=0.001)
    assert "nutrition_mg_per_l" not in report


def test_hydroponic_does_not_apply_irrigation_limits_and_incomplete_data_stays_missing(api_client):
    response = api_client.post(
        "/water-test/diagnose",
        json={"measurements": {"ECw": 1.2, "Ca": 40, "Cd": 0.02}, "use": "hydroponic"},
    )
    assert response.status_code == 200
    assert response.json()["results"] == []
    assert response.json()["metrics"] == {}


def test_inconsistent_nitrate_and_sar_are_reported_without_rating_them(api_client):
    response = api_client.post(
        "/water-test/diagnose",
        json={
            "measurements": {"Ca": 80, "Mg": 11, "Na": 26, "SAR": 5, "NO3": 30, "NO3_N": 30, "ECw": 1.2},
            "use": "surface",
        },
    )
    assert response.status_code == 200
    report = response.json()
    assert report["conflicts"] == ["NO3", "SAR"]
    assert {row["key"] for row in report["results"]}.isdisjoint({"SAR", "NO3_N", "infiltration"})


@pytest.mark.parametrize("measurements", [{}, {"pH": 20}, {"Mg": -1}, {"Zn": True}, {"made_up": 0}])
def test_water_lab_rejects_invalid_input(api_client, measurements):
    response = api_client.post("/water-test/diagnose", json={"measurements": measurements, "use": "drip"})
    assert response.status_code == 422
