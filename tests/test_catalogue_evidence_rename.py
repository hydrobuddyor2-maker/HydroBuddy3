from dataclasses import replace

from horticalc.core import compute_solution
from horticalc.data_io import load_fertilizers, load_molar_masses
from horticalc.material_quality import audit_material, chemical_catalogue_identity, material_family
from horticalc.stock_solutions import (
    StockSettings,
    StockTank,
    StockWater,
    plan_stock_solutions,
    stock_material_solubility_evidence,
)


def test_all_79_factory_renames_preserve_exact_scientific_evidence_and_doses():
    bank = load_fertilizers()
    mm = load_molar_masses()
    assert len(bank) == 79
    for name, material in bank.items():
        renamed = replace(material, name=f"Renamed {material.catalogue_id}")
        before = audit_material(material, mm)
        after = audit_material(renamed, mm)
        assert before["name"] == name
        assert after["name"] == renamed.name
        assert {k: v for k, v in before.items() if k not in {"name", "assay_fingerprint"}} == {
            k: v for k, v in after.items() if k not in {"name", "assay_fingerprint"}
        }, name
        assert material_family(material) == material_family(renamed), name
        assert chemical_catalogue_identity(material)["label"] == chemical_catalogue_identity(renamed)["label"], name
        assert stock_material_solubility_evidence(material, mm) == stock_material_solubility_evidence(renamed, mm), name
        original = compute_solution(
            {"liters": 1000, "fertilizers": [{"name": name, "grams": 10}]}, {name: material}, mm
        )
        revised = compute_solution(
            {"liters": 1000, "fertilizers": [{"name": renamed.name, "grams": 10}]}, {renamed.name: renamed}, mm
        )
        assert original.elements_mg_l == revised.elements_mg_l, name


def test_renamed_material_uses_its_id_not_another_factory_title_and_rejects_edited_assay():
    bank = load_fertilizers()
    mm = load_molar_masses()
    nitrate = bank["KNO₃"]
    # A title alone cannot attach the other product's evidence.
    renamed = replace(nitrate, name="Yara Tera CALCINIT")
    quality = audit_material(renamed, mm)
    assert quality["status"] == "identity_compatible"
    assert quality["ion_forms"] == {"K+": 1, "NO3-": 1}
    assert material_family(renamed)["id"] == "potassium_nitrate"
    assert quality["commercial_evidence"] == audit_material(nitrate, mm)["commercial_evidence"]
    edited = replace(renamed, comp={**renamed.comp, "K2O": renamed.comp["K2O"] - 0.01})
    changed = audit_material(edited, mm)
    assert changed["status"] == "identity_unbound"
    assert changed["blocks_equilibrium"]
    assert chemical_catalogue_identity(edited)["formula"] is None
    assert stock_material_solubility_evidence(edited, mm)["reason"] == "product_analysis_mismatch"


def test_renamed_material_real_tank_keeps_existing_reference_screen():
    bank = load_fertilizers()
    mm = load_molar_masses()
    nitrate = bank["KNO₃"]
    renamed = replace(nitrate, name="Renamed nitrate")
    reports = []
    for material in (nitrate, renamed):
        settings = StockSettings(
            mode="ab",
            tanks={
                "A": StockTank(liters=10, factor=100, preparation_water_mass_kg=10, preparation_water_liters=10),
                "B": StockTank(liters=10, factor=100),
            },
            assignments={material.name: "A"},
        )
        plan = plan_stock_solutions(
            {"liters": 1000, "fertilizers": [{"name": material.name, "grams": 100}]},
            StockWater(mg_per_l={"K": 30}),
            settings,
            {material.name: material},
            mm,
        )
        assert plan["complete"]
        reports.append(plan["ingredients"][0]["solubility"])
    assert reports[0] == reports[1]
