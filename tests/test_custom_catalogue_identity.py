from dataclasses import replace

from horticalc import paths
from horticalc.data_io import load_fertilizers
from horticalc.stock_solutions import material_fingerprint


def test_custom_identifier_survives_rename_restart_and_legacy_snapshot(api_client, monkeypatch):
    import api.app as api_app

    rows = api_client.get("/fertilizers").json()
    original_name = "Farmer custom nitrate"
    rows.append({"name": original_name, "liquid": False, "comp": {"NO3": 0.13, "K2O": 0.45}})
    saved = api_client.put("/fertilizers", json=rows)
    assert saved.status_code == 200, saved.text
    rows = api_client.get("/fertilizers").json()
    custom = next(row for row in rows if row["name"] == original_name)
    identifier = custom["catalogue_id"]
    assert identifier.startswith("user-")
    material = load_fertilizers()[original_name]
    assert material.catalogue_id == identifier
    assert not custom["material_quality"]["commercial_evidence"]["documents"]
    recipe = {"name": "Custom recipe", "liters": 1000, "fertilizers": [{"name": original_name, "grams": 125}]}
    saved = api_client.post("/recipes", json=recipe)
    assert saved.status_code == 200, saved.text
    filename = saved.json()["filename"]
    original = api_client.post("/calculate", json=recipe)
    assert original.status_code == 200, original.text
    snapshot = {
        "fertilizers": [{"name": original_name, "grams": 125}],
        "ph_adjuster_names": [original_name],
        "stock_solution": {
            "assignments": {original_name: "A"},
            "material_fingerprints": {original_name: material_fingerprint(material)},
        },
    }
    for name in ("Custom second name", "Custom final name"):
        custom["name"] = name
        response = api_client.put("/fertilizers", json=rows)
        assert response.status_code == 200, response.text
        monkeypatch.setattr(api_app, "FERTILIZERS", load_fertilizers())
        rows = api_client.get("/fertilizers").json()
        custom = next(row for row in rows if row["name"] == name)
        assert custom["catalogue_id"] == identifier
    assert load_fertilizers()[name].catalogue_aliases == ("Custom second name", original_name)
    reopened = api_client.get("/recipes/" + filename)
    assert reopened.status_code == 200, reopened.text
    assert reopened.json()["fertilizers"] == [{"name": name, "grams": 125}]
    restored = api_client.post("/fertilizers/browser-references", json=snapshot)
    assert restored.status_code == 200, restored.text
    assert restored.json()["stable"]["fertilizers"] == [{"name": identifier, "grams": 125}]
    assert restored.json()["restored"]["stock_solution"]["material_fingerprints"] == {
        name: material_fingerprint(replace(material, name=name))
    }
    assert restored.json()["restored"]["ph_adjuster_names"] == [name]
    after = api_client.post("/calculate", json=recipe)
    assert after.status_code == 200, after.text
    assert after.json()["fertilizer_elements_mg_per_l"] == original.json()["fertilizer_elements_mg_per_l"]
    rows.append({"name": original_name, "liquid": False, "comp": {"NO3": 0.1}})
    collision = api_client.put("/fertilizers", json=rows)
    assert collision.status_code == 400
    assert "collision" in collision.json()["detail"]


def test_legacy_custom_override_gets_id_and_exact_backup(isolated_app_root):
    path = paths.user_fertilizer_overrides_path(isolated_app_root)
    path.parent.mkdir(parents=True, exist_ok=True)
    original = "Düngername,Liquid,Gewicht,NO3,Information\nLocal nitrate,0,1,0.12,Preserve note\n"
    path.write_text(original, encoding="utf-8")
    first = load_fertilizers()["Local nitrate"]
    assert first.catalogue_id.startswith("user-")
    assert first.comp == {"NO3": 0.12}
    assert load_fertilizers()["Local nitrate"] == first
    assert "Preserve note" in path.read_text(encoding="utf-8")
    assert path.with_suffix(".csv.legacy-backup").read_text(encoding="utf-8") == original
