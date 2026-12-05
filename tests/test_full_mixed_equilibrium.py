"""FlahaX simultaneous phase and trace regression cases, adapted to the shared core."""

import math

import pytest

from horticalc.solution_equilibrium import assess_solution, chemistry, solve

# FlahaX tests/test_fertilizer_equilibrium.py:
# test_precipitation_allocation_conserves_named_elements.
MACRO = {
    "Ca+2": 0.001,
    "Mg+2": 0.001,
    "PO4-3": 0.001,
    "CO3-2": 0.001,
    "SO4-2": 0.001,
    "NH4+": 0.001,
    "NO3-": 0.003,
    "K+": 0.002,
    "Na+": 0.003,
    "Cl-": 0.007,
}


def test_all_supported_phases_compete_in_one_equilibrium():
    report = assess_solution(
        MACRO, temperature_c=25, measured_ph=8.5, allocate_solids=True, phase_scope="all_supported"
    )
    equilibrium = report["solid_equilibrium"]
    assert equilibrium["status"] == "computed", equilibrium
    assert equilibrium["phase_scope"] == "all_supported"
    assert set(equilibrium["phases_enabled"]) == set(report["all_phase_saturation_indices"])
    assert "Hydroxylapatite" in equilibrium["phases_enabled"]
    assert "Struvite" in equilibrium["phases_enabled"]
    solids = equilibrium["solid_mol_per_kg_water"]
    assert any(value > 0 for value in solids.values())
    assert all(value >= 0 for value in solids.values())
    assert max(equilibrium["post_equilibrium_saturation_indices"].values()) <= 1e-5
    phase_records = {record["name"]: record for record in chemistry()["phases"]}
    for component, amount in MACRO.items():
        removed = sum(value * phase_records[name]["powers"].get(component, 0) for name, value in solids.items())
        assert equilibrium["dissolved_components_mol_per_kg_water"][component] + removed == pytest.approx(
            amount, abs=1e-9
        )
        assert abs(equilibrium["component_balance_residuals_mol_per_kg_water"][component]) < 1e-9


def test_off_reference_missing_struvite_is_visible_not_approved():
    report = assess_solution(MACRO, temperature_c=40, measured_ph=6)
    assert "Struvite" in report["phase_coverage"]["unassessed"]
    assert "Struvite" not in report["all_phase_saturation_indices"]
    assert report["phase_coverage"]["catalogue_count"] == 28


def test_trace_chelate_competition_conserves_iron_and_edta():
    totals = {"Fe+3": 1e-5, "Edta-4": 1e-5, "Ca+2": 0.002, "NO3-": 0.004}
    report = assess_solution(totals, temperature_c=25, measured_ph=6)
    species = report["species_mol_per_kg_water"]
    # This is a different inventory from the upstream CH-micro fixed-I case.
    # Check mass action at the calculated ionic strength rather than importing
    # a concentration ratio from an unrelated analytical inventory.
    state = solve(totals, 6, temperature_c=25)
    activities = state.activities
    log_q = math.log10(activities["Fe(Edta)-"] / (activities["Fe+3"] * activities["Edta-4"]))
    assert log_q == pytest.approx(27.7, abs=1e-8)
    assert species["Fe(Edta)-"] > 0.95 * totals["Fe+3"]
    for component, total in totals.items():
        recovered = sum(species.get(row["name"], 0) * row["powers"].get(component, 0) for row in chemistry()["aqueous"])
        assert recovered == pytest.approx(total, abs=1e-10)


def test_all_phase_scope_survives_real_stock_api(api_client):
    response = api_client.post(
        "/stock-solutions/plan",
        json={
            "recipe": {"liters": 1000, "fertilizers": []},
            "settings": {
                "mode": "direct",
                "chemistry_points": {
                    "mix": {
                        "temperature_c": 25,
                        "measured_ph": 8.5,
                        "allocate_solids": True,
                        "phase_scope": "all_supported",
                        "streams": [{"solvent_kg": 1, "totals_mol_per_kg_water": MACRO}],
                    },
                },
            },
        },
    )
    assert response.status_code == 200, response.text
    result = response.json()["precipitation_chemistry"]["points"]["mix"]["solid_equilibrium"]
    assert result["status"] == "computed"
    assert result["phase_scope"] == "all_supported"
    assert "Struvite" in result["phases_enabled"]


def test_original_flahax_ch_micro_fixed_ionic_strength_ratio():
    # Original FlahaX ChMicroProductDose(1.0).totals(), pH 6, I=0.01.
    totals = {
        "Fe+3": 0.0700 / 55.845,
        "Mn+2": 0.0200 / 54.938044,
        "Zn+2": 0.0040 / 65.38,
        "Cu+2": 0.0011 / 63.546,
        "H3BO3": 0.0130 / 10.81,
        "MoO4-2": 0.0005 / 95.95,
    }
    totals["Edta-4"] = sum(totals[key] for key in ("Fe+3", "Mn+2", "Zn+2", "Cu+2"))
    result = solve(totals, 6, ionic_strength=0.01, temperature_c=25)
    assert result.species["Fe(Edta)-"] > result.species["Fe+3"] * 1e12
    assert result.species["Mn(Edta)-2"] > result.species["Mn+2"]
