import json
from dataclasses import replace
from pathlib import Path

import pytest

from horticalc import paths
from horticalc.data_io import (
    load_fertilizers,
    load_molar_masses,
    load_nutrient_solution_data,
    load_recipe,
    save_fertilizers,
)
from horticalc.material_quality import audit_material

ROOT = Path(__file__).resolve().parents[1]
LEGACY = ROOT / "tests/fixtures/legacy_catalogue"
MANIFEST = json.loads((ROOT / "data/greenhouse_catalogue_manifest.json").read_text(encoding="utf-8"))


def test_active_catalogue_is_exact_and_preserves_retained_grades(api_client):
    bank = load_fertilizers(ROOT / "data/fertilizers.csv")
    historical = load_fertilizers(LEGACY / "data/fertilizers.csv")
    assert len(bank) == 79
    assert set(bank) == set(MANIFEST["fertilizers"])
    assert set(historical) - set(bank) == set(MANIFEST["removed_fertilizers"])
    assert len(historical) - len(set(historical) & set(bank)) == 252
    corrected_acids = {
        "Phosphorsäure 15%",
        "Salpetersäure 38%",
        "Salpetersäure 5%",
        "Schwefelsäure 20%",
    }
    corrected_commercial = {
        "K+S EPSO Top Bittersalz 16-39",
        "Green House Feeding Ca-EDTA",
        "Yara Tera TENSO COCKTAIL",
        "Yara Tera KRISTA SOP",
        "Haifa Monokaliumphosphat MKP",
        "K+S soluMOP Kaliumchlorid 60",
        "Yara Tera KRISTA K PLUS",
    }
    corrected = corrected_acids | corrected_commercial
    # CatalogueId is newly stored metadata; every previous assay field must still match.
    assert len({material.catalogue_id for material in bank.values()}) == 79
    assert all(material.catalogue_id for material in bank.values())
    comparable = {name: replace(material, catalogue_id=None) for name, material in bank.items()}
    assert {name for name in set(bank) & set(historical) if comparable[name] != historical[name]} == corrected
    for name in set(bank) & set(historical) - corrected:
        assert comparable[name] == historical[name], name
    for name in corrected_acids:
        assert historical[name].weight_factor == 1
        assert bank[name].liquid and bank[name].solver_max_dose_per_l == 0
    response = api_client.get("/fertilizers")
    assert response.status_code == 200, response.text
    rows = {row["name"]: row for row in response.json()}
    assert set(rows) == set(bank)
    for name, row in rows.items():
        assert row["material_quality"]["name"] == name
        assert not row["material_quality"]["physical_approval"]
        assert row["solubility_evidence"]["status"] == "not_checked"
        assert not row["solubility_evidence"]["mixture_approved"]
    for element in ("Fe", "Mn", "Zn", "Cu"):
        assert any("EDTA" in name and material.comp.get(element, 0) > 0 for name, material in bank.items())
    assert any("EDDHA" in name and material.comp.get("Fe", 0) > 0 for name, material in bank.items())
    assert any("DTPA" in name and material.comp.get("Fe", 0) > 0 for name, material in bank.items())


def test_active_target_and_recipe_files_match_review_without_changing_targets(api_client):
    targets = ROOT / "data/nutrient_solutions"
    expected = set(MANIFEST["nutrient_solutions"])
    assert len(expected) == 88
    assert not MANIFEST["removed_nutrient_solutions"]
    assert expected == {path.name for path in (LEGACY / "data/nutrient_solutions").glob("*.yml")}
    assert {path.name for path in targets.glob("*.yml")} == expected
    assert {entry["filename"] for entry in api_client.get("/nutrient-solutions").json()} == expected
    for filename in expected:
        original = LEGACY / "data/nutrient_solutions" / filename
        assert (targets / filename).read_bytes() == original.read_bytes()
        profile = load_nutrient_solution_data(original)
        assert load_nutrient_solution_data(targets / filename) == profile
        response = api_client.get("/nutrient-solutions/" + filename.removesuffix(".yml"))
        assert response.status_code == 200, response.text
        assert response.json() == profile
    recipes = ROOT / "recipes"
    expected_recipes = set(MANIFEST["recipes"])
    assert len(expected_recipes) == 3
    assert {path.name for path in recipes.glob("*.yml")} == expected_recipes
    assert {entry["filename"] for entry in api_client.get("/recipes").json()} == expected_recipes - {"default.yml"}
    for filename in expected_recipes:
        recipe = load_recipe(recipes / filename)
        assert {entry["name"] for entry in recipe["fertilizers"]} <= set(MANIFEST["fertilizers"])


def test_new_materials_are_documented_without_inventing_ionic_identity(api_client):
    bank = load_fertilizers()
    mm = load_molar_masses()
    iron = bank["Haifa Micro Top Iron S Fe-DTPA 11%"]
    assert iron.comp["Fe"] == pytest.approx(0.11)
    assert audit_material(iron, mm)["commercial_evidence"]["matching_document_ids"] == ["haifa-micro-top-iron-s-11"]
    borax = bank["Na2B4O7·10H2O (theoretical)"]
    assert borax.comp["B"] == pytest.approx(4 * mm["B"] / 381.37)
    assert borax.comp["Na2O"] == pytest.approx(mm["Na2O"] / 381.37)
    koh = bank["Potassium hydroxide 45% (Sigma 417661)"]
    assert koh.liquid and koh.weight_factor == pytest.approx(1.456)
    response = api_client.post(
        "/calculate",
        json={"liters": 1000, "fertilizers": [{"name": iron.name, "grams": 10}]},
    )
    assert response.status_code == 200, response.text
    assert response.json()["fertilizer_elements_mg_per_l"]["Fe"] == pytest.approx(1.1)


def test_removed_material_is_not_silently_resolved(api_client):
    name = "Agrolution Special 313 14-7-14+14CaO+TE"
    response = api_client.post("/calculate", json={"liters": 10, "fertilizers": [{"name": name, "grams": 10}]})
    assert response.status_code >= 400, response.text
    assert name in response.text


@pytest.mark.parametrize("name", MANIFEST["fertilizers"])
@pytest.mark.parametrize(
    ("mode", "tank_ids", "assigned"),
    [("direct", "", None), ("ab", "AB", "B"), ("multi", "ABCDEFGHIJKL", "L")],
)
def test_each_active_product_calculates_and_reconstructs_in_delivery_modes(api_client, name, mode, tank_ids, assigned):
    material = load_fertilizers()[name]
    recipe = {"liters": 1000, "fertilizers": [{"name": name, "grams": 10}]}
    response = api_client.post("/calculate", json=recipe)
    assert response.status_code == 200, response.text
    result = response.json()
    balance = result["contribution_balance"]
    assert balance["balanced"]
    source = balance["material_sources"][name]
    assert source["product_mass_g"] == pytest.approx(10 * material.weight_factor)
    assert source["dose_unit"] == ("mL" if material.liquid else "g")
    assert result["fertilizer_elements_mg_per_l"]
    stock = api_client.post(
        "/stock-solutions/plan",
        json={
            "recipe": recipe,
            "settings": {
                "schema_version": 2,
                "mode": mode,
                "tanks": {tank: {"liters": 10, "factor": 100} for tank in tank_ids},
                "assignments": {name: assigned} if assigned else {},
            },
        },
    )
    assert stock.status_code == 200, stock.text
    plan = stock.json()
    assert plan["complete"]
    assert plan["mode"] == mode
    assert list(plan["settings"]["tanks"]) == list(tank_ids)
    assert [tank["id"] for tank in plan["tanks"]] == ([assigned] if assigned else [])
    item = plan["ingredients"][0]
    assert item["name"] == name
    assert item["unit"] == source["dose_unit"]
    assert item["recipe_amount"] == pytest.approx(10)
    if assigned:
        stock_item = plan["tanks"][0]["ingredients"][0]
        assert stock_item["name"] == name
        assert stock_item["reconstructed_batch_amount"] == pytest.approx(10)
        assert stock_item["solubility"]["mixture_approved"] is False
    else:
        assert item["assignment"] == "separate"
        assert plan["delivery"]["stock_injected_liters"] == 0
        assert plan["delivery"]["direct_liquid_liters"] == pytest.approx(0.01 if material.liquid else 0)
    assert not plan["precipitation_chemistry"]["recipe_linked"]["physical_approval"]
    assert plan["final_solution"]["fertilizer_elements_mg_per_l"] == pytest.approx(
        result["fertilizer_elements_mg_per_l"]
    )


@pytest.mark.parametrize("serialized", [False, True])
def test_upgrade_does_not_restore_retired_factory_rows_but_preserves_user_assay(isolated_app_root, serialized):
    historical_path = LEGACY / "data/fertilizers.csv"
    old = load_fertilizers(historical_path)
    active = load_fertilizers(ROOT / "data/fertilizers.csv")
    edited_name = MANIFEST["removed_fertilizers"][0]
    edited = replace(old[edited_name], solver_max_dose_per_l=0.123)
    legacy_path = paths.user_fertilizers_path(isolated_app_root)
    legacy_path.parent.mkdir(parents=True, exist_ok=True)
    if serialized:
        old[edited_name] = edited
        save_fertilizers(old, legacy_path)
    else:
        legacy_path.write_bytes(historical_path.read_bytes())
    original = legacy_path.read_bytes()
    migrated = load_fertilizers()
    assert set(migrated) == set(active) | ({edited_name} if serialized else set())
    if serialized:
        assert migrated[edited_name].solver_max_dose_per_l == pytest.approx(0.123)
        assert migrated[edited_name].comp == pytest.approx(edited.comp)
    assert not legacy_path.exists()
    assert legacy_path.with_suffix(".csv.legacy-backup").read_bytes() == original


@pytest.mark.parametrize(
    ("name", "document", "nitrogen", "phosphate", "potash", "fixed_only"),
    [
        ("Haifa Poly-Feed 20-20-20+ME (documented grade)", "haifa-polyfeed-20-20-20-me", 200, 200, 200, False),
        ("YaraTera KRISTALON YELLOW 13-40-13 (UK)", "yara-kristalon-yellow-uk-134013", 130, 400, 130, False),
        ("ICL Solinure Red 12-12-36+TE (2902.03.25)", "icl-solinure-red-2902", 120, 120, 360, False),
        ("ICL Nova PeKacid 0-60-20", "icl-nova-pekacid-06020", 0, 600, 200, False),
        ("AgSil 16H potassium silicate (declared total SiO2)", "agsil-16h-label-32-52", 0, 0, 320, True),
        ("Kimia Kood Pars 20-20-20 EDTA (IR)", "ir-kimia-kood-pars-kg201001000", 200, 200, 200, False),
        ("Agroland Syntho 10-52-10 (IR; mineral assay only)", "ir-agroland-syntho-105210", 100, 520, 100, True),
        ("Agroland Syntho 12-12-36 (IR; mineral assay only)", "ir-agroland-syntho-121236", 120, 120, 360, True),
        ("Perinova NPK 20-20-20+TE (IR 06320)", "ir-perinova-06320", 200, 200, 200, False),
        ("Perinova NPK 10-52-10+TE (IR 57912)", "ir-perinova-57912", 100, 520, 100, False),
        ("Perinova NPK 12-12-36+TE (IR 60369)", "ir-perinova-60369", 120, 120, 360, False),
    ],
)
def test_selected_grades_match_document_and_actual_calculation(
    api_client, name, document, nitrogen, phosphate, potash, fixed_only
):
    material = load_fertilizers()[name]
    evidence = audit_material(material, load_molar_masses())["commercial_evidence"]
    assert document in evidence["matching_document_ids"]
    result = api_client.post("/calculate", json={"liters": 1, "fertilizers": [{"name": name, "grams": 1}]})
    assert result.status_code == 200, result.text
    data = result.json()
    assert data["elements_mg_per_l"]["N_total"] == pytest.approx(nitrogen)
    assert data["oxides_mg_per_l"]["P2O5"] == pytest.approx(phosphate)
    assert data["oxides_mg_per_l"]["K2O"] == pytest.approx(potash)
    assert (material.solver_max_dose_per_l == 0) is fixed_only
    if name.startswith("AgSil"):
        assert data["oxides_mg_per_l"]["SiO2"] == pytest.approx(520)


@pytest.mark.parametrize(
    ("name", "no3", "nh4", "urea"),
    [
        ("Perinova NPK 20-20-20+TE (IR 06320)", 46, 54, 100),
        ("Perinova NPK 10-52-10+TE (IR 57912)", 14, 86, 0),
        ("Perinova NPK 12-12-36+TE (IR 60369)", 101, 19, 0),
    ],
)
def test_iran_manufacturer_assays_preserve_nitrogen_forms_and_trace_elements(api_client, name, no3, nh4, urea):
    response = api_client.post("/calculate", json={"liters": 1, "fertilizers": [{"name": name, "grams": 1}]})
    assert response.status_code == 200, response.text
    elements = response.json()["fertilizer_elements_mg_per_l"]
    for key, value in {
        "N_NO3": no3,
        "N_NH4": nh4,
        "N_UREA": urea,
        "Fe": 1,
        "Zn": 0.5,
        "Mn": 0.2,
        "Cu": 0.2,
        "B": 0.1,
        "Mo": 0.02,
    }.items():
        assert elements.get(key, 0) == pytest.approx(value)
