import pytest

from horticalc.solution_equilibrium import DeliveryError, assess_solution, solve
from horticalc.solution_temperature import davies_a, reaction_enthalpies


@pytest.mark.parametrize(
    "temperature, expected_ph", [(5, 7.35002), (15, 7.16816), (25, 6.9985), (40, 6.76433), (45, 6.69118)]
)
def test_neutral_water_follows_reference_water_ionization(temperature, expected_ph):
    # Independently calculated from MINTEQ log K=-13.997, delta H=55.81 kJ/mol.
    report = assess_solution({}, temperature_c=temperature)
    assert report["ph"] == pytest.approx(expected_ph, abs=0.002)
    assert report["model_domain"]["temperature_c"] == temperature


def test_davies_slope_changes_and_baseline_is_preserved():
    assert davies_a(15) < davies_a(25) < davies_a(40)
    assert davies_a(25) == pytest.approx(0.509, abs=1e-15)


@pytest.mark.parametrize("temperature", [15, 40])
def test_gypsum_uses_temperature_specific_phase_constant_and_conserves_mass(temperature):
    from math import log10

    totals = {"Ca+2": 0.023, "SO4-2": 0.023}
    result = solve(totals, 7, temperature_c=temperature)
    # Independently transform the raw MINTEQ gypsum log K=-4.61, delta H=1 kJ/mol.
    log_k = -4.61 + 1000 / (8.314462618 * 2.302585092994046) * (1 / 298.15 - 1 / (temperature + 273.15))
    activities = result.activities
    assert result.saturation_indices["Gypsum"] == pytest.approx(
        log10(activities["Ca+2"] * activities["SO4-2"] * activities["H2O"] ** 2) - log_k, abs=1e-9
    )
    settled = solve(totals, 7, phases=["Gypsum"], temperature_c=temperature)
    assert settled.precipitated["Gypsum"] > 0
    assert settled.saturation_indices["Gypsum"] == pytest.approx(0, abs=1e-8)
    assert max(map(abs, settled.residuals.values())) < 1e-9


def test_missing_temperature_evidence_and_concentrates_are_not_approved():
    assert reaction_enthalpies()["aqueous"]["FeDtp-2"]["delta_h_kj_per_mol"] is None
    with pytest.raises(DeliveryError, match="Missing temperature data"):
        solve({"Dtp-5": 0.0001}, 6, temperature_c=40)
    with pytest.raises(DeliveryError) as caught:
        solve({"Ca+2": 0.2, "Cl-": 0.4}, 6, temperature_c=40)
    assert caught.value.code == "activity_model_out_of_range"
