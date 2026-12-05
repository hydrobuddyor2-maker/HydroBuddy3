import pytest

from horticalc.core import compute_solution
from horticalc.data_io import Fertilizer, load_fertilizers, load_molar_masses
from horticalc.material_quality import audit_material
from horticalc.solver import solve_recipe_data


def test_reject_impossible_ordinary_assay_without_mutating_bank(api_client):
    before = api_client.get("/fertilizers").json()
    response = api_client.put(
        "/fertilizers",
        json=[{"name": "Impossible assay", "liquid": False, "weight_factor": 1, "comp": {"NO3": 0.7, "NH4": 0.6}}],
    )
    assert response.status_code == 400, response.text
    assert api_client.get("/fertilizers").json() == before


def test_oxide_equivalent_over_100_can_be_valid(api_client):
    response = api_client.put(
        "/fertilizers",
        json=[{"name": "Oxide-equivalent example", "liquid": False, "weight_factor": 1, "comp": {"P2O5": 1.2}}],
    )
    assert response.status_code == 200, response.text
    row = api_client.get("/fertilizers").json()[0]
    assert row["comp"]["P2O5"] == pytest.approx(1.2)


def test_invalid_assay_cannot_enter_calculation_or_optimizer():
    mm = load_molar_masses()
    name = "Invalid fertilizer"
    material = Fertilizer(name, False, 1, {"NO3": 0.7, "NH4": 0.6})
    ferts = {name: material}
    quality = audit_material(material, mm)
    assert quality["status"] == "analysis_invalid"
    assert not quality["nominal_assay_valid"]
    assert quality["blocks_equilibrium"]
    with pytest.raises(ValueError, match="100 percent"):
        compute_solution({"liters": 1000, "fertilizers": [{"name": name, "grams": 1}]}, ferts, mm)
    with pytest.raises(ValueError, match="100 percent"):
        solve_recipe_data(
            {"liters": 1000, "targets": {"N_total": 100}, "fertilizers_allowed": [name]},
            ferts=ferts,
            mm=mm,
        )


@pytest.mark.parametrize("value", ["not numeric", "-0.1"])
def test_csv_rejects_malformed_assay_cells(tmp_path, value):
    path = tmp_path / "fertilizers.csv"
    path.write_text(f"Duengername,Liquid,Gewicht,NO3\nInvalid,0,1,{value}\n", encoding="utf-8")
    with pytest.raises(ValueError, match="must be (numeric|nonnegative)"):
        load_fertilizers(path)
