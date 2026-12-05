from dataclasses import replace

import pytest

from horticalc.data_io import Fertilizer, load_fertilizers, load_molar_masses
from horticalc.material_quality import audit_material, reference_identities, validate_identity_declaration


def test_reference_catalogue_and_bound_assay():
    assert len(reference_identities()) == 35
    fert = load_fertilizers()["KNO₃"]
    mm = load_molar_masses()
    report = audit_material(fert, mm)
    assert report["status"] == "identity_compatible"
    assert report["ion_forms"] == {"K+": 1, "NO3-": 1}
    assert report["basis"] == "reviewed_catalogue_assay_match"
    changed = replace(fert, comp={**fert.comp, "Fe": 0.01})
    assert audit_material(changed, mm)["status"] == "identity_unbound"


def test_declared_ions_do_not_invent_iron_or_foreign_nutrients():
    mm = load_molar_masses()
    iron = Fertilizer("total iron", False, 1, {"Fe": 0.06})
    unknown = audit_material(iron, mm)
    assert unknown["nominal_assay_valid"]
    assert unknown["blocks_equilibrium"] and unknown["ion_forms"] is None
    declaration = {"identity_id": "idn-iron-ii-sulfate-heptahydrate", "source": "test assay declaration"}
    incomplete = audit_material(replace(iron, chemistry_identity=declaration), mm)
    assert incomplete["status"] == "identity_incomplete"
    assert incomplete["blocks_equilibrium"]
    assert incomplete["ion_forms"]["Fe+2"] == 1
    wrong = replace(iron, chemistry_identity={"ion_forms": {"K+": 1, "NO3-": 1}, "source": "test"})
    assert audit_material(wrong, mm)["status"] == "identity_inconsistent"
    with pytest.raises(ValueError, match="do not balance"):
        validate_identity_declaration({"ion_forms": {"Fe+2": 1, "Cl-": 1}, "source": "test"})


def test_mismatched_formula_proportions_are_not_reconciled_silently():
    mm = load_molar_masses()
    material = Fertilizer(
        "declared KNO3",
        False,
        1,
        {"NO3": 0.1, "K2O": 0.1},
        chemistry_identity={"ion_forms": {"K+": 1, "NO3-": 1}, "source": "test"},
    )
    report = audit_material(material, mm)
    assert report["status"] == "identity_requires_reconciliation"
    assert report["blocks_equilibrium"]
    assert report["relative_formula_unit_spread"] > 0.1
    assert material.comp == {"NO3": 0.1, "K2O": 0.1}


def test_chemical_boundary_preserves_nutrient_calculation(legacy_api_client):
    api_client = legacy_api_client
    name = "Agrolution Special 313 14-7-14+14CaO+TE"
    response = api_client.post(
        "/calculate",
        json={
            "liters": 1000,
            "fertilizers": [{"name": name, "grams": 100}],
            "water_mg_l": {},
            "osmosis_percent": 100,
            "solution_chemistry": {
                "temperature_c": 25,
                "solvent_kg_per_l": 1,
                "inorganic_carbon_mmol_per_l": 0,
            },
        },
    )
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["fertilizer_elements_mg_per_l"]["Fe"] > 0
    screen = data["solution_chemistry"]
    assert screen["status"] == "not_screened"
    assert screen["reason"] == "material_identity_not_qualified"
    assert screen["material_quality"][name]["ion_forms"] is None
    assert len(api_client.get("/fertilizers/chemistry-identities").json()) == 35


def test_identity_declaration_round_trips_through_csv(tmp_path):
    from horticalc.data_io import save_fertilizers

    declaration = {"identity_id": "idn-potassium-nitrate", "source": "chemical formula reference"}
    material = Fertilizer("reviewed", False, 1, {"NO3": 0.1}, chemistry_identity=declaration)
    path = tmp_path / "fertilizers.csv"
    save_fertilizers({"reviewed": material}, csv_path=path)
    assert load_fertilizers(path)["reviewed"].chemistry_identity == declaration


def test_every_active_fertilizer_has_an_explicit_identity_audit():
    mm = load_molar_masses()
    fertilizers = load_fertilizers()
    for name, material in fertilizers.items():
        result = audit_material(material, mm)
        assert result["name"] == name
        assert result["nominal_assay_valid"], name
        assert not result["physical_approval"]
        assert isinstance(result["blocks_equilibrium"], bool)
        if result["status"] in ("identity_unknown", "identity_unbound"):
            assert result["ion_forms"] is None
        if result["status"] in (
            "identity_inconsistent",
            "identity_incomplete",
            "identity_requires_reconciliation",
            "analysis_invalid",
        ):
            assert result["blocks_equilibrium"]


def test_desktop_package_includes_reference_data():
    from horticalc.paths import repo_root

    spec = (repo_root() / "scripts/packaging/horticalc.spec").read_text(encoding="utf-8")
    for filename in ("chemistry_25c.json", "chemistry_temperature.json", "material_identities.json"):
        assert f'"{filename}"), "horticalc")' in spec
