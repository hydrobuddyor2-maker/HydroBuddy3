import pytest

from horticalc.tissue_diagnosis import DiagnosisRequest, diagnose, references


def test_contextual_thresholds_and_missing_values(api_client):
    bank = api_client.get("/plant-tissue/diagnosis-references")
    assert bank.status_code == 200
    assert len(bank.json()["references"]) == 55
    payload = {
        "reference_id": "cucumber_flower",
        "composition": {"N": 1.0, "P": 0.5, "B": 101.0, "Na": 4000.0, "Fe": 20.0, "Si": 1.0},
        "sample_matches_reference": True,
        "possible_spray_contamination": False,
    }
    response = api_client.post("/plant-tissue/diagnose", json=payload)
    assert response.status_code == 200, response.text
    results = {row["element"]: row["status"] for row in response.json()["rows"]}
    assert results["N"] == "deficient"
    assert results["P"] == "sufficient"
    assert results["B"] == "toxicity"
    assert results["Na"] == "above"
    assert results["Fe"] == "methodReview"
    assert results["Si"] == "noReference"
    assert results["K"] == "unknownValue"
    assert (
        api_client.post("/plant-tissue/diagnose", json={**payload, "sample_matches_reference": False}).status_code
        == 422
    )


def test_no_false_toxicity_and_spray_interference():
    payload = DiagnosisRequest(
        reference_id="pepper_veg",
        composition={"B": 101.0, "N": 6.0},
        sample_matches_reference=True,
        possible_spray_contamination=False,
    )
    out = diagnose(payload)
    assert {row["element"]: row["status"] for row in out["rows"]}["B"] == "excess"
    result = diagnose(payload.model_copy(update={"possible_spray_contamination": True}))
    assert {row["element"]: row["status"] for row in result["rows"]}["B"] == "contamination"


def test_all_reference_ranges_ordered():
    for ref in references()["references"]:
        for rule in ref["rules"].values():
            assert rule[1] <= rule[2]
            if rule[0] is not None:
                assert rule[0] <= rule[1]
            if rule[3] is not None:
                assert rule[3] >= rule[2]
            if len(rule) == 5:
                assert rule[4] >= rule[2]


@pytest.mark.parametrize("value,status", [(4.7, "sufficient"), (4.6, "below"), (6.5, "above")])
def test_spain_flowering_sufficiency_not_toxicity(value, status):
    payload = DiagnosisRequest(
        reference_id="spain_fl",
        composition={"N": value},
        sample_matches_reference=True,
        possible_spray_contamination=False,
    )
    assert diagnose(payload)["rows"][0]["status"] == status


@pytest.mark.parametrize(
    "reference_id, nitrogen, expected",
    [
        ("fao_tomato", 2.5, "below"),
        ("fao_eggplant", 4.5, "sufficient"),
        ("fao_zucchini", 6.5, "above"),
        ("fao_lettuce", 4.5, "sufficient"),
        ("uf_blueberry_highbush", 1.6, "deficient"),
        ("uf_blueberry_highbush", 2.6, "excess"),
    ],
)
def test_expanded_crop_reference(reference_id, nitrogen, expected):
    result = diagnose(
        DiagnosisRequest(
            reference_id=reference_id,
            composition={"N": nitrogen},
            sample_matches_reference=True,
            possible_spray_contamination=False,
        )
    )
    row = next(item for item in result["rows"] if item["element"] == "N")
    assert row["status"] == expected
    assert result["field_use_approved"] is False


def test_fao_bank_uses_only_published_optimal_ranges():
    refs = [ref for ref in references()["references"] if ref["id"].startswith("fao_")]
    assert len(refs) == 10
    for ref in refs:
        assert len(ref["rules"]) == 10
        assert ref["reference_tables"] == [13, 14]
        assert all(rule[0] is None and rule[3] is None for rule in ref["rules"].values())


@pytest.mark.parametrize(
    "reference_id,element,boundary",
    [("uf_pepper_fl", "B", 350.0), ("uf_cucumber_fl", "Mn", 900.0), ("uf_tomato_fl", "Zn", 300.0)],
)
def test_published_toxicity_boundary(reference_id, element, boundary):
    from horticalc.tissue_diagnosis import classify, references

    ref = next(row for row in references()["references"] if row["id"] == reference_id)
    rule = ref["rules"][element]
    assert classify(boundary, rule) != "toxicity"
    assert classify(boundary + 0.01, rule) == "toxicity"


@pytest.mark.parametrize(
    "reference_id,element,value,expected",
    [
        ("uaf_potato_early", "N", 3.5, "below"),
        ("uaf_potato_tuber", "N", 3.5, "sufficient"),
        ("uaf_cabbage_young", "K", 3.2, "below"),
        ("uaf_cabbage_wrapper", "K", 3.2, "sufficient"),
        ("uaf_carrot_mid", "B", 101.0, "above"),
        ("uaf_cauliflower", "Mo", 0.6, "sufficient"),
        ("uf_beet_5weeks", "B", 650.0, "above"),
        ("uf_beet_5weeks", "B", 650.01, "toxicity"),
        ("uf_beet_5weeks", "P", 0.25, "below"),
        ("uf_beet_5weeks", "P", 0.19, "deficient"),
        ("uf_watermelon_layby", "Mn", 800.0, "above"),
        ("uf_watermelon_layby", "Mn", 800.01, "toxicity"),
        ("uf_watermelon_first_flower", "Mn", 800.01, "above"),
        ("uf_watermelon_harvest", "N", 2.5, "sufficient"),
    ],
)
def test_new_stage_and_toxicity_references(api_client, reference_id, element, value, expected):
    payload = {
        "reference_id": reference_id,
        "composition": {element: value},
        "sample_matches_reference": True,
        "possible_spray_contamination": False,
    }
    response = api_client.post("/plant-tissue/diagnose", json=payload)
    assert response.status_code == 200, response.text
    result = response.json()
    row = next(item for item in result["rows"] if item["element"] == element)
    assert row["value"] == value
    assert row["status"] == expected
    assert result["automatic_actuator_commands"] == []


@pytest.mark.parametrize(
    "reference_id,element,value,expected",
    [
        ("uf_cabbage_5w", "N", 3.0, "deficient"),
        ("uf_cabbage_8w", "N", 3.0, "sufficient"),
        ("uf_broccoli_heading", "K", 1.3, "below"),
        ("uf_cauliflower_button", "S", 0.8, "sufficient"),
        ("uf_cauliflower_heading", "S", 0.8, "noReference"),
        ("uf_spinach_30d", "K", 3.8, "sufficient"),
        ("uf_spinach_harvest", "K", 3.8, "above"),
        ("uf_pumpkin_5w", "N", 5.0, "sufficient"),
        ("uf_pumpkin_8w", "N", 5.0, "above"),
        ("uf_cabbage_5w", "B", 500.0, "above"),
    ],
)
def test_new_vegetable_stage_diagnosis(api_client, reference_id, element, value, expected):
    response = api_client.post(
        "/plant-tissue/diagnose",
        json={
            "reference_id": reference_id,
            "composition": {element: value},
            "sample_matches_reference": True,
            "possible_spray_contamination": False,
        },
    )
    assert response.status_code == 200, response.text
    row = next(row for row in response.json()["rows"] if row["element"] == element)
    assert row["status"] == expected
    assert response.json()["automatic_actuator_commands"] == []


@pytest.mark.parametrize(
    "reference_id,element,boundary",
    [
        ("uf_gh_tomato_pre", "B", 150.0),
        ("uf_gh_tomato_pre", "Mn", 500.0),
        ("uf_gh_tomato_pre", "Zn", 300.0),
        ("uf_gh_tomato_fruit", "B", 150.0),
        ("uf_gh_tomato_fruit", "Mn", 500.0),
        ("uf_gh_tomato_fruit", "Zn", 300.0),
        ("uf_gh_cucumber", "B", 200.0),
        ("uf_gh_cucumber", "Mn", 550.0),
        ("uf_gh_cucumber", "Zn", 650.0),
        ("uf_gh_lettuce", "B", 300.0),
        ("uf_gh_lettuce", "Mn", 250.0),
        ("uf_gh_lettuce", "Zn", 350.0),
    ],
)
def test_greenhouse_published_toxicity(api_client, reference_id, element, boundary):
    for value, expected in [(boundary, "above"), (boundary + 0.01, "toxicity")]:
        response = api_client.post(
            "/plant-tissue/diagnose",
            json={
                "reference_id": reference_id,
                "composition": {element: value},
                "sample_matches_reference": True,
                "possible_spray_contamination": False,
            },
        )
        assert response.status_code == 200, response.text
        row = next(row for row in response.json()["rows"] if row["element"] == element)
        assert row["status"] == expected


@pytest.mark.parametrize(
    "reference_id,boundary",
    [
        ("psu_eggplant", 300.0),
        ("psu_pepper", 325.0),
        ("psu_cucumber", 200.0),
        ("psu_lettuce", 60.0),
        ("psu_tomato", 90.0),
    ],
)
def test_penn_state_excess_is_not_toxicity(reference_id, boundary):
    result = diagnose(
        DiagnosisRequest(
            reference_id=reference_id,
            composition={"B": boundary + 1},
            sample_matches_reference=True,
            possible_spray_contamination=False,
        )
    )
    row = next(row for row in result["rows"] if row["element"] == "B")
    assert row["status"] == "excess"
    assert len(row["rule"]) == 4
    assert result["field_use_approved"] is False


@pytest.mark.parametrize(
    "reference_id,basis,boundary",
    [("psu_eggplant", "provisional", 300.0), ("uf_pepper_fl", "published", 350.0)],
)
def test_toxicity_screen_percent_and_provenance(reference_id, basis, boundary):
    result = diagnose(
        DiagnosisRequest(
            reference_id=reference_id,
            composition={"B": boundary * 1.2},
            sample_matches_reference=True,
            possible_spray_contamination=False,
        )
    )
    row = next(row for row in result["rows"] if row["element"] == "B")
    assert row["toxicity_screen_threshold"] == boundary
    assert row["toxicity_screen_basis"] == basis
    assert row["toxicity_screen_exceeded"] is True
    assert row["toxicity_exceedance_percent"] == pytest.approx(20)
    assert row["status"] == ("toxicity" if basis == "published" else "excess")
