from dataclasses import replace

from horticalc.data_io import load_fertilizers
from horticalc.stock_solutions import material_fingerprint


def test_browser_snapshot_roundtrip_rename_preserves_doses_and_matching_hash(api_client):
    bank = load_fertilizers()
    material = bank["KNO₃"]
    identifier = material.catalogue_id
    fingerprint = material_fingerprint(material)
    snapshot = {
        "liters": 1000,
        "water_values": {"K": 30, "B": "Trace"},
        "fertilizers": [{"name": material.name, "grams": 100}],
        "ph_adjuster_names": [],
        "stock_solution": {
            "schema_version": 2,
            "assignments": {material.name: "A"},
            "tanks": {
                "A": {
                    "liters": 1000,
                    "prepared": {"actual_liters": 80, "available_liters": 50, "amounts_per_l": {material.name: 20}},
                }
            },
            "material_fingerprints": {material.name: fingerprint},
        },
    }
    original = api_client.post("/fertilizers/browser-references", json=snapshot)
    assert original.status_code == 200, original.text
    stable = original.json()["stable"]
    assert original.json()["restored"] == snapshot
    assert stable["fertilizers"] == [{"name": identifier, "grams": 100}]
    assert stable["water_values"] == snapshot["water_values"]
    assert stable["stock_solution"]["assignments"] == {identifier: "A"}
    assert stable["stock_solution"]["tanks"]["A"]["prepared"] == {
        "actual_liters": 80,
        "available_liters": 50,
        "amounts_per_l": {identifier: 20},
    }
    assert stable["stock_solution"]["material_fingerprints"] == {
        identifier: material_fingerprint(replace(material, name=identifier))
    }
    rows = api_client.get("/fertilizers").json()
    row = next(row for row in rows if row["name"] == material.name)
    row["name"] = "Renamed browser nitrate"
    assert api_client.put("/fertilizers", json=rows).status_code == 200
    migrated = api_client.post("/fertilizers/browser-references", json=stable)
    assert migrated.status_code == 200, migrated.text
    restored = migrated.json()["restored"]
    assert migrated.json()["stable"] == stable
    assert restored["fertilizers"] == [{"name": row["name"], "grams": 100}]
    assert restored["stock_solution"]["assignments"] == {row["name"]: "A"}
    assert restored["stock_solution"]["tanks"]["A"]["prepared"] == {
        "actual_liters": 80,
        "available_liters": 50,
        "amounts_per_l": {row["name"]: 20},
    }
    assert restored["stock_solution"]["material_fingerprints"] == {
        row["name"]: material_fingerprint(replace(material, name=row["name"]))
    }


def test_browser_snapshot_stale_evidence_and_collision(api_client):
    material = load_fertilizers()["KNO₃"]
    identifier = material.catalogue_id
    stale = "a" * 64
    snapshot = {
        "fertilizers": [{"name": material.name, "grams": 5}],
        "stock_solution": {"material_fingerprints": {material.name: stale}},
    }
    response = api_client.post("/fertilizers/browser-references", json=snapshot)
    assert response.status_code == 200, response.text
    assert response.json()["stable"]["stock_solution"]["material_fingerprints"] == {identifier: stale}
    assert response.json()["restored"] == snapshot
    snapshot["fertilizers"].append({"name": identifier, "grams": 5})
    response = api_client.post("/fertilizers/browser-references", json=snapshot)
    assert response.status_code == 400
    assert "collision" in response.json()["detail"]
