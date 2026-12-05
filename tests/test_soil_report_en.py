import json
import re


def test_english_soil_report_uses_same_diagnosis(api_client):
    report = {
        "profile": "fao_mediterranean_greenhouse",
        "measurements": {
            "EC": {"value": 8, "method": "saturated_paste_extract_25c", "unit": "dS/m"},
            "P": {"value": 60, "method": "olsen", "unit": "mg/kg_dry_soil"},
        },
    }
    response = api_client.post("/soil-test/diagnose", json={"data": report})
    assert response.status_code == 200, response.text
    result = response.json()
    english = result["report_en"]
    assert english["language"] == "en"
    assert len(english["findings"]) == len(result["findings"])
    assert len(english["thresholds"]) == len(result["threshold_results"])
    assert len(english["tasks"]) == len(result["professional_report"]["tasks"])
    assert not re.search(r"[\u0600-\u06ff]", json.dumps(english, ensure_ascii=False))
    assert any("Above reference" in row["status"] for row in english["thresholds"])
    assert any("salinity" in row["action"].lower() for row in english["tasks"])
    assert result["numeric_fertilizer_recommendation"] is None
