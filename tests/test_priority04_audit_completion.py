from dataclasses import replace

import pytest

from horticalc.data_io import Fertilizer, load_fertilizers, load_molar_masses, save_fertilizers
from horticalc.material_quality import _document_assay_bounds, audit_material


def test_csv_rejects_impossible_elemental_mass(tmp_path):
    path = tmp_path / "fertilizers.csv"
    path.write_text("Duengername,Liquid,Gewicht,NO3,NH4\nInvalid,0,1,0.7,0.6\n", encoding="utf-8")
    with pytest.raises(ValueError, match="100 percent"):
        load_fertilizers(path)


def test_save_rejects_impossible_assay_before_touching_file(tmp_path):
    path = tmp_path / "fertilizers.csv"
    original = "Duengername,Liquid,Gewicht,NO3\nOriginal,0,1,0.1\n"
    path.write_text(original, encoding="utf-8")
    invalid = Fertilizer("Invalid", False, 1, {"NO3": 0.7, "NH4": 0.6})
    with pytest.raises(ValueError, match="100 percent"):
        save_fertilizers({invalid.name: invalid}, path)
    assert path.read_text(encoding="utf-8") == original


def test_persistence_accepts_oxide_equivalent_above_one(tmp_path):
    path = tmp_path / "fertilizers.csv"
    material = Fertilizer("Example", False, 1, {"P2O5": 1.2})
    save_fertilizers({material.name: material}, path)
    assert load_fertilizers(path)[material.name] == material


def test_document_equivalent_sulfur_bases_cannot_be_double_counted():
    with pytest.raises(ValueError, match="Duplicate document assay basis"):
        _document_assay_bounds(
            {
                "SO3": {"nominal": 20, "minimum": 19},
                "SO4": {"nominal": 24, "maximum": 25},
            },
            load_molar_masses(),
        )


def test_document_bounds_keep_independent_nitrogen_forms():
    mm = load_molar_masses()
    _, bounds = _document_assay_bounds(
        {
            "NH4": {"nominal": 1.1, "maximum": 1.6},
            "NO3": {"nominal": 14.4, "minimum": 13.5},
            "CaO": {"nominal": 26.5, "minimum": 25.2},
        },
        mm,
    )
    assert bounds["N_NH4"] == {"minimum": None, "maximum": 1.6}
    assert bounds["N_NO3"] == {"minimum": 13.5, "maximum": None}
    assert bounds["Ca"]["minimum"] == pytest.approx(25.2 * mm["Ca"] / mm["CaO"])


def test_manufacturer_gg_limits_and_bulk_density_are_not_lot_assay():
    material = load_fertilizers()["Haifa Cal GG Calciumnitrat 15,5% N, 26,5% CaO"]
    mm = load_molar_masses()
    result = audit_material(material, mm)
    doc = next(d for d in result["commercial_evidence"]["documents"] if d["id"] == "haifa-cal-gg-155-265")
    assert doc["analysis"]["NO3"]["minimum"] == 13.5
    assert doc["analysis"]["NH4"]["maximum"] == 1.6
    assert doc["analysis"]["CaO"]["minimum"] == 25.2
    assert doc["total_nitrogen_specification_percent"]["minimum"] == 14.6
    assert doc["bulk_density_g_per_ml"] == 1.1
    assert doc["product_density_g_per_ml"] is None
    assert doc["insoluble_matter_maximum_percent"] == 0.1
    assert not result["physical_approval"]
    assert material.comp["NO3"] == 0.144
    changed = replace(material, comp={**material.comp, "CaO": 0.26})
    assert not audit_material(changed, mm)["commercial_evidence"]["matching_document_ids"]


def test_magnisal_hydration_is_documented_not_batch_verified():
    material = load_fertilizers()["Haifa MAG Magnesiumnitrat 11-0-0+16MgO"]
    result = audit_material(material, load_molar_masses())
    doc = next(d for d in result["commercial_evidence"]["documents"] if d["id"] == "haifa-magnisal-11-16")
    assert doc["hydration"] == "hexahydrate"
    assert doc["insoluble_matter_maximum_percent"] == 0.1
    assert doc["purity_percent"] is None
    assert not result["physical_approval"]


def test_catalogue_load_reads_molar_masses_once(monkeypatch, tmp_path):
    import horticalc.data_io as data_io

    mm = load_molar_masses()
    calls = []

    def recorded_load():
        calls.append(True)
        return mm

    monkeypatch.setattr(data_io, "load_molar_masses", recorded_load)
    path = tmp_path / "fertilizers.csv"
    path.write_text(
        "Duengername,Liquid,Gewicht,P2O5,K2O\nA,0,1,0.2,0.3\nB,0,1,0.3,0.2\n",
        encoding="utf-8",
    )
    assert len(load_fertilizers(path)) == 2
    assert len(calls) == 1


def test_reci_specifications_are_two_sided_and_sodium_is_only_a_limit():
    bank = load_fertilizers()
    material = bank["Kaliumnitrat Multi-K RECI 13,5 - 0 - 46,5"]
    mm = load_molar_masses()
    result = audit_material(material, mm)
    doc = next(d for d in result["commercial_evidence"]["documents"] if d["id"] == "haifa-multik-reci-13-5-46-5")
    assert doc["elemental_specification_bounds_percent"]["N_NO3"] == {"minimum": 13.1, "maximum": 13.8}
    assert doc["elemental_specification_bounds_percent"]["K"]["minimum"] == pytest.approx(
        46.2 * 2 * mm["K"] / mm["K2O"]
    )
    assert doc["elemental_specification_bounds_percent"]["K"]["maximum"] == pytest.approx(
        46.7 * 2 * mm["K"] / mm["K2O"]
    )
    assert doc["impurity_limits"]["Na"]["maximum_mg_per_kg"] == 300
    assert "Na2O" not in material.comp


def test_declared_raw_materials_and_chelation_do_not_approve_blend():
    bank = load_fertilizers()
    mm = load_molar_masses()
    poly = bank["Haifa Poly-Feed 20-20-20+ME (documented grade)"]
    report = audit_material(poly, mm)
    doc = next(d for d in report["commercial_evidence"]["documents"] if d["id"] == "haifa-polyfeed-20-20-20-me")
    assert {"potassium nitrate", "monoammonium phosphate", "urea"} <= set(doc["declared_primary_sources"])
    assert not doc["primary_sources_are_complete"]
    assert doc["declared_chelates"]["Fe"]["ligand"] == "EDTA"
    assert doc["declared_chelates"]["Fe"]["counterion"] is None
    assert report["blocks_equilibrium"]
    assert report["ion_forms"] is None


def test_disodium_chelate_does_not_invent_sodium_assay():
    material = load_fertilizers()["Phygenera Zn-EDTA 14.5%"]
    report = audit_material(material, load_molar_masses())
    doc = next(d for d in report["commercial_evidence"]["documents"] if d["id"] == "phygenera-zn-edta-minimum-145")
    assert doc["declared_chelates"]["Zn"]["counterion_count_per_complex"] == 2
    assert doc["declared_chelates"]["Zn"]["counterion_mass_percent"] is None
    assert doc["impurity_limits"]["Pb"]["maximum_mg_per_kg"] == 50
    assert "Na2O" not in material.comp
    assert report["blocks_equilibrium"]
