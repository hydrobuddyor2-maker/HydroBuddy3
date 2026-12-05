"""P0 experimental WASM compatibility probe. Runs the exact product Python source."""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

import numpy
import scipy

from horticalc import __version__
from horticalc.core import compute_solution
from horticalc.data_io import (
    load_fertilizers,
    load_molar_masses,
    load_recipe,
    load_water_profile_data,
    save_recipe,
    save_water_profile,
)
from horticalc.solver import solve_recipe_data


def run(root, fixture, state_root, reopen=False):
    bank = root / "data/fertilizers.csv"
    materials = load_fertilizers(bank)
    masses = load_molar_masses(root / "data/molar_masses.yml")
    state_root.mkdir(parents=True, exist_ok=True)
    water_file = state_root / "lab21666.yml"
    raw_water = fixture["water_raw"]
    if not reopen:
        save_water_profile(water_file, "Lab 21666", "P0 test fixture", raw_water, 0)
    water = load_water_profile_data(water_file)
    assert water["mg_per_l"] == raw_water and water["osmosis_percent"] == 0
    targets = fixture["profile"]["targets_mg_per_l"]
    allowed = [item["name"] for item in fixture["products"]]
    report = {
        "engine_version": __version__,
        "python": sys.version,
        "numpy": numpy.__version__,
        "scipy": scipy.__version__,
        "bank_sha256": hashlib.sha256(bank.read_bytes()).hexdigest(),
        "models": {},
        "reopened": reopen,
    }
    for model, config in (
        ("balanced", {"balanced_nutrients": True}),
        ("relative_minimax", {"solver_model": "relative_minimax"}),
        ("hierarchical", {"solver_model": "hierarchical"}),
    ):
        setup = {
            "liters": fixture["liters"],
            "targets": targets,
            "fertilizers_allowed": allowed,
            "solver_config": config,
        }
        result = solve_recipe_data(setup, ferts=materials, mm=masses, water_profile_data=water).to_dict()
        rows = result["nutrient_diagnostics"]["elements"]
        assert rows["N_NH4"]["water_mg_per_l"] is None
        assert rows["Mn"]["water_mg_per_l"] is None
        assert result["nutrient_diagnostics"]["feasibility"]["application_status"] == "draft_only"
        path = state_root / f"{model}.yml"
        recipe = {
            **setup,
            "name": f"P0 analytical draft {model}",
            "water_profile": "lab21666",
            "fertilizers": result["fertilizers"],
        }
        if not reopen:
            save_recipe(path, recipe)
        reopened = load_recipe(path)
        assert reopened["targets"] == targets and reopened["solver_config"] == config
        assert reopened["water_profile"] == "lab21666" and reopened["fertilizers_allowed"] == allowed
        final = compute_solution(reopened, materials, masses, raw_water, 0).to_dict()
        report["models"][model] = {
            "achieved": result["achieved_elements_mg_per_l"],
            "doses": {row["name"]: row["grams"] for row in result["fertilizers"]},
            "reopened_elements": final["elements_mg_per_l"],
            "reopened_doses": {row["name"]: row["grams"] for row in reopened["fertilizers"]},
            "application_status": "draft_only",
        }
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--fixture", type=Path, required=True)
    parser.add_argument("--state", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    fixture = json.loads(args.fixture.read_text(encoding="utf-8"))
    report = run(args.root, fixture, args.state)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
