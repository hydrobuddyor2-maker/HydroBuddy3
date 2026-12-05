import pytest

from horticalc.stock_solutions import StockTank


@pytest.mark.parametrize(
    "values",
    [
        {"temperature_min_c": 30, "temperature_c": 20},
        {"temperature_c": 30, "temperature_max_c": 20},
        {"temperature_min_c": 30, "temperature_max_c": 20},
    ],
)
def test_temperature_order_rejects_inconsistent_inputs(values):
    with pytest.raises(ValueError, match="Temperature must satisfy"):
        StockTank(**values)


def test_real_tank_dose_checks_cold_reference_and_keeps_other_temperatures(api_client):
    name = "KNO₃"
    response = api_client.post(
        "/stock-solutions/plan",
        json={
            "recipe": {"liters": 1000, "fertilizers": [{"name": name, "grams": 2000}]},
            "settings": {
                "mode": "ab",
                "temperature_policy": "research_range",
                "tanks": {
                    "A": {
                        "liters": 10,
                        "factor": 100,
                        "temperature_min_c": 10,
                        "temperature_c": 20,
                        "temperature_max_c": 30,
                    },
                    "B": {"liters": 10},
                },
                "assignments": {name: "A"},
                "carrier_temperature": {"temperature_min_c": 16, "temperature_c": 18, "temperature_max_c": 25},
                "final_temperature": {"temperature_min_c": 17, "temperature_c": 20, "temperature_max_c": 27},
            },
        },
    )
    assert response.status_code == 200, response.text
    plan = response.json()
    screen = plan["tanks"][0]["ingredients"][0]["solubility"]
    assert screen["status"] == "within_reference"
    result = screen["temperature_range"]
    assert result["coverage"] == "full_reference_interval"
    assert result["status"] == "above_reference"
    assert [row["temperature_c"] for row in result["samples"]] == [10, 20, 25, 30]
    assert result["worst_checked"]["temperature_c"] == 10
    # A cold-reference exceedance remains a review finding, including on export.
    assert plan["exportable"]
    assert plan["ingredients"][0]["reconstructed_batch_amount"] == pytest.approx(2000)
    assert any(
        item["code"] == "solubility_exceeds_screen" and item["tank"] == "A" and item["severity"] == "review"
        for item in plan["findings"]
    )
    assert plan["delivery"]["mixed_stock_solubility"] == "not_verified"
    assert plan["settings"]["carrier_temperature"]["temperature_c"] == 18
    assert plan["settings"]["final_temperature"]["temperature_max_c"] == 27


def test_outside_reference_never_becomes_complete():
    from horticalc.data_io import load_fertilizers
    from horticalc.stock_solubility import screen_stock_temperature_range
    from horticalc.stock_solutions import material_fingerprint

    name = "KNO₃"
    fp = material_fingerprint(load_fertilizers()[name])
    report = screen_stock_temperature_range(name, "g", 20, 5, 25, 45, fp)
    assert report["coverage"] == "incomplete"
    assert report["status"] == "not_checked"
    assert report["samples"][-1]["limit_g_per_l"] is None
    assert report["worst_checked"]["temperature_c"] == 5
    partial = screen_stock_temperature_range(name, "g", 20, None, 25, 30, fp)
    assert partial["coverage"] == "incomplete"
    assert partial["status"] == "not_checked"
