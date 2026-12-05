import json
from pathlib import Path

import pytest

from horticalc.core import compute_solution
from horticalc.data_io import load_fertilizers, load_molar_masses, load_nutrient_solution_data

ROOT = Path(__file__).resolve().parents[1]
M = json.loads((ROOT / "data/agr001_reference_bank_review.json").read_text())


def test_reference_bank_added_salts_actual_core():
    bank = load_fertilizers(ROOT / "tests/fixtures/legacy_catalogue/data/fertilizers.csv")
    masses = load_molar_masses()
    for r in M["pure_salt_decisions"]:
        if r["status"] != "added":
            continue
        out = compute_solution({"liters": 1, "fertilizers": [{"name": r["name"], "grams": 1}]}, bank, masses).to_dict()[
            "elements_mg_per_l"
        ]
        for k, v in r["elemental_percent"].items():
            assert out[k] == pytest.approx(v * 10, abs=0.002), (r["name"], k, out)
        print("REFERENCE_SALT", r["name"], out, flush=True)


def test_compare_all_active_profiles():
    files = list((ROOT / "data/nutrient_solutions").glob("*.yml"))
    active = [(p.name, load_nutrient_solution_data(p)["targets_mg_per_l"]) for p in files]

    def canonical(t):
        return {k: v for k, v in t.items() if k != "N_total"}

    for r in M["flahax_formulas"]:
        t = canonical(r["targets_mg_per_l"])
        # Exact shared elements and all nonzero elements, missing and explicit zero remain distinguishable.
        matches = [
            name
            for name, p in active
            if all(abs(p[k] - v) < 1e-8 for k, v in t.items() if k in p)
            and all(k in p for k, v in t.items() if v != 0)
            and all(k in t for k, v in canonical(p).items() if v != 0)
        ]
        print("REFERENCE_FORMULA", r["name"], "active_matches", matches, flush=True)
    print("REFERENCE_PROFILE_COUNT", len(active), flush=True)
    assert len(active) == 88
