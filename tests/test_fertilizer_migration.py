import csv
import json
from dataclasses import replace
from pathlib import Path

import pytest

from horticalc import material_quality, stock_solubility
from horticalc.core import compute_solution
from horticalc.data_io import load_fertilizers, load_molar_masses, load_recipe, save_fertilizers
from horticalc.fertilizer_migration import (
    migrate_catalogue,
    migrate_identity_records,
    migrate_recipe_references,
    migrate_reference_records,
    prepare_factory_migration,
    prepare_user_migration,
)
from horticalc.material_quality import assay_fingerprint
from horticalc.stock_solutions import material_fingerprint, stock_material_solubility_evidence

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "src/horticalc"


def _inputs():
    data = json.loads((DATA / "material_identities.json").read_text(encoding="utf-8"))
    before = load_fertilizers(ROOT / "data/fertilizers.csv")
    mapping = data["chemical_catalogue_ids"]
    return data, before, mapping


def test_migration_preserves_exact_all_79_factory_rows():
    _, before, mapping = _inputs()
    after = migrate_catalogue(before, mapping)
    assert len(before) == len(after) == len(mapping) == 79
    assert set(after) == set(mapping.values())
    for name, row in before.items():
        assert after[mapping[name]] == replace(row, name=mapping[name])
    assert not set(after) & set(before)
    assert migrate_catalogue(after, mapping) == after


def test_migration_rejects_duplicate_and_already_present_identifiers():
    _, before, mapping = _inputs()
    first = next(iter(before))
    with pytest.raises(ValueError, match="collision"):
        migrate_catalogue(before, dict.fromkeys(before, "duplicate"))
    identifier = mapping[first]
    mixed = {**before, identifier: replace(before[first], name=identifier)}
    with pytest.raises(ValueError, match="collision"):
        migrate_catalogue(mixed, mapping)


def test_all_shipped_recipes_and_profiles_preserve_non_material_data():
    _, before, mapping = _inputs()
    after = migrate_catalogue(before, mapping)
    profiles = list((ROOT / "data/nutrient_solutions").glob("*.yml"))
    assert len(profiles) == 88
    for path in [*profiles, *(ROOT / "recipes").glob("*.yml")]:
        original = load_recipe(path)
        migrated = migrate_recipe_references(original, mapping, before, after)
        assert migrated.get("targets_mg_per_l") == original.get("targets_mg_per_l")
        assert migrated.get("source") == original.get("source")
        assert migrated.get("liters") == original.get("liters")
        for old, new in zip(original.get("fertilizers", []), migrated.get("fertilizers", []), strict=True):
            assert new == {**old, "name": mapping.get(old["name"], old["name"])}
        assert migrate_recipe_references(migrated, mapping, before, after) == migrated


def test_recipe_migrates_all_typed_references_without_reapproving_stale_fingerprint():
    _, before, mapping = _inputs()
    after = migrate_catalogue(before, mapping)
    names = list(before)[:2]
    first, second = names
    new_first, new_second = (mapping[name] for name in names)
    payload = {
        "name": first,
        "source": first,
        "fertilizers": [{"name": first, "grams": 10}],
        "fertilizers_allowed": names,
        "fixed_grams": {first: 10},
        "ph_adjuster_names": [first],
        "stock_solution": {
            "assignments": {first: "A", second: "B"},
            "material_fingerprints": {first: material_fingerprint(before[first]), second: "0" * 64},
        },
    }
    migrated = migrate_recipe_references(payload, mapping, before, after)
    assert migrated["name"] == migrated["source"] == first
    assert migrated["fertilizers"] == [{"name": new_first, "grams": 10}]
    assert migrated["fertilizers_allowed"] == [new_first, new_second]
    assert migrated["fixed_grams"] == {new_first: 10}
    assert migrated["ph_adjuster_names"] == [new_first]
    assert migrated["stock_solution"]["assignments"] == {new_first: "A", new_second: "B"}
    assert migrated["stock_solution"]["material_fingerprints"] == {
        new_first: material_fingerprint(after[new_first]),
        new_second: "0" * 64,
    }
    assert payload["fertilizers"][0]["name"] == first
    with pytest.raises(ValueError, match="collision"):
        migrate_recipe_references({"fixed_grams": {first: 1, new_first: 2}}, mapping, before, after)


def test_reference_migration_keeps_all_scientific_points_and_provenance():
    data, before, mapping = _inputs()
    after = migrate_catalogue(before, mapping)
    references = json.loads((DATA / "stock_solubility_reference.json").read_text(encoding="utf-8"))
    moved = migrate_reference_records(references, mapping, before, after)
    assert len(moved) == len(references) == 79
    for old, ref in references.items():
        new = moved[mapping[old]]
        assert {k: v for k, v in new.items() if k != "material_fingerprint"} == {
            k: v for k, v in ref.items() if k != "material_fingerprint"
        }
    identities = migrate_identity_records(data, mapping, before, after)
    assert set(identities["material_family_templates"]) == set(after)
    for old, link in data["reviewed_catalogue_links"].items():
        new = identities["reviewed_catalogue_links"][mapping[old]]
        assert new["identity_id"] == link["identity_id"]
        if link["assay_fingerprint"] == assay_fingerprint(before[old]):
            assert new["assay_fingerprint"] == assay_fingerprint(after[mapping[old]])
    assert len(identities["commercial_product_documents"]) == len(data["commercial_product_documents"])
    for original, migrated in zip(
        data["commercial_product_documents"], identities["commercial_product_documents"], strict=True
    ):
        assert {k: v for k, v in migrated.items() if k != "catalogue_id"} == original


def test_scientific_evidence_and_dose_equivalence_for_all_migrated_grades(monkeypatch):
    data, before, mapping = _inputs()
    after = migrate_catalogue(before, mapping)
    references = json.loads((DATA / "stock_solubility_reference.json").read_text(encoding="utf-8"))
    identities = migrate_identity_records(data, mapping, before, after)
    moved_references = migrate_reference_records(references, mapping, before, after)
    mm = load_molar_masses()

    def evaluate(bank):
        results = {}
        for name, material in bank.items():
            recipe = {"liters": 1000, "fertilizers": [{"name": name, "grams": 10}]}
            calc = compute_solution(recipe, bank, mm).to_dict()
            quality = material_quality.audit_material(material, mm)
            solubility = stock_material_solubility_evidence(material, mm)
            results[name] = (
                calc["fertilizer_elements_mg_per_l"],
                calc["fertilizer_oxides_mg_per_l"],
                quality["status"],
                quality["ion_forms"],
                quality["physical_approval"],
                quality["blocks_equilibrium"],
                quality["commercial_evidence"]["matching_document_ids"],
                solubility,
            )
        return results

    old_results = evaluate(before)
    monkeypatch.setattr(
        material_quality,
        "_catalogue",
        lambda: ({row["id"]: row for row in identities["identities"]}, identities["reviewed_catalogue_links"]),
    )
    monkeypatch.setattr(
        material_quality,
        "_family_catalogue",
        lambda: (identities["material_families"], identities["material_family_templates"]),
    )
    monkeypatch.setattr(
        material_quality,
        "_commercial_documents",
        lambda: {row["id"]: row for row in identities["commercial_product_documents"]},
    )
    monkeypatch.setattr(
        material_quality, "_theoretical_assay_references", lambda: identities["theoretical_assay_references"]
    )
    monkeypatch.setattr(
        material_quality, "_commercial_assay_reconciliations", lambda: identities["commercial_assay_reconciliations"]
    )
    monkeypatch.setattr(stock_solubility, "_references", lambda: moved_references)
    new_results = evaluate(after)
    for old_name, new_name in mapping.items():
        assert new_results[new_name] == old_results[old_name], old_name


def test_prepare_real_factory_files_preserves_source_and_target_bank(tmp_path):
    source_csv = ROOT / "data/fertilizers.csv"
    original_csv = source_csv.read_bytes()
    target = tmp_path / "candidate"
    report = prepare_factory_migration(ROOT, target)
    assert report["factory_records"] == report["reference_records"] == 79
    assert report["nutrient_profiles"] == 88
    assert report["recipes"] == 3
    assert report["activated"] is False
    assert len(report["changed_yaml_files"]) == 2
    assert source_csv.read_bytes() == original_csv
    _, before, mapping = _inputs()
    bank = load_fertilizers(target / "data/fertilizers.csv")
    assert bank == migrate_catalogue(before, mapping)
    with source_csv.open(encoding="utf-8", newline="") as stream:
        original_rows = list(csv.reader(stream))
    with (target / "data/fertilizers.csv").open(encoding="utf-8", newline="") as stream:
        migrated_rows = list(csv.reader(stream))
    assert migrated_rows[0] == original_rows[0]
    name_column = original_rows[0].index("Düngername")
    information_column = original_rows[0].index("Information")
    assert any(row[information_column] for row in original_rows[1:])
    for old, new in zip(original_rows[1:], migrated_rows[1:], strict=True):
        expected = list(old)
        expected[name_column] = mapping[old[name_column]]
        assert new == expected
    for path in (ROOT / "data/nutrient_solutions").glob("*.yml"):
        assert (target / "data/nutrient_solutions" / path.name).read_bytes() == path.read_bytes()
    for path in (target / "recipes").glob("*.yml"):
        recipe = load_recipe(path)
        assert all(row["name"] in bank for row in recipe.get("fertilizers", []))
    with pytest.raises(FileExistsError):
        prepare_factory_migration(ROOT, target)
    assert load_fertilizers(target / "data/fertilizers.csv") == bank


def test_prepare_user_migration_preserves_edited_assays_and_signed_history(tmp_path):
    _, before, mapping = _inputs()
    name = "KNO₃"
    identifier = mapping[name]
    edited = replace(before[name], comp={"NO3": 0.13, "K2O": 0.45})
    user = tmp_path / "user"
    (user / "recipes").mkdir(parents=True)
    (user / "nutrient_solutions").mkdir()
    save_fertilizers({name: edited}, user / "fertilizers_overrides.csv")
    (user / "fertilizers_disabled.txt").write_text(name + "\n", encoding="utf-8")
    (user / "solver_history.jsonl").write_text('{"legacy_snapshot":"KNO₃"}\n', encoding="utf-8")
    recipe = {"liters": 1000, "fertilizers": [{"name": name, "grams": 10}]}
    (user / "recipes/saved.yml").write_text(json.dumps(recipe), encoding="utf-8")
    target = tmp_path / "converted"
    report = prepare_user_migration(user, target, before, mapping)
    assert report["user_overrides"] == 1
    assert report["changed_yaml_files"] == ["recipes/saved.yml"]
    assert report["unmapped_user_records"] == []
    assert load_fertilizers(target / "fertilizers_overrides.csv") == {identifier: replace(edited, name=identifier)}
    assert load_recipe(target / "recipes/saved.yml")["fertilizers"] == [{"name": identifier, "grams": 10}]
    assert (target / "fertilizers_disabled.txt").read_text(encoding="utf-8") == identifier + "\n"
    assert (target / "solver_history.jsonl").read_bytes() == (user / "solver_history.jsonl").read_bytes()
    assert load_fertilizers(user / "fertilizers_overrides.csv") == {name: edited}
    assert load_recipe(user / "recipes/saved.yml") == recipe


def test_user_migration_refuses_unreconciled_legacy_catalogue(tmp_path):
    _, before, mapping = _inputs()
    user = tmp_path / "user"
    user.mkdir()
    original = user / "fertilizers.csv"
    original.write_text("legacy full catalogue", encoding="utf-8")
    target = tmp_path / "converted"
    with pytest.raises(ValueError, match="Reconcile legacy"):
        prepare_user_migration(user, target, before, mapping)
    assert not target.exists()
    assert original.read_text(encoding="utf-8") == "legacy full catalogue"
