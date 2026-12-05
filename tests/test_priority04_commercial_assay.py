from dataclasses import replace
from pathlib import Path

import pytest

from horticalc.data_io import load_fertilizers, load_molar_masses
from horticalc.material_quality import audit_material, reference_identities, validate_identity_declaration

CALCINIT = "Yara Tera CALCINIT"
SOP = "Haifa SOP Bio Kaliumsulfat wasserlöslich 0-0-52"
MAP = "Yara Tera KRISTA MAP"


def test_sop_sulfur_is_converted_in_correct_direction(api_client):
    mm = load_molar_masses()
    response = api_client.post("/calculate", json={"liters": 1000, "fertilizers": [{"name": SOP, "grams": 1000}]})
    assert response.status_code == 200, response.text
    assert response.json()["fertilizer_elements_mg_per_l"]["S"] == pytest.approx(450 * mm["S"] / mm["SO3"])
    audit = audit_material(load_fertilizers()[SOP], mm)
    assert audit["commercial_evidence"]["matching_document_ids"] == ["haifa-sop-bio-52-45"]


def test_commercial_grades_do_not_share_document_identity():
    bank = load_fertilizers()
    mm = load_molar_masses()
    german = bank[CALCINIT]
    british = replace(german, comp={**german.comp, "CaO": 0.263})
    for material, doc in ((german, "yara-calcinit-de-26"), (british, "yara-calcinit-uk-26-3")):
        evidence = audit_material(material, mm)["commercial_evidence"]
        assert evidence["matching_document_ids"] == [doc]
        assert evidence["selected_document_id"] is None
        declared = replace(material, chemistry_identity={"product_document_id": doc, "source": "supplier document"})
        audit = audit_material(declared, mm)
        assert audit["commercial_evidence"]["selected_document_id"] == doc
        assert audit["ion_forms"] is None
        assert audit["blocks_equilibrium"]
    wrong = replace(german, chemistry_identity={"product_document_id": "yara-calcinit-uk-26-3", "source": "test"})
    assert audit_material(wrong, mm)["status"] == "identity_unbound"


def test_document_bounds_are_not_invented_and_map_is_not_pure_salt():
    bank = load_fertilizers()
    mm = load_molar_masses()
    name = "Haifa MAG Magnesiumnitrat 11-0-0+16MgO"
    doc = audit_material(bank[name], mm)["commercial_evidence"]["documents"][0]
    assert doc["elemental_specification_bounds_percent"]["N_NO3"] == {"minimum": 10.5, "maximum": None}
    assert doc["elemental_specification_bounds_percent"]["Mg"]["minimum"] == pytest.approx(15.6 * mm["Mg"] / mm["MgO"])
    assert doc["complete_two_sided_bounds"] == []
    audit = audit_material(bank[MAP], mm)
    assert audit["commercial_evidence"]["matching_document_ids"] == ["yara-krista-map-uk-12-61"]
    assert audit["identity_id"] is None
    with pytest.raises(ValueError, match="Unknown commercial product document"):
        validate_identity_declaration({"product_document_id": "unregistered", "source": "test"})


def test_borax_reference_is_not_boric_acid_or_an_active_commercial_grade():
    references = {row["id"]: row for row in reference_identities()}
    borax = references["idn-borax-decahydrate"]
    assert borax["hydration"] == "decahydrate"
    assert borax["ion_forms"]["Na+"] == 2
    assert borax["theoretical_analysis"]["B"] == pytest.approx(11.338387628520586)
    audit = audit_material(load_fertilizers()["H₃BO₃"], load_molar_masses())
    assert audit["identity_id"] != borax["id"]
    assert "Na+" not in audit["ion_forms"]


@pytest.mark.parametrize(
    "name,so3_percent",
    [
        ("Compo Basfoliar Ferro Top SL 15+0+0(+4+8)", 10),
        ("Compo Hakaphos Amarillo 17-5-19(+1,5)", 23),
        ("Compo Hakaphos Basis3 3-15-36(+4)", 22.5),
        ("Compo Hakaphos Basis5 5-20-30(+5)", 16.3),
        ("Compo Hakaphos Blau 15-10-15(+2)", 30),
        ("Compo Hakaphos Grün 20-5-10(+2)", 27),
        ("Compo Hakaphos Rot 8-12-24(+4)", 31),
        ("Compo Hakaphos Soft Elite 24-6-12(+2)", 4),
        ("Compo Hakaphos Soft Naranja 15-5-30(+2)", 10),
        ("Compo Hakaphos Soft Novell 11-11-30(+3)", 12.5),
        ("Compo Hakaphos Soft16-8-22(+3) Spezial", 12.5),
        ("Compo Hakaphos Basis 2 3-6-40(+4)", 31.3),
        ("Compo Hakaphos Soft Ultra 18-8-18(+3)", 6.5),
        ("K+S soluSOP 52 Kaliumsulfat 52 (+54)", 45),
        ("Universol Basis 4-19-35+4.1MgO+TE", 18),
        ("Universol Blau 18-11-18+2.5MgO+TE", 8.3),
        ("Universol Grün 23-6-10+2.7MgO+TE", 9.4),
        ("Universol Hard Water 211 23-10-10+2MgO+TE", 4),
        ("Universol Hard Water 225 11-10-28+2MgO+TE", 17.2),
        ("Universol Orange 16-5-25+3.4MgO+TE", 11),
        ("Universol Special 127 5-10-36+5MgO+TE", 18.8),
        ("Universol Violett 10-10-31+3.3MgO+TE", 15.5),
        ("Universol Yellow 12-30-12+2.2MgO+TE", 15),
    ],
)
def test_recorded_so3_declarations_preserve_sulfur_mass(name, so3_percent):
    historical = load_fertilizers(Path(__file__).parent / "fixtures/legacy_catalogue/data/fertilizers.csv")
    active = load_fertilizers()
    mm = load_molar_masses()
    materials = [historical[name]]
    if name in active:
        materials.append(active[name])
    for material in materials:
        assert material.comp["SO4"] == pytest.approx(so3_percent / 100 * mm["SO4"] / mm["SO3"])
        audit = audit_material(material, mm)
        assert audit["elemental_analysis_percent"]["S"] == pytest.approx(so3_percent * mm["S"] / mm["SO3"])


def test_mkp_dry_and_label_evidence_does_not_invent_chloride():
    name = "Haifa Monokaliumphosphat MKP"
    historical = load_fertilizers(Path(__file__).parent / "fixtures/legacy_catalogue/data/fertilizers.csv")[name]
    material = load_fertilizers()[name]
    audit = audit_material(material, load_molar_masses())
    assert historical.comp["Cl"] == pytest.approx(0.005)
    assert not material.comp.get("Cl")
    assert audit["commercial_reconciliation"]["unquantified_fields"] == ["Cl"]
    evidence = audit["commercial_evidence"]
    assert evidence["matching_document_ids"] == ["haifa-mkp-52-34"]
    docs = {row["id"]: row for row in evidence["documents"]}
    assert docs["haifa-mkp-technical-dry"]["expected_bank_mass_fractions"] is None
    assert docs["haifa-mkp-technical-dry"]["impurity_limits"]["Cl"]["maximum_mg_per_kg"] == 100


def test_solunop_potassium_matches_declared_grade(api_client):
    name = "K+S soluNOP NK 13.5 (+46)"
    mm = load_molar_masses()
    material = load_fertilizers()[name]
    assert material.comp["K2O"] == pytest.approx(0.46)
    assert audit_material(material, mm)["commercial_evidence"]["matching_document_ids"] == ["ks-solunop-13-5-46"]
    response = api_client.post("/calculate", json={"liters": 1000, "fertilizers": [{"name": name, "grams": 1000}]})
    assert response.status_code == 200, response.text
    assert response.json()["fertilizer_elements_mg_per_l"]["K"] == pytest.approx(460 * 2 * mm["K"] / mm["K2O"])


@pytest.mark.parametrize(
    ("name", "document", "matches"),
    [
        ("Biolchim Eisenchelat Fe EDDHA 6%", "biolchim-keliron-eddha-6", True),
        ("Biolchim Eisenchelat Fe EDTA 13%", "biolchim-fe-edta-13", True),
        ("Biolchim Kupferchelat Cu EDTA 15%", "biolchim-cu-edta-15", True),
        ("Biolchim Manganchelat Mn EDTA 13%", "biolchim-mn-edta-13", True),
        ("Biolchim Zinkchelat Zn EDTA 15%", "biolchim-zn-edta-15", True),
        ("Compo Fetrilon 13", "compo-fetrilon-13-edta", True),
        ("Compo Fetrilon Combi 1", "compo-fetrilon-combi1", True),
        ("Phygenera Cu-EDTA 15%", "phygenera-cu-edta-typical-148", False),
        ("Phygenera Mn-EDTA 13%", "phygenera-mn-edta-typical-128", False),
        ("Phygenera Zn-EDTA 14.5%", "phygenera-zn-edta-typical-148", False),
        ("Phygenera Natriummolybdat-Dihydrat 39.65%", "phygenera-sodium-molybdate-dihydrate", True),
        ("Green House Feeding Ca-EDTA", "ghf-calcium-edta-9-ca", True),
        ("Haifa Cal GG Calciumnitrat 15,5% N, 26,5% CaO", "haifa-cal-gg-155-265", True),
        ("K+S soluMAP NP 12+61", "ks-solumap-12-61", False),
        ("K+S soluMKP PK 51,5-34", "ks-solumkp-52-34", False),
        ("K+S soluMOP Kaliumchlorid 60", "ks-solumop-60", False),
        ("Yara Tera KRISTA K PLUS", "yara-krista-k-plus-de-135-46", True),
        ("Yara Tera KRISTA MAG", "yara-krista-mag-de-11-15", True),
        ("Yara Tera KRISTA SOP", "yara-krista-sop-uk-51-45", False),
        ("Yara Tera TENSO COCKTAIL", "yara-tenso-cocktail-de", True),
    ],
)
def test_manufacturer_declarations_preserve_grade_boundaries(name, document, matches):
    material = load_fertilizers()[name]
    result = audit_material(material, load_molar_masses())
    evidence = result["commercial_evidence"]
    candidate = next(row for row in evidence["documents"] if row["id"] == document)
    assert candidate["assay_matches"] is matches
    assert (document in evidence["matching_document_ids"]) is matches
    assert evidence["selected_document_id"] is None
    assert candidate["source"].startswith("https://")
    assert result["physical_approval"] is False


def test_phygenera_minimum_is_not_typical_assay():
    material = load_fertilizers()["Phygenera Zn-EDTA 14.5%"]
    evidence = audit_material(material, load_molar_masses())["commercial_evidence"]
    doc = evidence["documents"][0]
    assert material.comp["Zn"] == pytest.approx(0.145)
    assert doc["analysis"]["Zn"] == {"nominal": 14.8, "minimum": 14.5, "maximum": None}
    assert not doc["assay_matches"]
    assert doc["complete_two_sided_bounds"] == []


def test_tenso_molybdenum_restored_and_historical_assay_preserved():
    name = "Yara Tera TENSO COCKTAIL"
    historical = load_fertilizers(Path(__file__).parent / "fixtures/legacy_catalogue/data/fertilizers.csv")[name]
    material = load_fertilizers()[name]
    mm = load_molar_masses()
    assert not historical.comp.get("Mo")
    assert audit_material(historical, mm)["commercial_evidence"]["status"] == "assay_differs_from_documents"
    assert material.comp["Mo"] == pytest.approx(0.0013)
    assert audit_material(material, mm)["commercial_evidence"]["matching_document_ids"] == ["yara-tenso-cocktail-de"]


def test_all_active_materials_have_auditable_evidence(api_client):
    response = api_client.get("/fertilizers")
    assert response.status_code == 200, response.text
    rows = response.json()
    assert len(rows) == 79
    for row in rows:
        quality = row["material_quality"]
        assert (
            quality["commercial_evidence"]["documents"] or quality["identity_id"] or quality["theoretical_evidence"]
        ), row["name"]
        assert not quality["physical_approval"]


@pytest.mark.parametrize(
    ("name", "density", "column", "acid_fraction", "molar_mass", "numerator"),
    [
        ("Phosphorsäure 15%", 1.082, "P2O5", 0.15, 97.9952, 141.9445 / 2),
        ("Salpetersäure 38%", 1.2335, "NO3", 0.38, 63.01284, 14.0067),
        ("Salpetersäure 5%", 1.02563, "NO3", 0.05, 63.01284, 14.0067),
        ("Schwefelsäure 20%", 1.139, "SO4", 0.20, 98.07848, 96.0626),
    ],
)
def test_nominal_acid_assay_is_mass_based_and_not_automatic(
    name, density, column, acid_fraction, molar_mass, numerator
):
    material = load_fertilizers()[name]
    assert material.weight_factor == density
    assert material.solver_max_dose_per_l == 0
    assert material.comp[column] == pytest.approx(acid_fraction * numerator / molar_mass, rel=5e-5)
    evidence = audit_material(material, load_molar_masses())["theoretical_evidence"]
    assert evidence["status"] == "reference_consistent"
    assert evidence["density_temperature_c"] == 20
    assert evidence["lot_verified"] is False
    assert not audit_material(material, load_molar_masses())["physical_approval"]


def test_theoretical_reference_does_not_substitute_for_edited_assay():
    material = load_fertilizers()["ZnSO₄·7H₂O"]
    mm = load_molar_masses()
    original = audit_material(material, mm)["theoretical_evidence"]
    assert original["status"] == "reference_consistent"
    edited = replace(material, comp={**material.comp, "Zn": 0.1})
    evidence = audit_material(edited, mm)["theoretical_evidence"]
    assert evidence["status"] == "assay_differs_from_reference"
    assert evidence["lot_verified"] is False
    assert edited.comp["Zn"] == 0.1


@pytest.mark.parametrize(
    ("name", "document"),
    [
        ("K+S EPSO Top Bittersalz 16-39", "ks-epso-top-16-32-5"),
        ("Phygenera Cu-EDTA 15%", "phygenera-cu-edta-label-15"),
        ("Phygenera Mn-EDTA 13%", "phygenera-mn-edta-label-13"),
        ("Phygenera Zn-EDTA 14.5%", "phygenera-zn-edta-minimum-145"),
        ("Green House Feeding Ca-EDTA", "ghf-calcium-edta-9-ca"),
        ("K+S soluMAP NP 12+61", "ks-solumap-distributor-118-61"),
        ("K+S soluMKP PK 51,5-34", "ks-solumkp-distributor-515-34"),
        ("Yara Tera TENSO COCKTAIL", "yara-tenso-cocktail-de"),
        ("Yara Tera KRISTA SOP", "yara-krista-sop-ua-52-45"),
        ("Haifa Monokaliumphosphat MKP", "haifa-mkp-52-34"),
        ("K+S soluMOP Kaliumchlorid 60", "ks-solumop-60"),
        ("Yara Tera KRISTA K PLUS", "yara-krista-k-plus-de-135-46"),
    ],
)
def test_all_twelve_commercial_reviews_are_bound_to_current_assay(api_client, name, document):
    material = load_fertilizers()[name]
    mm = load_molar_masses()
    report = audit_material(material, mm)
    review = report["commercial_reconciliation"]
    assert review["review_status"] == "documented_decision"
    assert review["document_id"] == document
    assert not review["lot_verified"]
    assert not report["physical_approval"]
    if review["calculation_basis"] != "estimate":
        assert document in report["commercial_evidence"]["matching_document_ids"]
    else:
        assert material.comp["Cl"] == pytest.approx(material.comp["K2O"] * 2 * mm["Cl"] / mm["K2O"])
        assert document not in report["commercial_evidence"]["matching_document_ids"]
    changed = replace(material, comp={**material.comp, "B": 0.012345})
    assert audit_material(changed, mm)["commercial_reconciliation"]["review_status"] == "assay_changed_requires_review"
    response = api_client.get("/fertilizers")
    assert response.status_code == 200, response.text
    row = next(row for row in response.json() if row["name"] == name)
    assert row["material_quality"]["commercial_reconciliation"] == review
