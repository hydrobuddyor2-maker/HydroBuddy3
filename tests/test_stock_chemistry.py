import pytest

from horticalc.stock_chemistry import StockChemistryPoint, assess_stock_points, derive_complete_mix_evidence


def test_mixing_point_preserves_mass_and_screens_gypsum():
    point = StockChemistryPoint(
        temperature_c=25,
        measured_ph=7,
        allocate_solids=True,
        streams=[
            {"solvent_kg": 1, "totals_mol_per_kg_water": {"Ca+2": 0.046, "CO3-2": 0}},
            {"solvent_kg": 1, "totals_mol_per_kg_water": {"SO4-2": 0.046, "CO3-2": 0}},
        ],
    )
    result = assess_stock_points({"mix": point})["points"]["mix"]
    assert result["mixed_analytical_totals_mol_per_kg_water"] == pytest.approx(
        {"Ca+2": 0.023, "SO4-2": 0.023, "CO3-2": 0}
    )
    assert result["phases"]["Gypsum"]["status"] == "supersaturated"
    assert result["solid_equilibrium"]["status"] == "computed"
    assert result["solid_equilibrium"]["solid_mol_per_kg_water"]["Gypsum"] > 0


def test_stock_api_preserves_unsupported_and_missing_evidence(api_client):
    points = {
        "cold": {
            "temperature_c": 46,
            "measured_ph": 7,
            "streams": [{"solvent_kg": 1, "totals_mol_per_kg_water": {"CO3-2": 0}}],
        },
        "unknown": {
            "temperature_c": 25,
            "streams": [{"solvent_kg": 1, "totals_mol_per_kg_water": {}}],
        },
    }
    response = api_client.post(
        "/stock-solutions/plan",
        json={
            "recipe": {"liters": 1000, "fertilizers": []},
            "settings": {"schema_version": 2, "mode": "direct", "chemistry_points": points},
        },
    )
    assert response.status_code == 200, response.text
    report = response.json()["precipitation_chemistry"]
    assert report["points"]["cold"]["reason"] == "temperature_out_of_range"
    assert report["points"]["unknown"]["reason"] == "invalid_or_missing_carbon_inventory"
    assert report["kinetics"] == "not_computed"


def test_unequal_solvent_masses_do_not_average_concentrations():
    point = StockChemistryPoint(
        temperature_c=25,
        measured_ph=7,
        streams=[
            {"solvent_kg": 1, "totals_mol_per_kg_water": {"K+": 0.04, "CO3-2": 0}},
            {"solvent_kg": 3, "totals_mol_per_kg_water": {"CO3-2": 0}},
        ],
    )
    report = assess_stock_points({"mix": point})["points"]["mix"]
    assert report["mixed_analytical_totals_mol_per_kg_water"]["K+"] == pytest.approx(0.01)
    assert report["solvent_mass_fractions"] == pytest.approx([0.25, 0.75])


def test_complete_mix_conserves_solvent_carbon_and_charge():
    streams = [
        (
            "carrier",
            90,
            {"solvent_kg_per_l": 1, "inorganic_carbon_mmol_per_l": 2, "residual_charge_eq_per_kg_water": 0.01},
        ),
        (
            "stock",
            10,
            {"solvent_kg_per_l": 0.8, "inorganic_carbon_mmol_per_l": 5, "residual_charge_eq_per_kg_water": -0.02},
        ),
    ]
    report = derive_complete_mix_evidence(streams, 100)
    assert report["status"] == "derived"
    assert report["stream_solvent_kg"] == pytest.approx({"carrier": 90, "stock": 8})
    assert report["derived_evidence"] == pytest.approx(
        {
            "solvent_kg_per_l": 0.98,
            "inorganic_carbon_mmol_per_l": 2.3,
            "residual_charge_eq_per_kg_water": (90 * 0.01 - 8 * 0.02) / 98,
        }
    )


@pytest.mark.parametrize("volumes,names", [([90, 5], ["carrier", "stock"]), ([90, 10], ["carrier", "carrier"])])
def test_complete_mix_does_not_certify_invalid_stream_inventory(volumes, names):
    evidence = {"solvent_kg_per_l": 1, "inorganic_carbon_mmol_per_l": 0}
    report = derive_complete_mix_evidence(
        [(name, volume, evidence) for name, volume in zip(names, volumes, strict=True)], 100
    )
    assert report["status"] == "inconsistent_stream_inventory"
    assert "derived_evidence" not in report


@pytest.mark.parametrize(
    "volume,density,carbon,charge",
    [
        (1e308, 10, 0, 0),
        (1e308, 1, 10, 0),
        (1e308, 1, 0, 10),
        (1e-300, 1e-300, 0, 0),
        (1, 1, 0, float("nan")),
        (1, True, 0, 0),
        (1, 10**400, 0, 0),
    ],
)
def test_complete_mix_rejects_nonrepresentable_inventory(volume, density, carbon, charge):
    evidence = {
        "solvent_kg_per_l": density,
        "inorganic_carbon_mmol_per_l": carbon,
        "residual_charge_eq_per_kg_water": charge,
    }
    result = derive_complete_mix_evidence([("carrier", volume, evidence)], volume)
    assert result["status"] == "inconsistent_stream_inventory"
    assert "derived_evidence" not in result


def test_complete_mix_rejects_invalid_charge_even_if_another_stream_is_missing_charge():
    evidence = {"solvent_kg_per_l": 1, "inorganic_carbon_mmol_per_l": 0}
    result = derive_complete_mix_evidence(
        [("carrier", 90, evidence), ("stock", 10, {**evidence, "residual_charge_eq_per_kg_water": float("inf")})],
        100,
    )
    assert result["status"] == "inconsistent_stream_inventory"
    assert "derived_evidence" not in result
