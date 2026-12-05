import json
from pathlib import Path

import pytest

from horticalc.core import compute_solution
from horticalc.data_io import load_fertilizers, load_molar_masses, load_nutrient_solution_data

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = json.loads((ROOT / "data/agr001_bank_manifest.json").read_text(encoding="utf-8"))


def test_imported_fertilizers_actual_element_concentrations():
    fertilizers = load_fertilizers(ROOT / "tests/fixtures/legacy_catalogue/data/fertilizers.csv")
    mm = load_molar_masses()
    for row in MANIFEST["fertilizers"]:
        result = compute_solution(
            {"liters": 1, "fertilizers": [{"name": row["name"], "grams": 1}]}, fertilizers, mm
        ).to_dict()
        for key, amount in row["elemental_percent"].items():
            key = {"NO3-N": "N_NO3", "NH4-N": "N_NH4"}.get(key, key)
            assert result["elements_mg_per_l"][key] == pytest.approx(amount * 10, abs=0.002), (row["name"], key)


def test_all_imported_profiles_are_active_and_solve(api_client):
    listed = api_client.get("/nutrient-solutions")
    assert listed.status_code == 200
    filenames = {x["filename"].removesuffix(".yml") for x in listed.json()}
    names = [
        "KNO₃",
        "Ca(NO₃)₂·4H₂O",
        "KH₂PO₄",
        "K₂SO₄",
        "MgSO₄·7H₂O",
        "Mg(NO₃)₂·6H₂O",
        "NH₄H₂PO₄",
        "H₃BO₃",
        "Na₂MoO₄·2H₂O",
        "ZnSO₄·7H₂O",
        "MnSO₄·H₂O",
        "CuSO₄·5H₂O",
        "Biolchim Eisenchelat Fe EDTA 13%",
    ]
    for filename, expected in MANIFEST["formulas"].items():
        assert filename.removesuffix(".yml") in filenames
        r = api_client.get("/nutrient-solutions/" + filename.removesuffix(".yml"))
        assert r.status_code == 200, r.text
        assert r.json() == expected
        solve = api_client.post(
            "/solve",
            json={
                "liters": 1000,
                "targets": r.json()["targets_mg_per_l"],
                "fertilizers_allowed": names,
                "water_profile": {"mg_per_l": {}, "osmosis_percent": 0},
            },
        )
        assert solve.status_code == 200, (filename, solve.text)
        assert solve.json()["fertilizers"], filename
        assert all(x["grams"] >= 0 for x in solve.json()["fertilizers"])
    print(
        "AGR001 VERIFIED",
        len(MANIFEST["formulas"]),
        "active profiles;",
        len(MANIFEST["fertilizers"]),
        "new fertilizers. Solve reachability only, not full target convergence.",
    )


def test_yara_pepper_soil_not_root_zone():
    p = load_nutrient_solution_data(ROOT / "data/nutrient_solutions/AGR001_Yara2026_p53_Base.yml")
    assert "Soil" in p["name"]
    assert p["targets_mg_per_l"] == {
        "N_NO3": 118,
        "N_NH4": 13,
        "N_total": 131,
        "P": 16,
        "K": 156,
        "Ca": 80,
        "Mg": 24,
        "S": 32,
        "Fe": 0.28,
        "Mn": 0.11,
        "Zn": 0.065,
        "B": 0.108,
        "Cu": 0.019,
        "Mo": 0,
    }
