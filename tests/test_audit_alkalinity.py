import pytest

from horticalc.core import compute_solution, normalize_water_profile
from horticalc.data_io import load_molar_masses


@pytest.mark.parametrize("ro", [None, {}, {"CO3": 0.0, "HCO3": 0.0}])
def test_carbonate_species_independent_of_unused_ro(ro):
    mm = load_molar_masses()
    water = {"HCO3": 61.0, "CO3": 60.0, "Ca": 40.0, "Mg": 12.0}
    result = compute_solution({"liters": 1000, "fertilizers": []}, {}, mm, water, ro_water_mg_l=ro)
    assert result.water_ions_meq_l["HCO3-"] == pytest.approx(-61 / mm["HCO3"])
    assert result.water_ions_meq_l["CO3^2-"] == pytest.approx(-120 / mm["CO3"])
    assert result.water_blend_report()["carbonate_alkalinity_meq_per_l"] == pytest.approx(
        61 / mm["HCO3"] + 120 / mm["CO3"]
    )
    assert result.contribution_balance()["balanced"]


@pytest.mark.parametrize(
    "water",
    [
        {"KH": 4.0, "CaCO3": 120.0},
        {"HCO3": 61.0, "CaCO3": 100.0},
        {"CO3": 60.0, "KH": 4.0},
        {"HCO3": 0.0, "CaCO3": 100.0},
    ],
)
def test_duplicate_alkalinity_bases_are_rejected(water):
    with pytest.raises(ValueError, match="alkalinity"):
        normalize_water_profile(load_molar_masses(), water)


def test_unknown_carbonate_does_not_make_alkalinity_verified():
    mm = load_molar_masses()
    result = compute_solution({"liters": 1000, "fertilizers": []}, {}, mm, {"HCO3": 61.0, "CO3": "<2"})
    assert result.water_blend_report()["carbonate_alkalinity_meq_per_l"] is None


def test_pure_ro_assumption_dilutes_carbonate_charge():
    mm = load_molar_masses()
    result = compute_solution({"liters": 1000, "fertilizers": []}, {}, mm, {"HCO3": 61.0, "CO3": 60.0}, 50)
    assert result.water_blend_report()["carbonate_alkalinity_meq_per_l"] == pytest.approx(
        0.5 * (61 / mm["HCO3"] + 120 / mm["CO3"])
    )


def test_alkalinity_proxy_is_not_a_verified_bicarbonate_measurement():
    mm = load_molar_masses()
    result = compute_solution({"liters": 1000, "fertilizers": []}, {}, mm, {"CaCO3": 100.0})
    report = result.water_blend_report()
    assert report["carbonate_alkalinity_meq_per_l"] == pytest.approx(200 / mm["CaCO3"])
    assert report["alkalinity_basis"] == "titrated_alkalinity_as_bicarbonate_equivalent"
    assert result.to_dict()["water_elements_verified_mg_per_l"]["HCO3"] is None
