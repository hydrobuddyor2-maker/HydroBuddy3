from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

import api.app as api_app
from horticalc.core import COMP_COLS
from horticalc.data_io import Fertilizer, load_molar_masses


def test_fertilizer_save_failure_preserves_runtime_catalog(monkeypatch) -> None:
    monkeypatch.setattr(api_app, "MOLAR_MASSES", load_molar_masses())
    original = {
        "Existing": Fertilizer(
            name="Existing",
            liquid=False,
            weight_factor=1.0,
            comp={"NO3": 0.1},
        ),
    }
    monkeypatch.setattr(api_app, "FERTILIZERS", original)
    monkeypatch.setattr(api_app, "_ensure_initialized", lambda: None)

    def fail_save(_fertilizers: dict[str, Fertilizer]) -> None:
        raise OSError("disk unavailable")

    monkeypatch.setattr(api_app, "save_fertilizers", fail_save)
    payload = [
        api_app.FertilizerPayload(
            name="Replacement",
            liquid=False,
            weight_factor=1.0,
            comp={"K2O": 0.2},
        ),
    ]

    with pytest.raises(OSError, match="disk unavailable"):
        api_app.put_fertilizers(payload)

    assert api_app.FERTILIZERS is original


def test_fertilizer_solver_max_round_trips_through_api(monkeypatch) -> None:
    monkeypatch.setattr(api_app, "MOLAR_MASSES", load_molar_masses())
    saved: dict[str, Fertilizer] = {}
    monkeypatch.setattr(api_app, "_ensure_initialized", lambda: None)
    monkeypatch.setattr(api_app, "FERTILIZERS", {})
    monkeypatch.setattr(api_app, "save_fertilizers", lambda fertilizers: saved.update(fertilizers))

    result = api_app.put_fertilizers(
        [
            api_app.FertilizerPayload(
                name="Limited",
                liquid=True,
                weight_factor=1.0,
                comp={"NO3": 0.1},
                solver_max_dose_per_l=0.125,
            )
        ]
    )

    assert result == {"count": 1}
    assert saved["Limited"].solver_max_dose_per_l == 0.125
    assert api_app.fertilizers()[0]["solver_max_dose_per_l"] == 0.125


@pytest.mark.parametrize("weight", [0, -1])
def test_fertilizer_save_rejects_non_positive_weight(monkeypatch, weight: float) -> None:
    monkeypatch.setattr(api_app, "_ensure_initialized", lambda: None)
    payload = [
        api_app.FertilizerPayload(
            name="Invalid",
            liquid=False,
            weight_factor=weight,
            comp={"NO3": 0.1},
        )
    ]

    with pytest.raises(api_app.HTTPException) as error:
        api_app.put_fertilizers(payload)

    assert error.value.status_code == 400
    assert error.value.detail == "Invalid weight value"


def test_fertilizer_schema_keeps_nitrogen_form_order(api_client: TestClient) -> None:
    response = api_client.get("/schema/fertilizer-comp-keys")

    assert response.status_code == 200
    keys = response.json()["keys"]
    assert keys == COMP_COLS
    assert keys.index("NO3") < keys.index("NH4") < keys.index("UREA")


def test_fertilizer_api_uses_liquid_boolean_schema(api_client: TestClient) -> None:
    response = api_client.get("/fertilizers")

    assert response.status_code == 200
    assert response.json()
    assert all(isinstance(entry["liquid"], bool) for entry in response.json())
    assert all("form" not in entry for entry in response.json())
    assert set(api_app.FertilizerPayload.model_fields) == {
        "name",
        "liquid",
        "weight_factor",
        "comp",
        "solver_max_dose_per_l",
        "chemistry_identity",
        "family_id",
        "label_source",
        "label_percent",
        "catalogue_id",
    }


def test_three_layers_use_one_catalogue_and_custom_assay(api_client):
    from horticalc.data_io import load_fertilizers, load_molar_masses

    rows = api_client.get("/fertilizers").json()
    families = api_client.get("/fertilizers/families").json()
    family = next(row for row in families if row["id"] == "potassium_nitrate")
    assert family["base_template"] == "KNO₃"
    names = {row["name"] for row in rows if row["material_family"]["id"] == family["id"]}
    assert {"KNO₃", "Yara Tera KRISTA K PLUS"} <= names
    custom = "Grower K nitrate lot 42"
    payload = [api_app.FertilizerPayload.model_validate(row).model_dump() for row in rows]
    payload.append(
        {
            "name": custom,
            "family_id": family["id"],
            "label_source": "Bag lot 42",
            "liquid": False,
            "label_percent": {"NO3": 13.2, "N_total": 13.2, "K": 38, "Cl": 0},
        }
    )
    saved = api_client.put("/fertilizers", json=payload)
    assert saved.status_code == 200, saved.text
    bank = load_fertilizers()
    mm = load_molar_masses()
    assert len(bank) == len(rows) + 1
    assert bank[custom].family_id == family["id"]
    assert bank[custom].label_source == "Bag lot 42"
    assert bank[custom].comp["K2O"] == pytest.approx(0.38 * mm["K2O"] / (2 * mm["K"]))
    assert bank[custom].chemistry_identity is None
    assert bank[custom].comp["Cl"] == 0
    assert "B" not in bank[custom].comp
    assert bank["KNO₃"].comp == next(row["comp"] for row in rows if row["name"] == "KNO₃")
    result = api_client.post("/calculate", json={"liters": 1000, "fertilizers": [{"name": custom, "grams": 1000}]})
    assert result.status_code == 200, result.text
    assert result.json()["fertilizer_elements_mg_per_l"]["N_NO3"] == pytest.approx(132)
    assert result.json()["fertilizer_elements_mg_per_l"]["K"] == pytest.approx(380)
    row = next(row for row in api_client.get("/fertilizers").json() if row["name"] == custom)
    assert row["material_quality"]["blocks_equilibrium"]
    assert row["material_quality"]["label_assay_fields"]["explicit_zero"] == ["Cl"]
    assert "B" in row["material_quality"]["label_assay_fields"]["not_declared"]
    assert row["material_quality"]["commercial_evidence"]["documents"] == []
    assert row["solubility_evidence"]["status"] == "not_checked"
    assert not row["solubility_evidence"]["mixture_approved"]


@pytest.mark.parametrize("label", [{"N_total": 20}, {"K": 20, "K2O": 24}, {"Fe": -1}, {"P2O5": 101}])
def test_invalid_bag_analysis_is_rejected_without_changing_bank(api_client, label):
    rows = api_client.get("/fertilizers").json()
    payload = [api_app.FertilizerPayload.model_validate(row).model_dump() for row in rows]
    payload.append(
        {
            "name": "Invalid bag",
            "family_id": "other",
            "label_source": "Bag",
            "liquid": False,
            "label_percent": label,
        }
    )
    response = api_client.put("/fertilizers", json=payload)
    assert response.status_code == 400, response.text
    assert api_client.get("/fertilizers").json() == rows


def test_invalid_editor_assay_does_not_replace_catalogue(api_client):
    rows = api_client.get("/fertilizers").json()
    payload = [api_app.FertilizerPayload.model_validate(row).model_dump() for row in rows]
    payload[0]["comp"] = {"NO3": -0.1}
    response = api_client.put("/fertilizers", json=payload)
    assert response.status_code == 400, response.text
    assert api_client.get("/fertilizers").json() == rows
