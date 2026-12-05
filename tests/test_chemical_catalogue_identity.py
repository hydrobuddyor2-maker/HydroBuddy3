from dataclasses import replace

from horticalc.data_io import Fertilizer, load_fertilizers
from horticalc.material_quality import chemical_catalogue_identity


def test_every_active_catalogue_record_has_distinct_stable_chemical_id(api_client):
    bank = load_fertilizers()
    rows = api_client.get("/fertilizers").json()
    identities = [row["chemical_catalogue_identity"] for row in rows]
    assert len(bank) == len(rows) == len(identities) == 79
    assert len({identity["id"] for identity in identities}) == 79
    assert len({identity["label"] for identity in identities}) == 79
    for row, identity in zip(rows, identities, strict=True):
        material = bank[row["name"]]
        assert identity == chemical_catalogue_identity(material)
        assert identity["family_id"] == row["material_family"]["id"]
        assert row["comp"] == material.comp
        assert material.catalogue_id == row["catalogue_id"] == identity["id"]
        assert not identity["identity_verified"]
        assert all(brand not in identity["label"].lower() for brand in ("haifa", "yara", "phygenera", "biolchim"))


def test_npk_label_uses_actual_nitrogen_forms_without_merging_distinct_assays():
    bank = load_fertilizers()
    rows = [chemical_catalogue_identity(material) for material in bank.values()]
    same_grade = [row for row in rows if row["npk"] == "12-12-36" and row["family_id"] == "npk"]
    assert len(same_grade) >= 2
    assert all(row["label"].startswith("NPK 12-12-36") for row in same_grade)
    assert len({row["id"] for row in same_grade}) == len(same_grade)
    assert len({row["label"] for row in same_grade}) == len(same_grade)


def test_changed_assay_updates_label_without_inheriting_formula():
    original = load_fertilizers()["KNO₃"]
    changed = replace(original, comp={"NO3": 0.13, "K2O": 0.45})
    before = chemical_catalogue_identity(original)
    after = chemical_catalogue_identity(changed)
    assert before["id"] == after["id"]
    assert before["formula"] == "KNO3"
    assert after["formula"] is None
    assert after["npk"] == "13-0-45"
    assert after["label"] != before["label"]


def test_custom_unbranded_family_does_not_inherit_factory_id():
    material = Fertilizer(
        "Local bag", False, 1.0, {"NO3": 0.10, "NH4": 0.02, "P2O5": 0.12, "K2O": 0.36}, family_id="npk"
    )
    identity = chemical_catalogue_identity(material)
    assert identity["id"] is None
    assert identity["npk"] == "12-12-36"
    assert identity["formula"] is None
    assert "Local bag" not in identity["label"]
    assert chemical_catalogue_identity(replace(material, family_id=None)) is None


def test_declared_npk_calculates_without_brand_or_batch_document(api_client):
    from horticalc.data_io import load_molar_masses

    name = "NPK 12-12-36 standard"
    response = api_client.put(
        "/fertilizers",
        json=[
            {
                "name": name,
                "liquid": False,
                "weight_factor": 1,
                "family_id": "npk",
                "label_source": "Declared standard composition",
                "label_percent": {"NO3": 10, "NH4": 2, "P2O5": 12, "K2O": 36},
            }
        ],
    )
    assert response.status_code == 200, response.text
    row = api_client.get("/fertilizers").json()[0]
    assert row["material_quality"]["nominal_assay_valid"]
    assert row["material_quality"]["blocks_equilibrium"]
    assert row["material_quality"]["commercial_evidence"]["documents"] == []
    result = api_client.post(
        "/calculate",
        json={"liters": 1000, "fertilizers": [{"name": name, "grams": 100}]},
    )
    assert result.status_code == 200, result.text
    elements = result.json()["fertilizer_elements_mg_per_l"]
    mm = load_molar_masses()
    assert abs(elements["N_NO3"] - 10) < 1e-10
    assert abs(elements["N_NH4"] - 2) < 1e-10
    assert abs(elements["P"] - 12 * 2 * mm["P"] / mm["P2O5"]) < 1e-10
    assert abs(elements["K"] - 36 * 2 * mm["K"] / mm["K2O"]) < 1e-10


def test_active_calculator_accepts_all_factory_identifiers(api_client):
    catalogue = api_client.get("/fertilizers").json()
    for row in catalogue:
        identity = row["chemical_catalogue_identity"]
        assert identity["catalogue_name"] == row["name"]
        original = {"liters": 1000, "fertilizers": [{"name": row["name"], "grams": 10}]}
        migrated = {"liters": 1000, "fertilizers": [{"name": identity["id"], "grams": 10}]}
        before = api_client.post("/calculate", json=original)
        after = api_client.post("/calculate", json=migrated)
        assert before.status_code == after.status_code == 200
        assert before.json() == after.json()


def test_stable_id_works_in_solver_and_saved_recipe(api_client):
    row = next(row for row in api_client.get("/fertilizers").json() if row["name"] == "KNO₃")
    identifier = row["chemical_catalogue_identity"]["id"]
    request = {
        "liters": 1000,
        "targets": {"K": 50},
        "fertilizers_allowed": [identifier],
        "fixed_grams": {identifier: 100},
        "fertilizer_prices_per_kg": {identifier: 10},
    }
    before = api_client.post("/solve", json=request)
    assert before.status_code == 200, before.text
    request["fertilizers_allowed"] = [row["name"]]
    request["fixed_grams"] = {row["name"]: 100}
    request["fertilizer_prices_per_kg"] = {row["name"]: 10}
    after = api_client.post("/solve", json=request)
    assert after.status_code == 200, after.text
    assert before.json()["fertilizers"] == after.json()["fertilizers"]
    assert before.json()["achieved_elements_mg_per_l"] == after.json()["achieved_elements_mg_per_l"]
    recipe = {"name": "Stable ID recipe", "liters": 1000, "fertilizers": [{"name": identifier, "grams": 100}]}
    saved = api_client.post("/recipes", json=recipe)
    assert saved.status_code == 200, saved.text
    reopened = api_client.get("/recipes/" + saved.json()["filename"])
    assert reopened.status_code == 200
    assert reopened.json()["fertilizers"] == [{"name": row["name"], "grams": 100}]


def test_mixed_identifier_and_name_cannot_duplicate_material(api_client):
    row = next(row for row in api_client.get("/fertilizers").json() if row["name"] == "KNO₃")
    response = api_client.post(
        "/calculate",
        json={
            "liters": 1000,
            "fertilizers": [
                {"name": row["name"], "grams": 10},
                {"name": row["chemical_catalogue_identity"]["id"], "grams": 10},
            ],
        },
    )
    assert response.status_code == 400
    assert "collision" in response.json()["detail"]


def test_saved_nutrient_solution_rejects_alias_collision(api_client):
    row = next(row for row in api_client.get("/fertilizers").json() if row["name"] == "KNO₃")
    response = api_client.post(
        "/nutrient-solutions",
        json={
            "name": "Alias collision",
            "targets_mg_per_l": {"K": 50},
            "fertilizers_allowed": [row["name"], row["chemical_catalogue_identity"]["id"]],
        },
    )
    assert response.status_code == 400
    assert "collision" in response.json()["detail"]


def test_renamed_factory_material_retains_persisted_identifier(api_client):
    from horticalc.data_io import load_fertilizers

    rows = api_client.get("/fertilizers").json()
    material = next(row for row in rows if row["name"] == "KNO₃")
    identifier = material["catalogue_id"]
    material["name"] = "Potassium nitrate — local label"
    response = api_client.put("/fertilizers", json=rows)
    assert response.status_code == 200, response.text
    bank = load_fertilizers()
    assert len(bank) == 79
    assert "KNO₃" not in bank
    assert bank[material["name"]].catalogue_id == identifier
    assert bank[material["name"]].comp == material["comp"]
    calculated = api_client.post(
        "/calculate",
        json={"liters": 1000, "fertilizers": [{"name": identifier, "grams": 10}]},
    )
    assert calculated.status_code == 200, calculated.text


def test_duplicate_persisted_factory_identifier_is_rejected(api_client):
    rows = api_client.get("/fertilizers").json()
    rows[1]["catalogue_id"] = rows[0]["catalogue_id"]
    response = api_client.put("/fertilizers", json=rows)
    assert response.status_code == 400
    assert "Duplicate fertilizer identifier" in response.json()["detail"]


def test_automatic_user_overlay_and_saved_recipe_migration(isolated_app_root):
    from horticalc import paths
    from horticalc.data_io import load_recipe, safe_load_yaml

    shipped = load_fertilizers()
    material = shipped["KNO₃"]
    identifier = material.catalogue_id
    user = paths.user_dir(isolated_app_root)
    overrides = paths.user_fertilizer_overrides_path(isolated_app_root)
    original_csv = "Düngername,Liquid,Gewicht,NO3,K2O,Information\nKNO₃,0,1,0.13,0.45,Preserve this note\n"
    overrides.write_text(original_csv, encoding="utf-8")
    disabled = paths.user_disabled_fertilizers_path(isolated_app_root)
    disabled.write_text("Yara Tera CALCINIT\n", encoding="utf-8")
    history = paths.user_solver_history_path(isolated_app_root)
    history.write_text('{"immutable":true}\n', encoding="utf-8")
    recipe_path = user / "recipes" / "old.yml"
    original_recipe = "liters: 1000\nfertilizers:\n- name: KNO₃\n  grams: 100\n"
    recipe_path.write_text(original_recipe, encoding="utf-8")
    bank = load_fertilizers()
    assert len(bank) == 78
    assert bank["KNO₃"].catalogue_id == identifier
    assert bank["KNO₃"].comp == {"NO3": 0.13, "K2O": 0.45}
    assert "Preserve this note" in overrides.read_text(encoding="utf-8")
    assert overrides.with_suffix(".csv.legacy-backup").read_text(encoding="utf-8") == original_csv
    assert disabled.read_text(encoding="utf-8") == shipped["Yara Tera CALCINIT"].catalogue_id + "\n"
    restored = load_recipe(recipe_path)
    assert restored["fertilizers"] == [{"name": "KNO₃", "grams": 100}]
    assert safe_load_yaml(recipe_path.read_text(encoding="utf-8"))["fertilizers"] == [
        {"name": identifier, "grams": 100}
    ]
    assert recipe_path.with_suffix(".yml.legacy-backup").read_text(encoding="utf-8") == original_recipe
    assert load_recipe(recipe_path) == restored
    assert not recipe_path.with_suffix(".yml.legacy-backup-2").exists()
    assert history.read_text(encoding="utf-8") == '{"immutable":true}\n'


def test_saved_recipe_reopens_after_factory_title_changes(api_client, isolated_app_root):
    from horticalc import paths
    from horticalc.data_io import safe_load_yaml

    rows = api_client.get("/fertilizers").json()
    material = next(row for row in rows if row["name"] == "KNO₃")
    identifier = material["catalogue_id"]
    recipe = {"name": "Stable recipe reopen", "liters": 1000, "fertilizers": [{"name": "KNO₃", "grams": 100}]}
    saved = api_client.post("/recipes", json=recipe)
    assert saved.status_code == 200, saved.text
    filename = saved.json()["filename"]
    file = paths.user_recipes_dir(isolated_app_root) / filename
    assert safe_load_yaml(file.read_text(encoding="utf-8"))["fertilizers"] == [{"name": identifier, "grams": 100}]
    material["name"] = "Potassium nitrate — updated display"
    updated = api_client.put("/fertilizers", json=rows)
    assert updated.status_code == 200, updated.text
    reopened = api_client.get("/recipes/" + filename)
    assert reopened.status_code == 200, reopened.text
    assert reopened.json()["fertilizers"] == [{"name": material["name"], "grams": 100}]
    calculated = api_client.post("/calculate", json=recipe)
    assert calculated.status_code == 200, calculated.text
