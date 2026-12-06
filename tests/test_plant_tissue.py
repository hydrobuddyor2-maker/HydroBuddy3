"""HydroBuddy reference equations, archived profiles, validation and API acceptance."""

import pytest

from horticalc.plant_tissue import (
    ELEMENTS,
    MACRO,
    CommercialRequest,
    TissueRequest,
    calculate_commercial,
    calculate_tissue,
    reference_profiles,
)


def test_all_reference_profiles_match_original_equations():
    bank = reference_profiles()
    assert len(bank["profiles"]) == 11
    assert len({row["name"] for row in bank["profiles"]}) == 11
    for row in bank["profiles"]:
        assert set(row["composition"]) == set(ELEMENTS)
        for wue in (1.0, 3.0, 7.25):
            values = calculate_tissue(TissueRequest(composition=row["composition"], wue_g_dry_per_l=wue))
            for element, assay in row["composition"].items():
                key = "N_total" if element == "N" else element
                divisor = 100.0 if element in MACRO else 1_000_000.0
                assert values["targets_mg_per_l"][key] == pytest.approx((assay / divisor) * (wue * 1000))
            assert values["field_use_approved"] is False
            assert values["automatic_actuator_commands"] == []


def test_unknown_is_not_zero_and_n_forms_are_not_guessed():
    result = calculate_tissue(TissueRequest(composition={"N": 4.0, "Fe": None, "K": 0.0}, wue_g_dry_per_l=3.0))
    assert result["targets_mg_per_l"]["N_total"] == 120
    assert result["targets_mg_per_l"]["Fe"] is None
    assert result["targets_mg_per_l"]["K"] == 0
    assert "N_NO3" not in result["targets_mg_per_l"]


@pytest.mark.parametrize("bad", [{"N": -1.0}, {"P": 101.0}, {"X": 1.0}, {"N": None}, {"N": 60.0, "K": 60.0}])
def test_bad_tissue_assays_rejected(bad):
    with pytest.raises(ValueError):
        TissueRequest(composition=bad, wue_g_dry_per_l=3.0)


def test_api_tissue_and_commercial(api_client):
    bank = api_client.get("/plant-tissue/profiles")
    assert bank.status_code == 200
    assert len(bank.json()["profiles"]) == 11
    payload = {"composition": {"N": 4.0, "Fe": 90.0}, "wue_g_dry_per_l": 3.0}
    response = api_client.post("/plant-tissue/calculate", json=payload)
    assert response.status_code == 200, response.text
    assert response.json()["targets_mg_per_l"]["N_total"] == 120
    assert response.json()["targets_mg_per_l"]["Fe"] == pytest.approx(0.27)
    assert api_client.post("/plant-tissue/calculate", json={**payload, "wue_g_dry_per_l": 0}).status_code == 422
    commercial = {"assay_percent": {"P": 2.0}, "dose": 5.0, "volume_l": 1.0, "dose_unit": "mL", "assay_basis": "w/w"}
    assert api_client.post("/plant-tissue/commercial", json=commercial).status_code == 422
    response = api_client.post("/plant-tissue/commercial", json={**commercial, "density_g_ml": 1.2})
    assert response.status_code == 200, response.text
    assert response.json()["targets_mg_per_l"]["P"] == pytest.approx(120)


def test_commercial_legacy_mass_and_volume_conversion():
    for unit, basis, density in (("g", "w/w", None), ("mL", "w/v", None), ("mL", "w/w", 1.25)):
        request = CommercialRequest(
            assay_percent={"K": 10.0, "N_NO3": 5.0, "N_NH4": 1.0},
            dose=2.0,
            volume_l=3.785411784,
            dose_unit=unit,
            assay_basis=basis,
            density_g_ml=density,
        )
        result = calculate_commercial(request)
        assert result["targets_mg_per_l"]["K"] == pytest.approx(
            0.01 * 10 * 2 * (density or 1) * 1000 / request.volume_l
        )
        assert result["reported_n_forms_mg_per_l"] == pytest.approx(60 * 2 * (density or 1) / request.volume_l)
        assert "N_total" not in result["targets_mg_per_l"]


def test_wue_study_references_are_not_factory_defaults(api_client):
    bank = api_client.get("/plant-tissue/profiles").json()
    refs = {row["id"]: row for row in bank["wue_references"]}
    assert refs["tomato_logan_2022"]["value_g_dry_per_l"] == 3.8
    assert refs["lettuce_logan_2022"]["value_g_dry_per_l"] == 3.3
    assert refs["pepper_substrate_2009"]["range_g_dry_per_l"] == [2.5, 5.7]
    assert refs["pepper_substrate_2009"]["value_g_dry_per_l"] is None
    assert all(row.get("wue") is None for row in bank["profiles"])
    assert all(key in refs for row in bank["profiles"] for key in row["wue_reference_ids"])


def test_opted_in_wue_real_solver_recalculates_targets_and_preserves_draft(api_client):
    source = {"composition": {"N": 4.0, "K": 2.0, "P": 0.0, "Fe": None}, "wue_g_dry_per_l": 3.0}
    targets = {"N_total": 120.0, "K": 60.0, "P": 0.0}
    payload = {
        "tissue_wue": source,
        "targets": targets,
        "liters": 10.0,
        "water_profile": {"mg_per_l": {}, "osmosis_percent": 0.0},
        "fertilizers_allowed": ["KNO₃"],
    }
    history_before = api_client.get("/solver-history").json()["entries"]
    response = api_client.post("/solve", json=payload)
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["targets_mg_per_l"] == targets
    assert "Fe" not in result["targets_mg_per_l"]
    assert "N_NO3" not in result["targets_mg_per_l"]
    assert result["fertilizers"]
    diagnostics = result["nutrient_diagnostics"]
    assert diagnostics["tissue_wue_draft"]["input"] == source
    assert diagnostics["tissue_wue_draft"]["field_use_approved"] is False
    assert diagnostics["feasibility"]["application_status"] != "verified_targets"
    assert result.get("delivery_plan") is None
    assert api_client.get("/solver-history").json()["entries"] == history_before
    assert api_client.post("/solve", json={**payload, "targets": {**targets, "K": 61.0}}).status_code == 400


def test_wue_recommendation_has_no_executable_delivery(api_client):
    payload = {
        "tissue_wue": {"composition": {"K": 2.0}, "wue_g_dry_per_l": 3.0},
        "liters": 10.0,
        "water_profile": {"mg_per_l": {}, "osmosis_percent": 0.0},
        "fertilizers_allowed": ["KNO₃"],
    }
    response = api_client.post("/solve/recommend", json=payload)
    assert response.status_code == 200, response.text
    proposal = response.json()
    assert proposal["result"]["targets_mg_per_l"]["K"] == 60.0
    assert proposal["result"]["nutrient_diagnostics"]["tissue_wue_draft"]["field_use_approved"] is False
    assert proposal["delivery_plan"] is None
    assert proposal["physical_approval"] is False
    assert proposal["delivery_checks"]["can_apply"] is False
    assert proposal["delivery_checks"]["can_export_manual"] is False
    assert all(not alternative["delivery_checks"]["can_apply"] for alternative in proposal["alternatives"].values())
