import pytest

from horticalc.stock_solubility import limit_at, screen_stock_solubility, source_concentration_g_per_l


def test_water_basis_is_not_solution_basis():
    assert source_concentration_g_per_l(225, "g_per_100g_water", water_mass_kg_per_l=0.8) == 1800
    assert source_concentration_g_per_l(700, "g_per_l_water", water_liters_per_l=0.8) == 560
    assert source_concentration_g_per_l(700, "g_per_l_water") is None
    assert source_concentration_g_per_l(700, "unknown_volume_basis") is None


def test_single_temperature_is_not_curve():
    assert limit_at([[20, 1290]], 20) == 1290
    assert limit_at([[20, 1290]], 25) is None
    assert limit_at([[20, 100], [30, 200]], 25) == 150
    assert limit_at([[20, 100], [30, 200]], 31) is None


def test_tetrahydrate_reference_requires_measured_water_volume():
    fp = "44873ba8225095651188ae66923ba1aab7bc34a4bad6dbd1f78aa9932df4f42c"
    name = "Ca(NO₃)₂·4H₂O"
    missing = screen_stock_solubility(name, "g", 100, 20, fp)
    assert missing["reason"] == "missing_preparation_water_volume"
    valid = screen_stock_solubility(name, "g", 100, 20, fp, water_liters_per_l=0.8)
    assert valid["limit_g_per_l"] == pytest.approx(1032)
    assert valid["reference_occupancy_percent"] == pytest.approx(10000 / 1032)
    assert valid["mixture_approved"] is False
    outside = screen_stock_solubility(name, "g", 100, 25, fp, water_liters_per_l=0.8)
    assert outside["reason"] == "temperature_outside_reference"


def test_document_required_and_comparison_not_substituted():
    fp = "f363c0e9c5fb9461502814790a6d1dc7ac35eb5ed265c4ef1f4ff9944ec161d2"
    name = "Yara Tera KRISTA MAP"
    pending = screen_stock_solubility(name, "g", 100, 20, fp, assay_fingerprint=fp)
    assert pending["reason"] == "product_document_required"
    valid = screen_stock_solubility(
        name,
        "g",
        100,
        20,
        fp,
        assay_fingerprint=fp,
        product_document_id="yara-krista-map-uk-12-61",
        water_liters_per_l=0.8,
    )
    assert valid["limit_g_per_l"] == pytest.approx(560)
    nitrate = screen_stock_solubility(
        "KNO₃", "g", 100, 20, "be6fa5c10a80e18cd1f688e15eb6e025b62bc5a14694aa4adc24d67179272a49"
    )
    assert nitrate["limit_g_per_l"] == 242
    assert nitrate["comparison_evidence"]["value"] == 316
    assert nitrate["comparison_evidence"]["basis"] == "g_per_l_water"


def test_unknown_product_is_not_safe():
    result = screen_stock_solubility("unidentified grade", "g", 100, 20, "")
    assert result["status"] == "not_checked"
    assert result["limit_g_per_l"] is None
    assert result["reason"] == "no_matching_product_and_basis"


def test_magnisal_leaflet_uses_water_volume_not_mass():
    fp = "123ff44775a86a8f04630ded7a5ce1632f8818debc80fb64e023a7776a3eb778"
    name = "Haifa MAG Magnesiumnitrat 11-0-0+16MgO"
    options = {"assay_fingerprint": fp, "product_document_id": "haifa-magnisal-11-16"}
    missing = screen_stock_solubility(name, "g", 100, 20, fp, water_mass_kg_per_l=0.8, **options)
    assert missing["reason"] == "missing_preparation_water_volume"
    valid = screen_stock_solubility(name, "g", 100, 20, fp, water_liters_per_l=0.8, **options)
    assert valid["reference_source_basis"] == "g_per_l_water"
    assert valid["reference_source_value"] == 2250
    assert valid["limit_g_per_l"] == pytest.approx(1800)


def test_all_active_bank_products_report_document_status(api_client):
    response = api_client.get("/fertilizers")
    assert response.status_code == 200, response.text
    rows = response.json()
    assert len(rows) == 79
    for row in rows:
        screen = row["solubility_evidence"]
        assert screen["catalogue_status"] in {"reference_available", "unresolved"}
        assert screen["reason"]
        assert screen["status"] == "not_checked"
        assert screen["limit_g_per_l"] is None
        assert screen["mixture_approved"] is False
    by_name = {row["name"]: row for row in rows}
    assert by_name["KNO₃"]["solubility_evidence"]["catalogue_status"] == "reference_available"
    assert by_name["Yara Tera KRISTA MAP"]["solubility_evidence"]["reason"] == "product_document_required"


def test_water_basis_in_real_stock_api(api_client):
    name = "Ca(NO₃)₂·4H₂O"
    response = api_client.post(
        "/stock-solutions/plan",
        json={
            "recipe": {"liters": 1000, "fertilizers": [{"name": name, "grams": 1000}]},
            "settings": {
                "schema_version": 2,
                "mode": "ab",
                "temperature_policy": "research_range",
                "tanks": {
                    "A": {"liters": 10, "factor": 100, "temperature_c": 20, "preparation_water_liters": 8},
                    "B": {"liters": 10, "factor": 100},
                },
                "assignments": {name: "A"},
            },
        },
    )
    assert response.status_code == 200, response.text
    item = response.json()["tanks"][0]["ingredients"][0]
    screen = item["solubility"]
    assert item["name"] == name
    assert screen["concentration_per_l"] == pytest.approx(100)
    assert screen["limit_g_per_l"] == pytest.approx(1032)
    assert screen["reference_headroom_g_per_l"] == pytest.approx(932)
    assert screen["mixture_approved"] is False


def test_sop_grade_screen_uses_mass_of_preparation_water():
    name = "Haifa SOP Bio Kaliumsulfat wasserlöslich 0-0-52"
    fp = "7da6fdaa5574534176cf30d5395fc03dab3f7271a849cb4f2a34d4e8518bf3c4"
    options = {"assay_fingerprint": fp, "product_document_id": "haifa-sop-bio-52-45"}
    screen = screen_stock_solubility(name, "g", 50, 20, fp, water_mass_kg_per_l=0.8, **options)
    assert screen["limit_g_per_l"] == pytest.approx(83.2)
    assert screen["reference_headroom_g_per_l"] == pytest.approx(33.2)
    assert screen["mixture_approved"] is False


def test_haifa_map_distinguishes_historical_screen_from_documented_water_basis():
    name = "Haifa MAP Monoammoniumphosphat MAP 12-61-0"
    fp = "b10c7d084989d680d4f43d9274bfe5c9a50dd63fad81e10f68001f824755117e"
    historical = screen_stock_solubility(name, "g", 100, 20, fp)
    assert historical["reference_limit_kind"] == "historical_density_one_screen"
    assert historical["limit_g_per_l"] == pytest.approx(272.1)
    actual = screen_stock_solubility(
        name,
        "g",
        100,
        20,
        "changed identity fingerprint",
        assay_fingerprint=fp,
        product_document_id="haifa-map-12-61",
        water_mass_kg_per_l=0.8,
    )
    assert actual["reference_limit_kind"] == "documented_basis_screen"
    assert actual["reference_source_basis"] == "g_per_100g_water"
    assert actual["limit_g_per_l"] == pytest.approx(299.2)


def test_reconciled_mkp_reference_uses_exact_label_and_water_mass(api_client):
    name = "Haifa Monokaliumphosphat MKP"
    row = next(row for row in api_client.get("/fertilizers").json() if row["name"] == name)
    fp = row["material_quality"]["assay_fingerprint"]
    pending = screen_stock_solubility(name, "g", 100, 20, fp, assay_fingerprint=fp)
    assert pending["reason"] == "product_document_required"
    verified = screen_stock_solubility(
        name,
        "g",
        100,
        20,
        fp,
        assay_fingerprint=fp,
        product_document_id="haifa-mkp-52-34",
        water_mass_kg_per_l=0.8,
    )
    assert verified["limit_g_per_l"] == pytest.approx(180.8)
    assert not verified["mixture_approved"]


@pytest.mark.parametrize(
    ("name", "document", "temperature", "value"),
    [
        ("ICL Nova PeKacid 0-60-20", "icl-nova-pekacid-06020", 20, 670),
        ("ICL Solinure Red 12-12-36+TE (2902.03.25)", "icl-solinure-red-2902", 25, 238),
        ("Na2B4O7·10H2O (theoretical)", None, 20, 51),
    ],
)
def test_new_water_basis_evidence_binds_exact_current_assay(api_client, name, document, temperature, value):
    row = next(row for row in api_client.get("/fertilizers").json() if row["name"] == name)
    fp = row["material_quality"]["assay_fingerprint"]
    options = {"assay_fingerprint": fp, "product_document_id": document}
    pending = screen_stock_solubility(name, "g", 20, temperature, fp, **options)
    assert pending["reason"] == "missing_preparation_water_volume"
    valid = screen_stock_solubility(name, "g", 20, temperature, fp, water_liters_per_l=0.8, **options)
    assert valid["limit_g_per_l"] == pytest.approx(value * 0.8)
    assert not valid["mixture_approved"]
    outside = screen_stock_solubility(name, "g", 20, temperature + 1, fp, water_liters_per_l=0.8, **options)
    assert outside["reason"] == "temperature_outside_reference"
    edited = screen_stock_solubility(
        name, "g", 20, temperature, "edited", assay_fingerprint="edited", product_document_id=document
    )
    assert edited["reason"] == "product_analysis_mismatch"


@pytest.mark.parametrize(
    ("name", "document"),
    [
        ("Phygenera Cu-EDTA 15%", "phygenera-cu-edta-label-15"),
        ("Phygenera Mn-EDTA 13%", "phygenera-mn-edta-label-13"),
        ("Phygenera Zn-EDTA 14.5%", "phygenera-zn-edta-minimum-145"),
        ("Phygenera Natriummolybdat-Dihydrat 39.65%", "phygenera-sodium-molybdate-dihydrate"),
        ("Haifa Micro Top Iron S Fe-DTPA 11%", "haifa-micro-top-iron-s-11"),
        ("Yara Tera KRISTA K PLUS", "yara-krista-k-plus-de-135-46"),
    ],
)
def test_new_ambiguous_evidence_never_generates_operational_limit(api_client, name, document):
    row = next(row for row in api_client.get("/fertilizers").json() if row["name"] == name)
    fp = row["material_quality"]["assay_fingerprint"]
    screen = screen_stock_solubility(
        name, "g", 20, 20, fp, assay_fingerprint=fp, product_document_id=document, water_liters_per_l=0.8
    )
    assert screen["reason"] == "ambiguous_source_basis"
    assert screen["status"] == "not_checked"
    assert screen["limit_g_per_l"] is None
    assert not screen["mixture_approved"]


def test_explicit_water_basis_document_does_not_fall_back_to_legacy_limit():
    name = "Haifa MAP Monoammoniumphosphat MAP 12-61-0"
    fp = "b10c7d084989d680d4f43d9274bfe5c9a50dd63fad81e10f68001f824755117e"
    screen = screen_stock_solubility(
        name, "g", 100, 20, fp, assay_fingerprint=fp, product_document_id="haifa-map-12-61"
    )
    assert screen["reason"] == "missing_preparation_water_mass"
    assert screen["limit_g_per_l"] is None
    assert screen["reference_limit_kind"] == "documented_basis_screen"


@pytest.mark.parametrize(
    ("name", "document", "temperature", "value"),
    [
        ("Haifa Cal GG Calciumnitrat 15,5% N, 26,5% CaO", "haifa-cal-gg-155-265", 20, 147.4),
        ("Kaliumcarbonat K2CO3 100%rein", None, 20, 111.5),
        ("MnSO₄·H₂O", None, 40, 60),
    ],
)
def test_new_mass_basis_sources(api_client, name, document, temperature, value):
    row = next(row for row in api_client.get("/fertilizers").json() if row["name"] == name)
    fp = row["material_quality"]["assay_fingerprint"]
    screen = screen_stock_solubility(
        name, "g", 50, temperature, fp, assay_fingerprint=fp, product_document_id=document, water_mass_kg_per_l=0.8
    )
    assert screen["limit_g_per_l"] == pytest.approx(value * 8)
    assert not screen["mixture_approved"]


@pytest.mark.parametrize(
    ("name", "document", "expected"),
    [
        ("K+S soluNOP NK 13.5 (+46)", "ks-solunop-13-5-46", 31.66 * 8),
        ("Kaliumnitrat Multi-K RECI 13,5 - 0 - 46,5", "haifa-multik-reci-13-5-46-5", 31.66 * 8),
        ("K+S soluMAP NP 12+61", "ks-solumap-distributor-118-61", 383 * 0.8),
        ("K+S soluMKP PK 51,5-34", "ks-solumkp-distributor-515-34", 22.7 * 8),
        ("K+S soluMOP Kaliumchlorid 60", "ks-solumop-60", 34.24 * 8),
        ("K+S soluSOP 52 Kaliumsulfat 52 (+54)", "ks-solusop52-organic", 11.11 * 8),
        ("Yara Tera KRISTA SOP", "yara-krista-sop-ua-52-45", 11.11 * 8),
        ("K+S EPSO Top Bittersalz 16-39", "ks-epso-top-16-32-5", 710 * 0.8),
        ("CO(NH2)2·H3PO4", None, 1000 * 0.8),
    ],
)
def test_chemical_analogue_is_numeric_but_never_approval(api_client, name, document, expected):
    row = next(row for row in api_client.get("/fertilizers").json() if row["name"] == name)
    fp = row["material_quality"]["assay_fingerprint"]
    options = {
        "assay_fingerprint": fp,
        "product_document_id": document,
        "water_mass_kg_per_l": 0.8,
        "water_liters_per_l": 0.8,
    }
    screen = screen_stock_solubility(name, "g", 100, 20, fp, **options)
    assert screen["analogue_limit_g_per_l"] == pytest.approx(expected)
    assert screen["analogue_occupancy_percent"] == pytest.approx(10000 / expected)
    assert screen["limit_g_per_l"] is None
    assert screen["status"] == "not_checked"
    assert screen["reference_limit_kind"] == "chemical_analogue_screen"
    assert not screen["mixture_approved"]
    options["assay_fingerprint"] = "edited"
    assert screen_stock_solubility(name, "g", 100, 20, "edited", **options)["reason"] == "product_analysis_mismatch"


def test_unspecified_temperature_is_not_invented(api_client):
    name = "Green House Feeding Ca-EDTA"
    row = next(row for row in api_client.get("/fertilizers").json() if row["name"] == name)
    fp = row["material_quality"]["assay_fingerprint"]
    screen = screen_stock_solubility(
        name, "g", 50, 20, fp, assay_fingerprint=fp, product_document_id="ghf-calcium-edta-9-ca"
    )
    assert screen["unqualified_source_value"] == 300
    assert screen["reason"] == "reference_temperature_unspecified"
    assert screen["limit_g_per_l"] is None


def test_all_79_catalogue_records_have_real_source_and_chemical_signature(api_client):
    from horticalc.stock_solubility import _references

    records = _references()
    rows = api_client.get("/fertilizers").json()
    assert len(rows) == len(records) == 79
    for row in rows:
        record = records[row["name"]]
        assert record["source"]
        assert record["notes"]
        assert record["material_fingerprint"] == row["material_quality"]["assay_fingerprint"]
        assert record["comparison_signature"]["family_id"] == row["material_family"]["id"]
        assert row["solubility_evidence"]["source"] == record["source"]
        assert not row["solubility_evidence"]["mixture_approved"]


def test_name_independent_comparison_matches_chemistry_and_exact_assay():
    from horticalc.stock_solubility import _references

    record = _references()["KNO₃"]
    signature = record["comparison_signature"]
    screen = screen_stock_solubility(
        "Independent grower label", "g", 100, 25, "new-name", comparison_signature=signature
    )
    assert screen["composition_match"]
    assert screen["analogue_limit_g_per_l"] == pytest.approx(277)
    assert screen["status"] == "not_checked"
    assert screen["limit_g_per_l"] is None
    assert not screen["mixture_approved"]
    changed = {**signature, "comp": {**signature["comp"], "NO3": 0.1}}
    assert (
        screen_stock_solubility("Independent grower label", "g", 100, 25, "new-name", comparison_signature=changed)[
            "reason"
        ]
        == "no_matching_product_and_basis"
    )
    wrong_family = {**signature, "family_id": "npk"}
    assert (
        screen_stock_solubility(
            "Independent grower label", "g", 100, 25, "new-name", comparison_signature=wrong_family
        )["reason"]
        == "no_matching_product_and_basis"
    )


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("Perinova NPK 12-12-36+TE (IR 60369)", 238 * 0.8),
        ("Perinova NPK 20-20-20+TE (IR 06320)", 300 * 0.8),
    ],
)
def test_npk_comparison_remains_separate_from_actual_grade_limit(api_client, name, expected):
    row = next(row for row in api_client.get("/fertilizers").json() if row["name"] == name)
    fp = row["material_quality"]["assay_fingerprint"]
    screen = screen_stock_solubility(name, "g", 100, 25, fp, water_liters_per_l=0.8)
    assert screen["analogue_limit_g_per_l"] == pytest.approx(expected)
    assert screen["limit_g_per_l"] is None
    assert screen["status"] == "not_checked"
    assert not screen["mixture_approved"]


@pytest.mark.parametrize(
    ("name", "temperature", "expected"),
    [
        ("CaCl2·6H2O", 20, (745 / 110.978) * 219.06968 / (1 - (745 / 110.978) * 108.09168 / 1000) * 0.8),
        ("ZnSO₄·7H₂O", 25, 3.573 * 287.54696 / (1 - 3.573 * 126.10696 / 1000) * 0.8),
        ("KHCO3", 20, 33.3 * 8),
        ("K2MoO4", 25, 182.25 * 8),
    ],
)
def test_same_formula_equilibrium_uses_actual_preparation_water(api_client, name, temperature, expected):
    row = next(row for row in api_client.get("/fertilizers").json() if row["name"] == name)
    fp = row["material_quality"]["assay_fingerprint"]
    missing = screen_stock_solubility(name, "g", 20, temperature, fp)
    assert missing["reason"] == "missing_preparation_water_mass"
    actual = screen_stock_solubility(name, "g", 20, temperature, fp, water_mass_kg_per_l=0.8)
    assert actual["limit_g_per_l"] == pytest.approx(expected)
    assert actual["status"] == "within_reference"
    assert not actual["mixture_approved"]
    above = screen_stock_solubility(name, "g", expected * 2, temperature, fp, water_mass_kg_per_l=0.8)
    assert above["status"] == "above_reference"


def test_hydrate_equilibrium_not_extrapolated_across_phase_boundary(api_client):
    name = "CaCl2·6H2O"
    row = next(row for row in api_client.get("/fertilizers").json() if row["name"] == name)
    fp = row["material_quality"]["assay_fingerprint"]
    result = screen_stock_solubility(name, "g", 100, 30, fp, water_mass_kg_per_l=0.8)
    assert result["reason"] == "temperature_outside_reference"
    assert result["limit_g_per_l"] is None


def test_same_assay_npk_source_value_is_not_a_volume_basis_guess(api_client):
    name = "YaraTera KRISTALON YELLOW 13-40-13 (UK)"
    row = next(row for row in api_client.get("/fertilizers").json() if row["name"] == name)
    fp = row["material_quality"]["assay_fingerprint"]
    screen = screen_stock_solubility(name, "g", 100, 20, fp, water_liters_per_l=0.8)
    assert screen["reference_source_points"] == [[20, 425]]
    assert screen["evidence_kind"] == "same_declared_assay_manufacturer_value"
    assert screen["reason"] == "ambiguous_source_basis"
    assert screen["limit_g_per_l"] is None
    assert not screen["mixture_approved"]


@pytest.mark.parametrize(
    ("name", "mass_percent"),
    [
        ("NH₄H₂PO₄", 26.4),
        ("(NH₄)₂HPO₄", 40.0),
        ("(NH₄)₂SO₄", 42.9),
        ("H₃BO₃", 4.77),
        ("K₂HPO₄", 61.5),
        ("KH₂PO₄", 18.25),
        ("KNO₃", 24.2),
        ("K₂SO₄", 9.95),
        ("NH₄NO₃", 65.5),
        ("KCl", 25.39),
    ],
)
def test_crc_original_mass_fraction_uses_actual_preparation_water(api_client, name, mass_percent):
    row = next(row for row in api_client.get("/fertilizers").json() if row["name"] == name)
    fp = row["material_quality"]["assay_fingerprint"]
    historical = screen_stock_solubility(name, "g", 100, 20, fp)
    assert historical["reference_limit_kind"] == "historical_density_one_screen"
    assert historical["density_assumed_g_per_ml"] == 1
    assert historical["limit_g_per_l"] == pytest.approx(10 * mass_percent)
    actual = screen_stock_solubility(name, "g", 100, 20, fp, water_mass_kg_per_l=0.8)
    expected = 800 * mass_percent / (100 - mass_percent)
    assert actual["reference_source_basis"] == "mass_percent_solute"
    assert actual["reference_source_value"] == mass_percent
    assert actual["reference_limit_kind"] == "documented_basis_screen"
    assert actual["density_assumed_g_per_ml"] is None
    assert actual["limit_g_per_l"] == pytest.approx(expected)
    assert actual["reference_headroom_g_per_l"] == pytest.approx(expected - 100)
    assert not actual["mixture_approved"]
    assert screen_stock_solubility(name, "g", 100, 41, fp, water_mass_kg_per_l=0.8)["limit_g_per_l"] is None


def test_crc_mass_basis_is_used_in_real_tank_and_temperature_range(api_client):
    name = "KNO₃"
    response = api_client.post(
        "/stock-solutions/plan",
        json={
            "recipe": {"liters": 1000, "fertilizers": [{"name": name, "grams": 2500}]},
            "settings": {
                "mode": "ab",
                "temperature_policy": "research_range",
                "tanks": {
                    "A": {
                        "liters": 10,
                        "factor": 100,
                        "temperature_min_c": 15,
                        "temperature_c": 20,
                        "temperature_max_c": 40,
                        "preparation_water_mass_kg": 8,
                    },
                    "B": {"liters": 10, "factor": 100},
                },
                "assignments": {name: "A"},
            },
        },
    )
    assert response.status_code == 200, response.text
    screen = response.json()["tanks"][0]["ingredients"][0]["solubility"]
    assert screen["concentration_per_l"] == pytest.approx(250)
    assert screen["limit_g_per_l"] == pytest.approx(800 * 24.2 / 75.8)
    assert screen["status"] == "within_reference"
    interval = screen["temperature_range"]
    assert interval["coverage"] == "full_reference_interval"
    assert interval["status"] == "above_reference"
    assert interval["worst_checked"]["temperature_c"] == 15
    assert interval["worst_checked"]["limit_g_per_l"] == pytest.approx(800 * 20.9 / 79.1)


@pytest.mark.parametrize("points", [[[1]], [[True, 2]], [[1, -2]], [[1, 2], [1, 3]], "x"])
def test_flahax_invalid_reference_coordinates_are_rejected(points):
    with pytest.raises(ValueError):
        limit_at(points, 20)


def test_flahax_reference_points_are_sorted_without_extrapolation():
    assert limit_at([[30, 200], [20, 100]], 25) == 150
    assert limit_at([[30, 200], [20, 100]], 31) is None


@pytest.mark.parametrize("value", [True, -1, float("nan"), float("inf")])
def test_flahax_invalid_source_values_have_no_qualified_limit(value):
    assert source_concentration_g_per_l(value, "g_per_l_solution") is None
    masses = {"anhydrous_g_mol": 110.978, "crystal_water_g_mol": 36.03056}
    assert (
        source_concentration_g_per_l(value, "mol_per_kg_total_water", water_mass_kg_per_l=0.8, hydrate_masses=masses)
        is None
    )


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("NH₄H₂PO₄", 383),
        ("(NH₄)₂SO₄", 754),
        ("H₃BO₃", 49),
        ("CuSO₄·5H₂O", 320),
        ("MgSO₄·7H₂O", 710),
        ("K₂HPO₄", 1490),
        ("KH₂PO₄", 226),
        ("KNO₃", 316),
        ("K₂SO₄", 111),
        ("NH₄NO₃", 1920),
        ("FeSO4·7H2O", 256),
        ("Mg(NO₃)₂·6H₂O", 420),
        ("KCl", 344),
        ("Na₂MoO₄·2H₂O", 840),
        ("CO(NH₂)₂", 1080),
        ("ZnSO4·H2O", 350),
    ],
)
def test_npktools_comparison_uses_actual_water_volume_at_20_c(api_client, name, value):
    row = next(row for row in api_client.get("/fertilizers").json() if row["name"] == name)
    fp = row["material_quality"]["assay_fingerprint"]
    screen = screen_stock_solubility(name, "g", 100, 20, fp, water_liters_per_l=0.8)
    assert screen["comparison_evidence"]["value"] == value
    assert screen["comparison_limit_g_per_l"] == pytest.approx(value * 0.8)
    assert screen["comparison_occupancy_percent"] == pytest.approx(10000 / (value * 0.8))
    assert screen["comparison_headroom_g_per_l"] == pytest.approx(value * 0.8 - 100)
    assert "comparison_limit_g_per_l" not in screen_stock_solubility(name, "g", 100, 20, fp)
    assert "comparison_limit_g_per_l" not in screen_stock_solubility(name, "g", 100, 25, fp, water_liters_per_l=0.8)
    assert not screen["mixture_approved"]


@pytest.mark.parametrize(
    ("name", "mass_percent", "anhydrous", "water"),
    [
        ("CuSO₄·5H₂O", 16.7, 159.6086, 90.0764),
        ("MgSO₄·7H₂O", 25.1, 120.3676, 126.10696),
        ("CaCl₂·2H₂O", 42.13, 110.978, 36.03056),
        ("FeSO4·7H2O", 20.8, 151.9076, 126.10696),
        ("Mg(NO₃)₂·6H₂O", 40.8, 148.3148, 108.09168),
        ("Na₂MoO₄·2H₂O", 39.4, 205.93713856, 36.03056),
        ("ZnSO4·H2O", 35, 161.4426, 18.01528),
    ],
)
def test_crc_hydrate_equivalent_is_not_a_qualified_grade_limit(api_client, name, mass_percent, anhydrous, water):
    row = next(row for row in api_client.get("/fertilizers").json() if row["name"] == name)
    fp = row["material_quality"]["assay_fingerprint"]
    screen = screen_stock_solubility(name, "g", 100, 20, fp, water_mass_kg_per_l=0.8)
    added = screen["analogue_limit_g_per_l"]
    assert 100 * added * anhydrous / (anhydrous + water) / (800 + added) == pytest.approx(mass_percent)
    assert screen["equilibrium_only"]
    assert screen["limit_g_per_l"] is None
    assert screen["status"] == "not_checked"
    assert not screen["mixture_approved"]


def test_urea_original_water_mass_basis(api_client):
    name = "CO(NH₂)₂"
    row = next(row for row in api_client.get("/fertilizers").json() if row["name"] == name)
    fp = row["material_quality"]["assay_fingerprint"]
    screen = screen_stock_solubility(name, "g", 100, 20, fp, water_mass_kg_per_l=0.8)
    assert screen["limit_g_per_l"] == pytest.approx(899.2)
    assert screen["reference_source_basis"] == "g_per_100g_water"
    # The original NOAA curve must still never extrapolate; the new independent table covers 40 C.
    from horticalc.stock_solubility import _references

    assert limit_at(_references()[name]["standard_water_mass_evidence"]["points"], 40) is None
    extended = screen_stock_solubility(name, "g", 100, 40, fp, water_mass_kg_per_l=0.8)
    assert extended["limit_g_per_l"] == pytest.approx(800 * 62.2 / 37.8)
    assert "Kirk-Othmer" in extended["source"]
    assert screen_stock_solubility(name, "g", 100, 41, fp, water_mass_kg_per_l=0.8)["limit_g_per_l"] is None


def test_crc_phase_boundary_is_not_interpolated():
    assert limit_at([[25, 44.83], [30, 49.12]], 27, [(25, 30)]) is None
    assert limit_at([[25, 44.83], [30, 49.12]], 25, [(25, 30)]) == 44.83


@pytest.mark.parametrize(
    ("grams", "minimum", "mass", "expected_export"),
    [(2500, 15, 8, False), (2500, 20, 8, True), (3000, 20, 8, False), (3000, 20, None, True)],
)
def test_documented_exceedance_blocks_export_without_destroying_calculation(
    api_client, grams, minimum, mass, expected_export
):
    name = "KNO₃"
    tank = {"liters": 10, "factor": 100, "temperature_min_c": minimum, "temperature_c": 20, "temperature_max_c": 40}
    if mass is not None:
        tank["preparation_water_mass_kg"] = mass
    response = api_client.post(
        "/stock-solutions/plan",
        json={
            "recipe": {"liters": 1000, "fertilizers": [{"name": name, "grams": grams}]},
            "settings": {
                "mode": "ab",
                "temperature_policy": "research_range",
                "tanks": {"A": tank, "B": {"liters": 10}},
                "assignments": {name: "A"},
            },
        },
    )
    assert response.status_code == 200, response.text
    plan = response.json()
    assert plan["complete"] and plan["final_solution"] is not None
    assert plan["exportable"] is expected_export
    assert plan["ingredients"][0]["reconstructed_batch_amount"] == pytest.approx(grams)
    findings = [item for item in plan["findings"] if item["code"] == "solubility_exceeds_screen"]
    if not expected_export:
        assert len(findings) == 1
        assert findings[0]["blocks_export"]
        assert findings[0]["temperature_c"] == minimum
        assert findings[0]["actual_g_per_l"] > findings[0]["limit_g_per_l"]
    elif mass is None:
        assert len(findings) == 1 and not findings[0]["blocks_export"]
    else:
        assert not findings


@pytest.mark.parametrize("current", [20, 25, 30])
def test_all_catalogue_products_in_real_stock_api(api_client, current):
    from horticalc.stock_solubility import _references

    catalogue = api_client.get("/fertilizers").json()
    assert len(catalogue) == len(_references()) == 79
    for row in catalogue:
        name = row["name"]
        response = api_client.post(
            "/stock-solutions/plan",
            json={
                "recipe": {"liters": 1000, "fertilizers": [{"name": name, "grams": 10}]},
                "settings": {
                    "mode": "ab",
                    "temperature_policy": "research_range",
                    "tanks": {
                        "A": {
                            "liters": 10,
                            "factor": 100,
                            "temperature_min_c": 15,
                            "temperature_c": current,
                            "temperature_max_c": 40,
                            "preparation_water_mass_kg": 8,
                            "preparation_water_liters": 8,
                        },
                        "B": {"liters": 10},
                    },
                    "assignments": {name: "A"},
                },
            },
        )
        assert response.status_code == 200, (name, response.text)
        plan = response.json()
        tank = plan["tanks"][0]
        item = tank["ingredients"][0]
        assert item["name"] == name
        assert item["stock_amount_per_l"] == pytest.approx(1)
        assert item["stock_amount"] == pytest.approx(10)
        assert item["reconstructed_batch_amount"] == pytest.approx(10)
        screen = item["solubility"]
        samples = [screen, *screen["temperature_range"]["samples"]]
        assert {15, current, 40} <= {sample["temperature_c"] for sample in samples}
        for sample in samples:
            assert not sample["mixture_approved"], name
            assert sample["qualification"]["scope"] == "single_product"
            limit = sample["limit_g_per_l"]
            if limit is None:
                assert sample["reason"], name
                assert sample["status"] == "not_checked", name
                assert sample["reference_headroom_g_per_l"] is None
            else:
                assert sample["reference_headroom_g_per_l"] == pytest.approx(limit - 1)
                assert sample["reference_limit_g_in_tank"] == pytest.approx(10 * limit)
                assert sample["reference_headroom_g_in_tank"] == pytest.approx(10 * (limit - 1))
            analogue = sample.get("analogue_limit_g_per_l")
            if analogue is not None:
                assert limit is None
                assert sample["analogue_headroom_g_in_tank"] == pytest.approx(10 * (analogue - 1))
        if item["unit"] == "mL":
            assert tank["total_solid_grams"] == 0
            assert tank["total_liquid_ml"] == pytest.approx(10)
        else:
            assert tank["total_solid_grams"] == pytest.approx(10)
            assert tank["total_solid_grams_per_l"] == pytest.approx(1)


def test_stock_qualification_distinguishes_recorded_and_interpolated_temperatures():
    from horticalc.stock_solubility import _references

    name = "KNO₃"
    fingerprint = _references()[name]["material_fingerprint"]
    measured = screen_stock_solubility(name, "g", 100, 20, fingerprint, water_mass_kg_per_l=0.8)
    interpolated = screen_stock_solubility(name, "g", 100, 15, fingerprint, water_mass_kg_per_l=0.8)
    historical = screen_stock_solubility(name, "g", 100, 20, fingerprint)
    assert measured["qualification"]["source_temperature_c"] == 20
    assert interpolated["qualification"]["source_temperature_c"] is None
    assert interpolated["qualification"]["temperature_method"] == "linear_interpolation"
    assert not historical["qualification"]["qualified_reference_screen"]
    assert measured["qualification"]["qualified_reference_screen"]


@pytest.mark.parametrize(
    ("name", "document", "fingerprint", "reason"),
    [
        ("KNO₃", None, "changed", "product_analysis_mismatch"),
        ("Yara Tera KRISTA MAP", None, None, "product_document_required"),
        ("Yara Tera KRISTA MAP", "unrelated-document", None, "product_document_required"),
        ("Yara Tera KRISTA MAP", "yara-krista-map-uk-12-61", "changed", "product_analysis_mismatch"),
    ],
)
def test_inapplicable_reference_never_exposes_numeric_source_evidence(name, document, fingerprint, reason):
    from horticalc.stock_solubility import _references

    fingerprint = fingerprint or _references()[name]["material_fingerprint"]
    screen = screen_stock_solubility(
        name,
        "g",
        100,
        20,
        fingerprint,
        assay_fingerprint=fingerprint,
        product_document_id=document,
        water_mass_kg_per_l=0.8,
        water_liters_per_l=0.8,
    )
    assert screen["reason"] == reason
    assert not screen["reference_applicable"]
    assert screen["limit_g_per_l"] is None
    assert screen["source"]
    for key in (
        "reference_source_points",
        "comparison_evidence",
        "comparison_limit_g_per_l",
        "unqualified_source_value",
        "standard_water_mass_evidence",
        "hydrate_masses",
    ):
        assert key not in screen


def test_aqueous_reference_cannot_be_used_as_solid():
    from horticalc.stock_solubility import _references

    name = "Phosphorsäure 15%"
    record = _references()[name]
    screen = screen_stock_solubility(name, "g", 100, 20, record["material_fingerprint"])
    assert screen["reason"] == "no_matching_product_and_basis"
    assert not screen["reference_applicable"]
    assert screen["limit_g_per_l"] is None


def test_renamed_composition_match_keeps_analogue_but_not_independent_grade_comparison():
    from horticalc.stock_solubility import _references

    record = _references()["KNO₃"]
    screen = screen_stock_solubility(
        "Independent grower label",
        "g",
        100,
        20,
        "custom",
        comparison_signature=record["comparison_signature"],
        water_liters_per_l=0.8,
    )
    assert screen["reference_applicable"]
    assert screen["analogue_limit_g_per_l"] == pytest.approx(242)
    assert screen["comparison_evidence"] is None
    assert "comparison_limit_g_per_l" not in screen
    assert screen["limit_g_per_l"] is None


@pytest.mark.parametrize(
    "name",
    [
        "Haifa MAP Monoammoniumphosphat MAP 12-61-0",
        "Haifa SOP Bio Kaliumsulfat wasserlöslich 0-0-52",
        "Phygenera Cu-EDTA 15%",
        "Phygenera Mn-EDTA 13%",
        "Yara Tera KRISTA K PLUS",
        "Compo Fetrilon 13",
    ],
)
def test_equal_assay_different_reference_never_selects_arbitrarily(name):
    from horticalc.stock_solubility import _references, screen_stock_temperature_range

    signature = _references()[name]["comparison_signature"]
    options = {
        "comparison_signature": signature,
        "water_mass_kg_per_l": 0.8,
        "water_liters_per_l": 0.8,
    }
    screen = screen_stock_solubility("Independent product", "g", 100, 20, "custom", **options)
    assert screen["reason"] == "ambiguous_composition_reference"
    assert not screen["reference_applicable"]
    assert screen["limit_g_per_l"] is None
    assert "analogue_limit_g_per_l" not in screen
    interval = screen_stock_temperature_range("Independent product", "g", 100, 15, 20, 40, "custom", **options)
    assert interval["coverage"] == "incomplete"
    assert all(sample["reason"] == "ambiguous_composition_reference" for sample in interval["samples"])


@pytest.mark.parametrize("difference", ["source", "grade", "evidence_kind", "product_document_id"])
def test_same_numeric_curve_with_conflicting_provenance_is_not_interchangeable(monkeypatch, difference):
    from horticalc import stock_solubility

    original = stock_solubility._references()["KNO₃"]
    conflicting = {**original, difference: "different"}
    signature = original["comparison_signature"]
    for records in ({"a": original, "b": conflicting}, {"b": conflicting, "a": original}):
        monkeypatch.setattr(stock_solubility, "_references", lambda records=records: records)
        screen = screen_stock_solubility("Independent product", "g", 100, 20, "custom", comparison_signature=signature)
        assert screen["reason"] == "ambiguous_composition_reference"
        assert screen["limit_g_per_l"] is None


def test_identical_duplicate_evidence_can_only_be_used_as_analogue(monkeypatch):
    from horticalc import stock_solubility

    original = stock_solubility._references()["KNO₃"]
    duplicate = {**original, "material_fingerprint": "another"}
    monkeypatch.setattr(stock_solubility, "_references", lambda: {"a": original, "b": duplicate})
    screen = screen_stock_solubility(
        "Independent product", "g", 100, 20, "custom", comparison_signature=original["comparison_signature"]
    )
    assert screen["reference_applicable"]
    assert screen["analogue_limit_g_per_l"] == pytest.approx(242)
    assert screen["limit_g_per_l"] is None


@pytest.mark.parametrize(
    "change",
    [
        {"source": " "},
        {"notes": ""},
        {"points": [[20, 1], [20, 2]]},
        {"points": []},
        {"source_basis": "g_per_unknown"},
        {"analogue_only": "yes"},
        {"material_fingerprint": "invalid"},
        {"comparison_signature": {"unit": "g"}},
        {"excluded_intervals": [[30, 20]]},
        {"comparison_evidence": {}},
        {"comparison_evidence": {"source": "s", "basis": "g_per_l_water", "temperature_c": 20, "value": -1}},
        {"standard_water_mass_evidence": {"basis": "mass_percent_solute", "source": "s", "points": [[20, 100]]}},
        {"standard_water_mass_evidence": {"basis": "mass_percent_anhydrous", "source": "s", "points": [[20, 25]]}},
    ],
)
def test_invalid_packaged_reference_data_cannot_enter_calculation(change):
    from horticalc.stock_solubility import _references, _validate_reference_bank

    record = {**_references()["KNO₃"], **change}
    with pytest.raises(ValueError, match="Invalid solubility reference"):
        _validate_reference_bank({"KNO₃": record})


def test_reference_bank_rejects_duplicate_json_keys_and_accepts_explicitly_unresolved_entries():
    import json

    from horticalc.stock_solubility import _references, _unique_reference_keys, _validate_reference_bank

    with pytest.raises(ValueError, match="Duplicate solubility reference key"):
        json.loads('{"x": {"points": [], "points": []}}', object_pairs_hook=_unique_reference_keys)
    records = _references()
    assert _validate_reference_bank(records) is records
    assert len(records) == 79
    assert sum(record.get("analogue_only", False) for record in records.values()) == 25
    assert sum(record.get("assessment_kind") == "aqueous_solution" for record in records.values()) == 5


@pytest.mark.parametrize(("mass", "volume"), [(8, 4), (4, 8), (8000, 8), (8, 8000)])
def test_inconsistent_preparation_water_measurements_are_rejected(mass, volume):
    from horticalc.stock_solutions import StockTank

    with pytest.raises(ValueError, match="Preparation water mass and volume disagree"):
        StockTank(liters=10, preparation_water_mass_kg=mass, preparation_water_liters=volume)


@pytest.mark.parametrize(("mass", "volume"), [(8, 8), (7.94, 8), (8, None), (None, 8)])
def test_preparation_water_checks_do_not_invent_missing_measurements(mass, volume):
    from horticalc.stock_solutions import StockTank

    tank = StockTank(liters=10, preparation_water_mass_kg=mass, preparation_water_liters=volume)
    assert tank.preparation_water_mass_kg == mass
    assert tank.preparation_water_liters == volume


def test_preparation_water_consistency_reaches_real_plan_api(api_client):
    name = "KNO₃"
    tank = {
        "liters": 10,
        "factor": 100,
        "temperature_c": 25,
        "preparation_water_mass_kg": 7.98,
        "preparation_water_liters": 8,
    }
    payload = {
        "recipe": {"liters": 1000, "fertilizers": [{"name": name, "grams": 1000}]},
        "settings": {
            "mode": "ab",
            "temperature_policy": "research_range",
            "tanks": {"A": tank, "B": {"liters": 10}},
            "assignments": {name: "A"},
        },
    }
    response = api_client.post("/stock-solutions/plan", json=payload)
    assert response.status_code == 200, response.text
    plan = response.json()
    assert plan["tanks"][0]["preparation_water_density_kg_per_l"] == pytest.approx(7.98 / 8)
    screen = plan["ingredients"][0]["solubility"]
    assert screen["limit_g_per_l"] == pytest.approx(798 * 27.7 / 72.3)
    tank["preparation_water_mass_kg"] = 4
    invalid = api_client.post("/stock-solutions/plan", json=payload)
    assert invalid.status_code == 422, invalid.text
    assert "Preparation water mass and volume disagree" in invalid.text


def test_all_19_historical_references_are_unqualified_and_name_missing_inputs():
    from horticalc.stock_solubility import _references

    records = {name: record for name, record in _references().items() if "source_basis" not in record}
    assert len(records) == 19
    for name, record in records.items():
        historical = screen_stock_solubility(name, "g", 100, 20, record["material_fingerprint"])
        assert historical["reference_limit_kind"] == "historical_density_one_screen", name
        assert not historical["qualification"]["qualified_reference_screen"], name
        assert "historical_density_one_screen" in historical["qualification"]["unverified"], name
        assert "missing_preparation_water_mass" in historical["historical_reference_requirements"], name
        assert ("product_document_required" in historical["historical_reference_requirements"]) == bool(
            record.get("water_basis_evidence")
        )
        raw = record.get("water_basis_evidence") or {}
        actual = screen_stock_solubility(
            name,
            "g",
            100,
            20,
            record["material_fingerprint"],
            assay_fingerprint=record["material_fingerprint"],
            product_document_id=raw.get("product_document_id"),
            water_mass_kg_per_l=0.8,
        )
        assert actual["density_assumed_g_per_ml"] is None, name
        assert "historical_reference_requirements" not in actual, name
        assert not actual["mixture_approved"], name


def test_all_25_analogue_records_have_reviewed_source_and_never_approve_target_grade():
    from collections import Counter

    from horticalc.stock_solubility import _references

    records = {name: row for name, row in _references().items() if row.get("analogue_only")}
    assert len(records) == 25
    assert Counter(row["analogue_review"]["relation"] for row in records.values()) == {
        "same_salt_formula": 8,
        "formula_phase_unverified": 1,
        "related_grade": 3,
        "same_metal_ligand": 4,
        "related_trace_blend": 2,
        "macro_grade_only": 7,
    }
    for name, row in records.items():
        review = row["analogue_review"]
        fingerprint = row["material_fingerprint"]
        for temperature, value in row["points"]:
            screen = screen_stock_solubility(
                name,
                "g",
                100,
                temperature,
                fingerprint,
                assay_fingerprint=fingerprint,
                product_document_id=row.get("product_document_id"),
                water_mass_kg_per_l=0.8,
                water_liters_per_l=0.8,
            )
            assert screen["reference_applicable"], name
            assert screen["analogue_review"] == review
            assert screen["qualification"]["analogue_relation"] == review["relation"]
            assert not screen["qualification"]["qualified_reference_screen"]
            assert not screen["mixture_approved"]
            assert screen["status"] == "not_checked"
            assert screen["limit_g_per_l"] is None
            if row["source_basis"] == "unknown_volume_basis":
                assert screen["reason"] == "ambiguous_source_basis"
                assert "analogue_limit_g_per_l" not in screen
            else:
                factor = 8 if row["source_basis"] == "g_per_100g_water" else 0.8
                assert screen["analogue_limit_g_per_l"] == pytest.approx(value * factor)


@pytest.mark.parametrize("review", [None, {}, {"relation": "exact_grade", "source_check": "s"}])
def test_unreviewed_or_invalid_analogue_cannot_enter_reference_bank(review):
    from horticalc.stock_solubility import _references, _validate_reference_bank

    name = "Mn(NO3)2"
    record = {**_references()[name], "analogue_review": review}
    with pytest.raises(ValueError, match="Analogue requires|Invalid analogue"):
        _validate_reference_bank({name: record})


def test_analogue_review_is_not_exposed_on_mismatched_analysis():
    from horticalc.stock_solubility import _references

    name = "Mn(NO3)2"
    assert _references()[name]["analogue_review"]
    screen = screen_stock_solubility(name, "g", 100, 20, "different")
    assert screen["reason"] == "product_analysis_mismatch"
    assert "analogue_review" not in screen
    assert screen["qualification"]["analogue_relation"] is None


def test_all_18_unresolved_solid_volume_bases_remain_unqualified_even_with_measured_water():
    from horticalc.stock_solubility import _references

    records = {
        name: row
        for name, row in _references().items()
        if row.get("source_basis") == "unknown_volume_basis" and row.get("assessment_kind") != "aqueous_solution"
    }
    assert len(records) == 18
    for name, row in records.items():
        for temperature in (15, 20, 25, 30, 40):
            screen = screen_stock_solubility(
                name,
                "g",
                100,
                temperature,
                row["material_fingerprint"],
                assay_fingerprint=row["material_fingerprint"],
                product_document_id=row.get("product_document_id"),
                water_mass_kg_per_l=0.8,
                water_liters_per_l=0.8,
            )
            assert screen["reason"] == "ambiguous_source_basis", name
            assert screen["basis_review"] == row["basis_review"]
            assert "volume_denominator" in screen["qualification"]["unverified"]
            assert ("source_temperature" in screen["qualification"]["unverified"]) == (not row["points"])
            assert screen["limit_g_per_l"] is None
            assert screen["reference_headroom_g_per_l"] is None
            assert "analogue_limit_g_per_l" not in screen
            assert not screen["qualification"]["qualified_reference_screen"]
            assert not screen["mixture_approved"]


@pytest.mark.parametrize("review", [None, {}, {"source_check": "s", "missing": []}])
def test_unresolved_basis_requires_review(review):
    from horticalc.stock_solubility import _references, _validate_reference_bank

    name = "Yara Tera CALCINIT"
    record = {**_references()[name], "basis_review": review}
    with pytest.raises(ValueError, match="Ambiguous volume basis requires"):
        _validate_reference_bank({name: record})


def test_chelate_preparation_guidance_is_not_saturation_limit():
    from horticalc.stock_solubility import _references

    name = "Green House Feeding Ca-EDTA"
    row = _references()[name]
    options = {
        "assay_fingerprint": row["material_fingerprint"],
        "product_document_id": row["product_document_id"],
    }
    for temperature in (15, 20, 25, 30, 40):
        for concentration in (50, 72, 100, 300):
            screen = screen_stock_solubility(
                name,
                "g",
                concentration,
                temperature,
                row["material_fingerprint"],
                water_liters_per_l=0.8,
                **options,
            )
            guidance = screen["stock_preparation_guidance"]
            assert guidance["value"] == 90
            assert guidance["normalized_g_per_l"] == pytest.approx(72)
            assert guidance["above_recommendation"] == (concentration > 72)
            assert guidance["temperature_c"] is None
            assert not guidance["is_saturation_limit"]
            assert screen["unqualified_source_value"] == 300
            assert screen["reason"] == "reference_temperature_unspecified"
            assert "source_temperature" in screen["qualification"]["unverified"]
            assert screen["limit_g_per_l"] is None
            assert not screen["qualification"]["qualified_reference_screen"]
    missing = screen_stock_solubility(name, "g", 50, 20, row["material_fingerprint"], **options)
    assert missing["stock_preparation_guidance"]["normalized_g_per_l"] is None
    assert missing["stock_preparation_guidance"]["above_recommendation"] is None
    unmatched = screen_stock_solubility(name, "g", 50, 20, "different", assay_fingerprint="different")
    assert "stock_preparation_guidance" not in unmatched
    analogue = screen_stock_solubility(
        "Other Ca-EDTA grade", "g", 50, 20, "custom", comparison_signature=row["comparison_signature"]
    )
    assert "stock_preparation_guidance" not in analogue


@pytest.mark.parametrize("change", [{"temperature_c": 20}, {"value": 0}, {"basis": "unknown_volume_basis"}])
def test_invalid_chelate_preparation_guidance_rejected(change):
    from horticalc.stock_solubility import _references, _validate_reference_bank

    name = "Green House Feeding Ca-EDTA"
    row = _references()[name]
    record = {**row, "stock_preparation_guidance": {**row["stock_preparation_guidance"], **change}}
    with pytest.raises(ValueError, match="Invalid non-temperature-qualified stock preparation guidance"):
        _validate_reference_bank({name: record})


def test_all_chelate_and_trace_blend_records_never_borrow_saturation_limits():
    from horticalc.stock_solubility import _references

    records = {
        name: row
        for name, row in _references().items()
        if row["comparison_signature"]["family_id"].endswith(("_edta", "_dtpa", "_eddha"))
        or row["comparison_signature"]["family_id"] == "trace_mix"
    }
    assert len(records) == 13
    for name, row in records.items():
        for temperature in (15, 20, 25, 30, 40):
            screen = screen_stock_solubility(
                name,
                "g",
                100,
                temperature,
                row["material_fingerprint"],
                assay_fingerprint=row["material_fingerprint"],
                product_document_id=row.get("product_document_id"),
                water_mass_kg_per_l=0.8,
                water_liters_per_l=0.8,
            )
            assert screen["reference_applicable"], name
            assert screen["limit_g_per_l"] is None
            assert not screen["qualification"]["qualified_reference_screen"]
            assert not screen["mixture_approved"]
            assert screen["reason"] in {"ambiguous_source_basis", "reference_temperature_unspecified"}


def test_npk_source_assay_comparison_for_all_nine_grades():
    from horticalc.stock_solubility import _references

    rows = {name: row for name, row in _references().items() if row["comparison_signature"]["family_id"] == "npk"}
    assert len(rows) == 9
    for name, row in rows.items():
        fingerprint = row["material_fingerprint"]
        temperature = row["points"][0][0]
        screen = screen_stock_solubility(
            name,
            "g",
            100,
            temperature,
            fingerprint,
            assay_fingerprint=fingerprint,
            product_document_id=row.get("product_document_id"),
            water_liters_per_l=0.8,
        )
        comparison = screen["npk_assay_comparison"]
        assert comparison["same_declared_assay"] == (not row.get("analogue_only", False))
        for key, value in comparison["difference_percentage_points"].items():
            assert value == pytest.approx(
                100 * row["comparison_signature"]["comp"][key] - row["npk_source_assay_percent"][key]
            )
        if row.get("analogue_only"):
            assert screen["limit_g_per_l"] is None
        assert not screen["mixture_approved"]


def test_all_five_aqueous_grades_report_nominal_mass_not_saturation():
    from horticalc.stock_solubility import _references

    rows = {name: row for name, row in _references().items() if row.get("assessment_kind") == "aqueous_solution"}
    assert len(rows) == 5
    for name, row in rows.items():
        screen = screen_stock_solubility(name, "mL", 100, 20, row["material_fingerprint"])
        dose = screen["aqueous_dose"]
        density = row["comparison_signature"]["weight_factor"]
        assert dose["nominal_mass_g_per_l"] == pytest.approx(100 * density)
        assert dose["volume_percent"] == 10
        assert dose["density_is_nominal"] and not dose["dilution_approved"]
        for key, value in row["comparison_signature"]["comp"].items():
            assert dose["declared_nutrient_g_per_l"][key] == pytest.approx(100 * density * value)
        assert screen["limit_g_per_l"] is None
        assert screen["reason"] == "unsupported_liquid_basis"
        assert not screen["mixture_approved"]
        assert "aqueous_dose" not in screen_stock_solubility(name, "g", 100, 20, row["material_fingerprint"])


def test_urea_extended_range_uses_one_source_without_splicing():
    from horticalc.stock_solubility import _references, screen_stock_temperature_range

    name = "CO(NH₂)₂"
    fp = _references()[name]["material_fingerprint"]
    interval = screen_stock_temperature_range(name, "g", 100, 15, 25, 40, fp, water_mass_kg_per_l=0.8)
    assert interval["qualified_coverage"] == "full_reference_interval"
    for sample in interval["samples"]:
        assert "Kirk-Othmer" in sample["source"]
        expected = limit_at([[0, 41], [20, 51.6], [40, 62.2]], sample["temperature_c"])
        assert sample["limit_g_per_l"] == pytest.approx(800 * expected / (100 - expected))
    historical = screen_stock_temperature_range(name, "g", 100, 15, 20, 25, fp)
    assert historical["coverage"] == "full_reference_interval"
    assert historical["qualified_coverage"] == "incomplete"


def test_interpolation_cannot_cross_even_partially_overlapping_phase_gap():
    assert limit_at([[20, 100], [40, 200]], 25, [(27, 30)]) is None
    assert limit_at([[20, 100], [40, 200]], 35, [(27, 30)]) is None
    assert limit_at([[20, 100], [40, 200]], 20, [(27, 30)]) == 100


def test_npktools_actual_table_entries_match_packaged_references():
    import csv
    from pathlib import Path

    from horticalc.stock_solubility import _references

    path = Path(__file__).parent / "fixtures/npktools_reference/solubility_20c.csv"
    with path.open(encoding="utf-8", newline="") as stream:
        table = {row["material"]: float(row["g_per_l_water"]) for row in csv.DictReader(stream)}
    pairs = {
        "Calcium Nitrate Tetrahydrate": "Ca(NO₃)₂·4H₂O",
        "Potassium Nitrate": "KNO₃",
        "Magnesium Sulfate Heptahydrate (MGS)": "MgSO₄·7H₂O",
        "Magnesium Nitrate Hexahydrate (MAG)": "Mg(NO₃)₂·6H₂O",
        "Potassium Dihydrogen Phosphate (MKP)": "KH₂PO₄",
        "Potassium Dibasic Phosphate": "K₂HPO₄",
        "Monoammonium Phosphate": "NH₄H₂PO₄",
        "Potassium Sulfate (SOP)": "K₂SO₄",
        "Ammonium Sulfate": "(NH₄)₂SO₄",
        "Ammonium Nitrate": "NH₄NO₃",
        "Ammonium Chloride": "NH4Cl",
        "Potassium Chloride": "KCl",
        "Urea": "CO(NH₂)₂",
        "Boric Acid": "H₃BO₃",
        "Sodium Borate Decahydrate": "Na2B4O7·10H2O (theoretical)",
        "Iron(II) Sulfate Heptahydrate": "FeSO4·7H2O",
        "Copper Sulfate Pentahydrate": "CuSO₄·5H₂O",
        "Zinc Sulfate Monohydrate": "ZnSO4·H2O",
        "Sodium Molybdate Dihydrate": "Na₂MoO₄·2H₂O",
    }
    assert set(table) - set(pairs) == {"Calcium Monobasic Phosphate"}
    for source_name, target_name in pairs.items():
        record = _references()[target_name]
        if "comparison_evidence" in record:
            comparison = record["comparison_evidence"]
            assert comparison["basis"] == "g_per_l_water"
            assert comparison["temperature_c"] == 20
            assert comparison["value"] == table[source_name]
        else:
            assert record["source_basis"] == "g_per_l_water"
            assert record["points"] == [[20, table[source_name]]]


@pytest.mark.parametrize(
    ("name", "percent", "source"),
    [
        ("NH4Cl", 27.27, "CRC Handbook"),
        ("Na2B4O7·10H2O (theoretical)", 4.70, "U.S. Borax"),
    ],
)
def test_new_full_temperature_references_preserve_npktools_points(name, percent, source):
    from horticalc.stock_solubility import _references, screen_stock_temperature_range

    row = _references()[name]
    fp = row["material_fingerprint"]
    actual = screen_stock_solubility(name, "g", 100, 20, fp, water_mass_kg_per_l=0.8)
    assert actual["limit_g_per_l"] == pytest.approx(800 * percent / (100 - percent))
    assert source in actual["source"]
    original = screen_stock_solubility(name, "g", 100, 20, fp, water_liters_per_l=0.8)
    assert original["limit_g_per_l"] == pytest.approx(row["points"][0][1] * 0.8)
    interval = screen_stock_temperature_range(name, "g", 100, 15, 25, 40, fp, water_mass_kg_per_l=0.8)
    assert interval["qualified_coverage"] == "full_reference_interval"
    assert all(source in sample["source"] for sample in interval["samples"])


def test_current_and_temperature_range_use_same_urea_reference_in_actual_tank(api_client):
    name = "CO(NH₂)₂"
    response = api_client.post(
        "/stock-solutions/plan",
        json={
            "recipe": {"liters": 1000, "fertilizers": [{"name": name, "grams": 100}]},
            "settings": {
                "mode": "ab",
                "temperature_policy": "research_range",
                "tanks": {
                    "A": {
                        "liters": 10,
                        "factor": 100,
                        "temperature_min_c": 15,
                        "temperature_c": 25,
                        "temperature_max_c": 40,
                        "preparation_water_mass_kg": 8,
                    },
                    "B": {"liters": 10},
                },
                "assignments": {name: "A"},
            },
        },
    )
    assert response.status_code == 200, response.text
    screen = response.json()["ingredients"][0]["solubility"]
    current = next(sample for sample in screen["temperature_range"]["samples"] if sample["temperature_c"] == 25)
    assert "Kirk-Othmer" in screen["source"]
    assert current["source"] == screen["source"]
    assert current["limit_g_per_l"] == screen["limit_g_per_l"]
    assert screen["temperature_range"]["qualified_coverage"] == "full_reference_interval"
