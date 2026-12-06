import pytest

from api.climate_cloud import _validate_choice


def test_cloud_cannot_override_local_priority():
    actions = [{"priority": 1}, {"priority": 2}]
    assert _validate_choice({"action_index": 0}, actions) == 0
    for invalid in ({"action_index": 1}, {"action_index": True}, {"action_index": 2}, {"action_index": 0, "dose": 5}):
        with pytest.raises(ValueError):
            _validate_choice(invalid, actions)


def test_cloud_without_credentials_is_explicit(api_client, monkeypatch):
    monkeypatch.delenv("AGRINEST_OPENROUTER_API_KEY", raising=False)
    monkeypatch.delenv("AGRINEST_GROQ_API_KEY", raising=False)
    result = api_client.get("/climate/cloud/capabilities").json()
    assert len(result["providers"]) == 2
    assert not any(row["configured"] for row in result["providers"].values())
    payload = {
        "provider": "both",
        "consent": True,
        "reading": {
            "timestamp": "2026-12-06T12:00:00+03:30",
            "zone_id": "A",
            "air_temp_c": 25,
            "rh_percent": 85,
            "leaf_temp_c": 23,
        },
    }
    assert api_client.post("/climate/cloud/analyze", json=payload).status_code == 503
    assert api_client.post("/climate/cloud/analyze", json={**payload, "consent": False}).status_code == 422
