import math
from pathlib import Path

import pytest

from horticalc.data_io import load_nutrient_solution_data
from tests.test_relative_minimax import ALLOWED, CONFIG, WATER

ROOT = Path(__file__).resolve().parents[1]
PROFILES = sorted((ROOT / "data/nutrient_solutions").glob("*.yml"))


@pytest.mark.parametrize("water", [{}, {**WATER, "NH4": "Trace"}], ids=["unreported", "excess-water"])
def test_active_formula_bank_relative_dose_reconstruction(api_client, water):
    assert len(PROFILES) == 88
    allowed = ALLOWED + [
        "KNO₃",
        "Ca(NO₃)₂·4H₂O",
        "KH₂PO₄",
        "K₂SO₄",
        "MgSO₄·7H₂O",
        "Mg(NO₃)₂·6H₂O",
        "NH₄H₂PO₄",
        "Na₂MoO₄·2H₂O",
    ]
    for path in PROFILES:
        targets = load_nutrient_solution_data(path)["targets_mg_per_l"]
        response = api_client.post(
            "/solve",
            json={
                "liters": 1000,
                "targets": targets,
                "water_profile": {"mg_per_l": water, "osmosis_percent": 0},
                "fertilizers_allowed": allowed,
                "solver_config": CONFIG,
            },
        )
        assert response.status_code == 200, (path.name, response.text)
        data = response.json()
        assert data["targets_mg_per_l"] == targets, path.name
        assert data["nutrient_diagnostics"]["relative_minimax"]["status"] == "optimized", path.name
        assert all(math.isfinite(x["grams"]) and x["grams"] >= 0 for x in data["fertilizers"]), path.name
        rebuilt = api_client.post(
            "/calculate",
            json={
                "liters": 1000,
                "fertilizers": data["fertilizers"],
                "water_mg_l": water,
                "osmosis_percent": 0,
            },
        )
        assert rebuilt.status_code == 200, (path.name, rebuilt.text)
        actual = rebuilt.json()["elements_mg_per_l"]
        for key, value in data["achieved_elements_mg_per_l"].items():
            assert math.isfinite(value) and value >= 0, (path.name, key)
            assert actual.get(key, 0) == pytest.approx(value, abs=1e-6), (path.name, key)
    print("RELATIVE_BANK_COUNT", len(PROFILES), flush=True)
