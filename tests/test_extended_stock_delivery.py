import pytest


@pytest.mark.parametrize("mode,count", [("direct", 0), ("ab", 2), *(("multi", count) for count in range(2, 13))])
def test_delivery_modes_reconstruct_final_nutrients(api_client, mode, count):
    names = [
        "KNO₃",
        "KH₂PO₄",
        "K₂SO₄",
        "MgSO₄·7H₂O",
        "NH₄H₂PO₄",
        "H₃BO₃",
        "CuSO₄·5H₂O",
        "K₂HPO₄",
        "(NH₄)₂SO₄",
        "NH₄NO₃",
        "CO(NH₂)₂",
        "KCl",
    ]
    names = names[: count or 2]
    tanks = {
        name: {"liters": 10, "factor": 100, "temperature_c": 20, "injection_flow_l_per_h": 10}
        for name in "ABCDEFGHIJKL"[:count]
    }
    recipe = {
        "liters": 1000,
        "fertilizers": [{"name": name, "grams": 10} for name in names],
        "water_mg_l": {"Ca": 30},
    }
    payload = {
        "recipe": recipe,
        "settings": {
            "schema_version": 2,
            "mode": mode,
            "final_flow_l_per_h": 1000,
            "tanks": tanks,
            "assignments": dict(zip(names, tanks, strict=False)),
        },
    }
    response = api_client.post("/stock-solutions/plan", json=payload)
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["mode"] == mode
    assert data["exportable"] and len(data["tanks"]) == count
    delivery = data["delivery"]
    assert delivery["duration_h"] == 1
    assert delivery["preparation_temperature_c"] == 25
    assert delivery["temperature_is_assumed"]
    assert delivery["temperature_policy"] == "fixed_25"
    assert delivery["carrier_water_liters"] + delivery["stock_injected_liters"] == pytest.approx(1000)
    assert delivery["stock_injected_liters"] == pytest.approx(10 * count)
    calculation = api_client.post("/calculate", json=recipe).json()
    final = data["final_solution"]
    assert final["fertilizer_elements_mg_per_l"] == pytest.approx(calculation["fertilizer_elements_mg_per_l"])
    assert final["water_elements_mg_per_l"]["Ca"] == pytest.approx(30 * (1 - count / 100))
    linked = data["precipitation_chemistry"]["recipe_linked"]
    assert not linked["physical_approval"]
    assert linked["fully_mixed_final"]["known_elements_mg_per_l"] == pytest.approx(final["elements_mg_per_l"])
    assert linked["local_mixing"] == "not_inferred_without_geometry_and_local_temperatures"
    for tank in data["tanks"]:
        inventory = linked["tanks"][tank["id"]]
        assert inventory["status"] == "incomplete"
        assert inventory["preparation_water_basis"] == "ion_free_assumption"
        assert tank["required_injection_flow_l_per_h"] == 10
        assert tank["ingredients"][0]["reconstructed_batch_amount"] == pytest.approx(10)
        assert tank["ingredients"][0]["solubility"]["status"] == "within_reference"
        assert tank["ingredients"][0]["solubility"]["temperature_c"] == 25
        assert tank["temperature_c"] == 25

    # The same preparation remains available when the final session path sees no carrier flow.
    channels = ["main", *(tanks or ["direct"])]
    meter = {"raw_unit": "register", "raw_low": 0, "raw_high": 10, "flow_low_m3_h": 0, "flow_high_m3_h": 10}
    profile = {
        "profile_id": "stop-matrix",
        "revision": 1,
        "name": "Stop matrix",
        "transport": "manual",
        "flowmeters": dict.fromkeys(channels, meter),
    }
    descriptor = api_client.post("/stock-solutions/equipment-profile/validate", json=profile)
    assert descriptor.status_code == 200, descriptor.text
    payload["session_preview"] = {
        "session_id": "loss-of-flow",
        "profile": profile,
        "profile_fingerprint": descriptor.json()["fingerprint"],
        "evaluated_at_s": 100,
        "max_sample_age_s": 2,
        "minimum_main_flow_m3_h": 0.01,
        "tolerance_percent": 5,
        "communication_ok": True,
        "previous_stop_latched": False,
        "main_flow_basis": "final" if mode == "direct" else "carrier",
        "samples": {
            channel: {"sampled_at_s": 100, "quality": "good", "raw_unit": "register", "raw": 0} for channel in channels
        },
    }
    stopped = api_client.post("/stock-solutions/plan", json=payload)
    assert stopped.status_code == 200, stopped.text
    output = stopped.json()
    assert output["final_solution"] == final
    assert "insufficient_main_flow" in output["session_preview"]["stop_reasons"]
    assert output["session_preview"]["stop_latched_preview"]
    assert not output["session_preview"]["mode_review"]["pump_setpoints"]

    # C16.8: every accepted preparation layout stays independently exportable,
    # while all four industrial modes reject missing live safety evidence.
    for control_mode in ("proportional", "fixed_session", "target_ec", "hybrid"):
        payload["session_preview"]["mode_settings"] = {"mode": control_mode, "industrial_review": True}
        response = api_client.post("/stock-solutions/plan", json=payload)
        assert response.status_code == 200, (mode, count, control_mode, response.text)
        reviewed = response.json()
        assert reviewed["exportable"]
        assert reviewed["final_solution"] == final
        industrial = reviewed["session_preview"]
        assert industrial["mode_review"]["mode"] == control_mode
        assert industrial["stop_required"]
        assert industrial["targets"] is None
        assert industrial["hardware_command"] is False
        assert "ec_outlet:invalid_or_missing_sample" in industrial["stop_reasons"]
        assert "pressure:industrial_limit_required" in industrial["stop_reasons"]
        assert "level:industrial_limit_required" in industrial["stop_reasons"]
        assert industrial["mode_review"]["industrial_readiness"]["execution_authorized"] is False


def test_stock_solubility_and_invalid_injector_flow_are_visible(api_client):
    response = api_client.post(
        "/stock-solutions/plan",
        json={
            "recipe": {"liters": 1000, "fertilizers": [{"name": "KNO₃", "grams": 4000}]},
            "settings": {
                "schema_version": 2,
                "mode": "ab",
                "final_flow_l_per_h": 1000,
                "tanks": {
                    "A": {"liters": 10, "factor": 100, "temperature_c": 20, "injection_flow_l_per_h": 9},
                    "B": {"liters": 10},
                },
                "assignments": {"KNO₃": "A"},
            },
        },
    )
    assert response.status_code == 200, response.text
    data = response.json()
    assert not data["exportable"]
    assert {row["code"] for row in data["findings"]} >= {"solubility_exceeds_screen", "injection_flow_mismatch"}
    assert data["ingredients"][0]["solubility"]["source"]


def test_stock_reference_requires_measured_temperature_and_matching_grade():
    from horticalc.data_io import load_fertilizers
    from horticalc.stock_solubility import screen_stock_solubility
    from horticalc.stock_solutions import material_fingerprint

    fingerprint = material_fingerprint(load_fertilizers()["KNO₃"])
    known = screen_stock_solubility("KNO₃", "g", 100, 20, fingerprint)
    assert known["status"] == "within_reference"
    assert known["limit_g_per_l"] is not None
    for name, temperature in (("KNO₃", None), ("KNO₃", 95), ("Yara Tera KRISTA MAP", 20)):
        unspecified = screen_stock_solubility(name, "g", 100, temperature, fingerprint)
        assert unspecified["status"] == "not_checked"
        assert unspecified["limit_g_per_l"] is None
    assert screen_stock_solubility("KNO₃", "g", 100, 20, "wrong grade")["status"] == "not_checked"


@pytest.mark.parametrize("mode,count", [("direct", 0), ("ab", 2), *(("multi", count) for count in range(2, 13))])
def test_lab_21666_recipe_delivers_same_fertilizer_inventory(api_client, mode, count):
    from tests.test_agrinest_yara_soil import FERTILIZERS, PROFILE, WATER

    water = {**WATER, "NH4": "Trace", "Mn": "<0.01"}
    profile = api_client.get("/nutrient-solutions/" + PROFILE)
    assert profile.status_code == 200, profile.text
    targets = profile.json()["targets_mg_per_l"]
    assert targets["N_total"] == 131 and targets["K"] == 156
    solved = api_client.post(
        "/solve",
        json={
            "liters": 1000,
            "targets": targets,
            "water_profile": {"mg_per_l": water, "osmosis_percent": 0},
            "fertilizers_allowed": FERTILIZERS
            + ["MnSO₄·H₂O", "ZnSO₄·7H₂O", "CuSO₄·5H₂O", "H₃BO₃", "Yara Tera KRISTA MAP"],
            "solver_config": {"balanced_nutrients": True},
        },
    )
    assert solved.status_code == 200, solved.text
    result = solved.json()
    rows = result["nutrient_diagnostics"]["elements"]
    assert rows["S"]["water_excess_mg_per_l"] == pytest.approx(9.72409, abs=0.001)
    assert rows["B"]["water_excess_mg_per_l"] == pytest.approx(0.492)
    assert rows["N_NH4"]["water_mg_per_l"] is None
    assert rows["Mn"]["water_mg_per_l"] is None
    recipe = {"liters": 1000, "water_mg_l": water, "fertilizers": result["fertilizers"]}
    direct = api_client.post(
        "/stock-solutions/plan", json={"recipe": recipe, "settings": {"schema_version": 2, "mode": "direct"}}
    )
    assert direct.status_code == 200, direct.text
    configured = {
        name: {"liters": 10, "factor": 100, "temperature_c": 20, "injection_flow_l_per_h": 10}
        for name in "ABCDEFGHIJKL"[:count]
    }
    settings = {"schema_version": 2, "mode": mode, "tanks": configured, "final_flow_l_per_h": 1000}
    stock = api_client.post(
        "/stock-solutions/plan",
        json={"recipe": recipe, "settings": settings, "suggest_assignments": mode != "direct"},
    )
    assert stock.status_code == 200, stock.text
    plan = stock.json()
    assert plan["complete"], plan["findings"]
    assert plan["mode"] == mode
    assert len(plan["settings"]["tanks"]) == count
    # If automatic allocation leaves spare tanks, exercise them by splitting
    # already compatible groups. Never invent fertilizer doses for empty tanks.
    if mode != "direct":
        assignments = {item["name"]: item["assignment"] for item in plan["ingredients"]}
        for tank in configured:
            if tank in assignments.values():
                continue
            for name, assigned in assignments.items():
                if list(assignments.values()).count(assigned) > 1:
                    assignments[name] = tank
                    break
        stock = api_client.post(
            "/stock-solutions/plan",
            json={"recipe": recipe, "settings": {**settings, "assignments": assignments}},
        )
        assert stock.status_code == 200, stock.text
        plan = stock.json()
        assert plan["complete"], plan["findings"]
        assert len(plan["tanks"]) == min(count, len(plan["ingredients"]))
    final = plan["final_solution"]
    direct_final = direct.json()["final_solution"]
    expected_doses = {item["name"]: item["grams"] for item in recipe["fertilizers"] if item["grams"] > 0}
    if mode == "direct":
        reconstructed = {item["name"]: item["recipe_amount"] for item in plan["ingredients"]}
    else:
        reconstructed = {
            item["name"]: item["stock_amount"] * tank["dose_ml"] / 1000 / tank["liters"]
            for tank in plan["tanks"]
            for item in tank["ingredients"]
        }
        for tank in plan["tanks"]:
            assert tank["required_injection_flow_l_per_h"] == pytest.approx(10)
    assert reconstructed == pytest.approx(expected_doses)
    assert final["fertilizer_elements_mg_per_l"] == pytest.approx(direct_final["fertilizer_elements_mg_per_l"])
    delivery = plan["delivery"]
    assert delivery["stock_injected_liters"] == pytest.approx(10 * len(plan["tanks"]))
    assert delivery["carrier_water_liters"] + delivery["stock_injected_liters"] == pytest.approx(1000)
    water_fraction = delivery["carrier_water_liters"] / 1000
    for key, value in direct_final["water_elements_mg_per_l"].items():
        assert final["water_elements_mg_per_l"][key] == pytest.approx(value * water_fraction)
    assert final["water_calculation_provisional"]
    assert final["water_elements_verified_mg_per_l"]["Mn"] is None
    assert final["final_elements_verified_mg_per_l"]["N_NH4"] is None
    assert final["water_evidence"]["Mn"]["status"] == "below_detection_limit"
    assert delivery["mixed_stock_solubility"] == ("not_verified" if mode != "direct" else "not_applicable")
    assert not plan["precipitation_chemistry"]["recipe_linked"]["physical_approval"]
    assert not any(finding["code"] == "injection_flow_mismatch" for finding in plan["findings"])

    # Exercise the actual injection API with the solved reference recipe and
    # persisted preparation, not a second simplified recipe.
    bases = [("final", 1000)]
    if mode != "direct":
        bases.append(("carrier", delivery["carrier_water_liters"]))
    previous_draft = None
    for basis, flow in bases:
        response = api_client.post(
            "/stock-solutions/plan",
            json={
                "recipe": recipe,
                "settings": plan["settings"],
                "injection": {"flow_basis": basis, "flow_l_per_h": flow},
            },
        )
        assert response.status_code == 200, response.text
        actual = response.json()
        injection = actual["injection_plan"]
        draft = injection["controller_draft"]
        assert injection["final_flow_l_per_h"] == pytest.approx(1000)
        assert injection["duration_h"] == pytest.approx(1)
        assert draft["hardware_command"] is False
        assert draft["authorization"] == "not_authorized"
        assert actual["final_solution"]["fertilizer_elements_mg_per_l"] == pytest.approx(
            final["fertilizer_elements_mg_per_l"]
        )
        assert actual["final_solution"]["water_elements_mg_per_l"] == pytest.approx(final["water_elements_mg_per_l"])
        channel_volumes = {row["channel_id"]: row["required_liters"] for row in injection["channels"]}
        expected = (
            {"direct": 1000} if mode == "direct" else {tank["id"]: tank["dose_ml"] / 1000 for tank in plan["tanks"]}
        )
        assert channel_volumes == pytest.approx(expected)
        assert {row["channel_id"]: row["required_flow_l_per_h"] for row in injection["channels"]} == pytest.approx(
            expected
        )
        if previous_draft is not None:
            assert draft["preparation_fingerprint"] == previous_draft["preparation_fingerprint"]
        previous_draft = draft


@pytest.mark.parametrize(
    "name,limit",
    [
        ("NH₄NO₃", 655),
        ("CaCl₂·2H₂O", 558.1),
        ("FeSO4·7H2O", 380.7),
        ("Mg(NO₃)₂·6H₂O", 705.3),
        ("KCl", 253.9),
        ("Na₂MoO₄·2H₂O", 462.9),
        ("CO(NH₂)₂", 529.2),
        ("ZnSO4·H2O", 389.1),
    ],
)
def test_extended_single_product_reference_coverage(name, limit):
    from horticalc.data_io import load_fertilizers
    from horticalc.stock_solubility import screen_stock_solubility
    from horticalc.stock_solutions import material_fingerprint

    fingerprint = material_fingerprint(load_fertilizers()[name])
    result = screen_stock_solubility(name, "g", limit / 2, 20, fingerprint)
    assert result["status"] == "within_reference"
    assert result["limit_g_per_l"] == pytest.approx(limit)
    assert result["reference_occupancy_percent"] == pytest.approx(50)
    assert result["reference_headroom_g_per_l"] == pytest.approx(limit / 2)
    assert result["source"]
    excess = screen_stock_solubility(name, "g", limit * 1.1, 20, fingerprint)
    assert excess["status"] == "above_reference"
    assert excess["reference_headroom_g_per_l"] < 0
    mismatch = screen_stock_solubility(name, "g", 100, 20, "changed")
    assert mismatch["reason"] == "product_analysis_mismatch"
    assert mismatch["reference_occupancy_percent"] is None


def test_uncovered_catalogue_product_reports_concentration_without_limit():
    from horticalc.stock_solubility import screen_stock_solubility

    result = screen_stock_solubility("unknown product", "g", 12, 20, "unknown")
    assert result["status"] == "not_checked"
    assert result["concentration_per_l"] == 12
    assert result["concentration_unit"] == "g/L"
    assert result["limit_g_per_l"] is None
    assert result["reference_headroom_g_per_l"] is None


def test_manufacturer_map_reference_uses_product_specific_assay():
    from horticalc.data_io import load_fertilizers
    from horticalc.stock_solubility import screen_stock_solubility
    from horticalc.stock_solutions import material_fingerprint

    name = "Haifa MAP Monoammoniumphosphat MAP 12-61-0"
    fingerprint = material_fingerprint(load_fertilizers()[name])
    result = screen_stock_solubility(name, "g", 100, 20, fingerprint)
    assert result["status"] == "within_reference"
    assert result["limit_g_per_l"] == pytest.approx(272.1)
    assert result["reference_grade"] == "technical grade 12-61-0"
    assert "Haifa Group" in result["source"]
    assert "not measured" in result["reference_notes"]
    assert screen_stock_solubility(name, "g", 100, 41, fingerprint)["status"] == "not_checked"
    assert screen_stock_solubility(name, "g", 100, 20, "different")["status"] == "not_checked"


@pytest.mark.parametrize("temperature,status", [(None, "not_checked"), (18, "above_reference"), (95, "not_checked")])
def test_temperature_screen_is_advisory(api_client, temperature, status):
    response = api_client.post(
        "/stock-solutions/plan",
        json={
            "recipe": {"liters": 1000, "fertilizers": [{"name": "KNO₃", "grams": 4000}]},
            "settings": {
                "mode": "ab",
                "temperature_policy": "research_range",
                "tanks": {"A": {"liters": 10, "temperature_c": temperature}, "B": {}},
                "assignments": {"KNO₃": "A"},
            },
        },
    )
    assert response.status_code == 200, response.text
    plan = response.json()
    assert plan["exportable"]
    item = plan["ingredients"][0]
    assert item["reconstructed_batch_amount"] == pytest.approx(4000)
    assert item["solubility"]["temperature_c"] == temperature
    assert item["solubility"]["status"] == status
    assert any(row["code"] == "solubility_exceeds_screen" for row in plan["findings"]) == (status == "above_reference")


def test_thirteenth_tank_is_rejected(api_client):
    response = api_client.post(
        "/stock-solutions/plan",
        json={
            "recipe": {"liters": 1000, "fertilizers": [{"name": "KNO₃", "grams": 10}]},
            "settings": {"mode": "multi", "tanks": {name: {} for name in "ABCDEFGHIJKLM"}},
        },
    )
    assert response.status_code == 422, response.text


@pytest.mark.parametrize("mode,count", [("direct", 0), ("ab", 2), *(("multi", count) for count in range(2, 13))])
def test_priority07_preparation_without_flow_reports_both_volume_bases(api_client, mode, count):
    names = [
        "KNO₃",
        "KH₂PO₄",
        "K₂SO₄",
        "MgSO₄·7H₂O",
        "NH₄H₂PO₄",
        "H₃BO₃",
        "CuSO₄·5H₂O",
        "K₂HPO₄",
        "(NH₄)₂SO₄",
        "NH₄NO₃",
        "CO(NH₂)₂",
        "KCl",
    ][: count or 2]
    tanks = {name: {"liters": 1000, "factor": 3000 if i == 0 else 100} for i, name in enumerate("ABCDEFGHIJKL"[:count])}
    recipe = {"liters": 1000, "fertilizers": [{"name": name, "grams": 0.1} for name in names]}
    response = api_client.post(
        "/stock-solutions/plan",
        json={
            "recipe": recipe,
            "settings": {"mode": mode, "tanks": tanks, "assignments": dict(zip(names, tanks, strict=False))},
        },
    )
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["complete"] and result["exportable"]
    assert result["delivery"]["final_flow_l_per_h"] is None
    assert result["delivery"]["duration_h"] is None
    prep = result["delivery"]["preparation"]
    assert prep["batch_final_m3"] == 1
    fraction = 1 - sum(1 / tank["factor"] for tank in tanks.values())
    assert prep["carrier_water_l_per_final_m3"] == pytest.approx(1000 * fraction)
    assert prep["stock_l_per_final_m3"] == pytest.approx(1000 * (1 - fraction))
    assert prep["limiting_stock_final_m3"] == (100 if count else None)
    for tank in result["tanks"]:
        factor = tank["factor"]
        assert tank["capacity_final_m3"] == factor
        assert tank["dose_l_per_final_m3"] == pytest.approx(1000 / factor)
        assert tank["dose_l_per_carrier_m3"] == pytest.approx(1000 / factor / fraction)
        assert "required_injection_flow_l_per_h" not in tank
        assert tank["ingredients"][0]["reconstructed_batch_amount"] == pytest.approx(0.1)


@pytest.mark.parametrize("basis,flow", [("carrier", 8800), ("final", 10000)])
def test_priority07_injection_twelve_channels_matches_volume_balance(api_client, basis, flow):
    names = [
        "KNO₃",
        "KH₂PO₄",
        "K₂SO₄",
        "MgSO₄·7H₂O",
        "NH₄H₂PO₄",
        "H₃BO₃",
        "CuSO₄·5H₂O",
        "K₂HPO₄",
        "(NH₄)₂SO₄",
        "NH₄NO₃",
        "CO(NH₂)₂",
        "KCl",
    ]
    tanks = {key: {"liters": 1000, "factor": 100} for key in "ABCDEFGHIJKL"}
    recipe = {"liters": 10000, "fertilizers": [{"name": name, "grams": 10} for name in names]}
    settings = {"mode": "multi", "tanks": tanks, "assignments": dict(zip(names, tanks, strict=False))}
    original = api_client.post("/stock-solutions/plan", json={"recipe": recipe, "settings": settings}).json()
    response = api_client.post(
        "/stock-solutions/plan",
        json={"recipe": recipe, "settings": settings, "injection": {"flow_basis": basis, "flow_l_per_h": flow}},
    )
    assert response.status_code == 200, response.text
    result = response.json()
    injection = result.pop("injection_plan")
    assert result == original
    assert injection["final_flow_l_per_h"] == pytest.approx(10000)
    assert injection["carrier_flow_l_per_h"] == pytest.approx(8800)
    assert injection["duration_h"] == pytest.approx(1)
    assert len(injection["channels"]) == 12
    assert sum(c["required_flow_l_per_h"] for c in injection["channels"]) == pytest.approx(1200)
    assert all(c["required_flow_l_per_h"] == pytest.approx(100) for c in injection["channels"])
    assert injection["status"] == "review_required" and not injection["hardware_command"]


def test_priority07_direct_transfer_does_not_dilute_prepared_solution(api_client):
    recipe = {"liters": 1000, "fertilizers": [{"name": "KNO₃", "grams": 10}], "water_mg_l": {"Ca": 80}}
    payload = {"recipe": recipe, "settings": {"mode": "direct"}}
    original = api_client.post("/stock-solutions/plan", json=payload).json()
    payload["injection"] = {"flow_basis": "final", "flow_l_per_h": 2000}
    response = api_client.post("/stock-solutions/plan", json=payload)
    assert response.status_code == 200, response.text
    data = response.json()
    injection = data.pop("injection_plan")
    assert data == original
    assert injection["mode"] == "direct_transfer"
    assert injection["carrier_flow_l_per_h"] is None
    assert injection["duration_h"] == pytest.approx(0.5)
    assert injection["channels"][0]["required_flow_l_per_h"] == pytest.approx(2000)
    payload["injection"]["flow_basis"] = "carrier"
    assert api_client.post("/stock-solutions/plan", json=payload).status_code == 400


def test_priority07_ab_unequal_ratios_and_equipment_review(api_client):
    recipe = {"liters": 1000, "fertilizers": [{"name": "KNO₃", "grams": 10}, {"name": "KH₂PO₄", "grams": 10}]}
    settings = {
        "mode": "ab",
        "tanks": {"A": {"liters": 1000, "factor": 100}, "B": {"liters": 1000, "factor": 200}},
        "assignments": {"KNO₃": "A", "KH₂PO₄": "B"},
    }
    point = {
        "min_flow_l_per_h": 10,
        "max_flow_l_per_h": 100,
        "calibrated_pressure_bar": 2,
        "operating_pressure_bar": 3,
        "available_liters": 1,
    }
    payload = {
        "recipe": recipe,
        "settings": settings,
        "injection": {"flow_basis": "final", "flow_l_per_h": 20000, "pumps": {"A": point}},
    }
    response = api_client.post("/stock-solutions/plan", json=payload)
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["exportable"]
    report = result["injection_plan"]
    a, b = report["channels"]
    assert a["required_flow_l_per_h"] == pytest.approx(200)
    assert b["required_flow_l_per_h"] == pytest.approx(100)
    assert set(a["findings"]) == {
        "outside_declared_flow_range",
        "pressure_not_at_calibrated_point",
        "insufficient_available_inventory",
    }
    assert b["findings"] == ["equipment_not_declared"]
    assert report["status"] == "review_required" and not report["hardware_command"]


def test_priority07_common_capacity_and_bound_controller_draft(api_client):
    from horticalc.solver_history import snapshot_fingerprint

    recipe = {"liters": 1000, "fertilizers": [{"name": "KNO₃", "grams": 10}, {"name": "KH₂PO₄", "grams": 10}]}
    settings = {
        "mode": "ab",
        "tanks": {"A": {"liters": 1000, "factor": 100}, "B": {"liters": 1000, "factor": 200}},
        "assignments": {"KNO₃": "A", "KH₂PO₄": "B"},
    }
    point = {
        "min_flow_l_per_h": 5,
        "max_flow_l_per_h": 100,
        "calibrated_pressure_bar": 2,
        "operating_pressure_bar": 2,
        "available_liters": 50,
    }
    payload = {
        "recipe": recipe,
        "settings": settings,
        "injection": {
            "flow_basis": "final",
            "flow_l_per_h": 10000,
            "pumps": {"A": point, "B": point},
            "simultaneous_max_flow_l_per_h": 120,
        },
    }
    response = api_client.post("/stock-solutions/plan", json=payload)
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["exportable"]
    report = data["injection_plan"]
    assert report["status"] == "review_required"
    assert "simultaneous_capacity_exceeded" in report["findings"]
    capacity = report["simultaneous_capacity"]
    assert capacity["total_target_flow_l_per_h"] == pytest.approx(150)
    assert capacity["min_final_flow_l_per_h"] == pytest.approx(1000)
    assert capacity["max_final_flow_l_per_h"] == pytest.approx(8000)
    draft = report["controller_draft"]
    assert draft["schema_version"] == 1 and draft["authorization"] == "not_authorized"
    assert not draft["hardware_command"] and draft["requires_operator_review"]
    assert draft["channels"] == report["channels"]
    assert draft["preparation_fingerprint"] == snapshot_fingerprint(draft["preparation"])
    assert draft["draft_fingerprint"] == snapshot_fingerprint(
        {key: value for key, value in draft.items() if key != "draft_fingerprint"}
    )
    payload["injection"]["flow_l_per_h"] = 8000
    response = api_client.post("/stock-solutions/plan", json=payload)
    assert response.status_code == 200, response.text
    revised = response.json()["injection_plan"]
    assert revised["status"] == "calculated_draft"
    assert not revised["controller_draft"]["hardware_command"]
    assert revised["controller_draft"]["preparation_fingerprint"] == draft["preparation_fingerprint"]
    assert revised["controller_draft"]["draft_fingerprint"] != draft["draft_fingerprint"]
    payload["injection"]["pumps"]["B"] = {**point, "min_flow_l_per_h": 90}
    response = api_client.post("/stock-solutions/plan", json=payload)
    assert response.status_code == 200, response.text
    impossible = response.json()["injection_plan"]
    assert "no_common_calibrated_flow_range" in impossible["findings"]
    assert impossible["simultaneous_capacity"]["max_final_flow_l_per_h"] is None


def test_priority07_prepared_stock_uses_actual_concentration_and_inventory(api_client):
    recipe = {"liters": 1000, "fertilizers": [{"name": "KNO₃", "grams": 100}]}
    tank = {"liters": 1000, "factor": 100, "prepared": {"available_liters": 50, "amounts_per_l": {"KNO₃": 20}}}
    settings = {"mode": "ab", "tanks": {"A": tank, "B": {"role": "inactive"}}, "assignments": {"KNO₃": "A"}}
    payload = {"recipe": recipe, "settings": settings}
    response = api_client.post("/stock-solutions/plan", json=payload)
    assert response.status_code == 200, response.text
    result = response.json()
    actual = result["tanks"][0]
    assert actual["factor"] == pytest.approx(200)
    assert actual["dose_l_per_final_m3"] == pytest.approx(5)
    assert actual["capacity_final_m3"] == pytest.approx(10)
    assert actual["ingredients"][0]["reconstructed_batch_amount"] == pytest.approx(100)
    assert result["settings"]["tanks"]["A"]["factor"] == 100
    assert result["settings"]["tanks"]["A"]["prepared"] == tank["prepared"]
    payload["recipe"]["fertilizers"][0]["grams"] = 200
    response = api_client.post("/stock-solutions/plan", json=payload)
    assert response.status_code == 200, response.text
    assert response.json()["tanks"][0]["dose_l_per_final_m3"] == pytest.approx(10)
    tank["prepared"]["available_liters"] = 0
    response = api_client.post("/stock-solutions/plan", json=payload)
    assert response.status_code == 200, response.text
    assert not response.json()["exportable"]
    assert response.json()["tanks"][0]["capacity_final_m3"] == 0


def test_priority07_reserved_roles_and_incompatible_prepared_mixture(api_client):
    recipe = {"liters": 1000, "fertilizers": [{"name": "KNO₃", "grams": 100}, {"name": "KH₂PO₄", "grams": 100}]}
    settings = {
        "mode": "multi",
        "tanks": {"A": {"liters": 1000}, "B": {"role": "acid"}, "C": {"role": "organic"}, "D": {"role": "inactive"}},
    }
    payload = {"recipe": recipe, "settings": settings, "suggest_assignments": True}
    response = api_client.post("/stock-solutions/plan", json=payload)
    assert response.status_code == 200, response.text
    assert set(response.json()["settings"]["assignments"].values()) == {"A"}
    payload["suggest_assignments"] = False
    settings["assignments"] = {"KNO₃": "B", "KH₂PO₄": "B"}
    assert api_client.post("/stock-solutions/plan", json=payload).status_code == 400
    settings["assignments"] = {"KNO₃": "A", "KH₂PO₄": "A"}
    settings["tanks"]["A"]["prepared"] = {
        "available_liters": 50,
        "amounts_per_l": {"KNO₃": 20, "KH₂PO₄": 30},
    }
    response = api_client.post("/stock-solutions/plan", json=payload)
    assert response.status_code == 400
    assert "one withdrawal ratio" in response.text


@pytest.mark.parametrize(
    "available, expected_status", [(0, "review_required"), (5, "calculated_draft"), (50, "calculated_draft")]
)
def test_priority07_injection_uses_prepared_inventory_without_reentry(api_client, available, expected_status):
    recipe = {"liters": 1000, "fertilizers": [{"name": "KNO₃", "grams": 100}]}
    tank = {"liters": 1000, "prepared": {"available_liters": available, "amounts_per_l": {"KNO₃": 20}}}
    settings = {"mode": "ab", "tanks": {"A": tank, "B": {"role": "inactive"}}, "assignments": {"KNO₃": "A"}}
    point = {
        "min_flow_l_per_h": 1,
        "max_flow_l_per_h": 10,
        "calibrated_pressure_bar": 2,
        "operating_pressure_bar": 2,
    }
    payload = {
        "recipe": recipe,
        "settings": settings,
        "injection": {"flow_basis": "final", "flow_l_per_h": 1000, "pumps": {"A": point}},
    }
    response = api_client.post("/stock-solutions/plan", json=payload)
    assert response.status_code == 200, response.text
    report = response.json()["injection_plan"]
    channel = report["channels"][0]
    assert channel["required_flow_l_per_h"] == pytest.approx(5)
    assert channel["available_liters"] == available
    assert channel["available_runtime_h"] == pytest.approx(available / 5)
    assert "inventory_not_declared" not in channel["findings"]
    assert ("insufficient_available_inventory" in channel["findings"]) == (available < 5)
    assert report["status"] == expected_status
    assert report["controller_draft"]["channels"] == report["channels"]
    assert not report["hardware_command"]
    point["available_liters"] = available + 1
    response = api_client.post("/stock-solutions/plan", json=payload)
    assert response.status_code == 400
    assert "disagrees with prepared stock inventory" in response.text
    point["available_liters"] = available
    response = api_client.post("/stock-solutions/plan", json=payload)
    assert response.status_code == 200, response.text
    payload["injection"]["pumps"] = {}
    response = api_client.post("/stock-solutions/plan", json=payload)
    assert response.status_code == 200, response.text
    channel = response.json()["injection_plan"]["channels"][0]
    assert channel["available_runtime_h"] == pytest.approx(available / 5)
    assert "equipment_not_declared" in channel["findings"]


def test_priority07_industrial_defaults_and_micronutrient_reservation(api_client):
    from horticalc.stock_solutions import StockSettings

    assert StockSettings().tanks["A"].liters == 1
    for mode in ("ab", "multi"):
        fresh = StockSettings.model_validate({"mode": mode})
        assert [tank.liters for tank in fresh.tanks.values()] == [1000, 1000]
        saved = StockSettings.model_validate({"mode": mode, "tanks": {"A": {"liters": 2}, "B": {"liters": 3}}})
        assert [tank.liters for tank in saved.tanks.values()] == [2, 3]
    payload = {
        "recipe": {"liters": 1000, "fertilizers": [{"name": "KNO₃", "grams": 10}]},
        "settings": {
            "mode": "ab",
            "tanks": {"A": {"liters": 1000}, "B": {"liters": 1000, "role": "micronutrient"}},
        },
        "suggest_assignments": True,
    }
    response = api_client.post("/stock-solutions/plan", json=payload)
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["settings"]["assignments"] == {"KNO₃": "A"}
    assert result["settings"]["tanks"]["B"]["role"] == "micronutrient"
    saved = StockSettings.model_validate(result["settings"])
    assert saved.tanks["B"].role == "micronutrient"


def test_priority07_unused_prepared_inventory_and_actual_volume(api_client):
    recipe = {"liters": 1000, "fertilizers": [{"name": "KNO₃", "grams": 100}]}
    prepared = {"actual_liters": 80, "available_liters": 50, "amounts_per_l": {"KH₂PO₄": 20}}
    settings = {
        "mode": "ab",
        "tanks": {"A": {"liters": 1000}, "B": {"liters": 100, "role": "inactive", "prepared": prepared}},
        "assignments": {"KNO₃": "A"},
    }
    payload = {"recipe": recipe, "settings": settings}
    response = api_client.post("/stock-solutions/plan", json=payload)
    assert response.status_code == 200, response.text
    result = response.json()
    assert [tank["id"] for tank in result["tanks"]] == ["A"]
    assert result["settings"]["tanks"]["B"]["prepared"] == prepared
    fingerprint = result["settings"]["material_fingerprints"]["KH₂PO₄"]
    payload["settings"] = result["settings"]
    recipe["fertilizers"] = [{"name": "KH₂PO₄", "grams": 100}]
    payload["settings"]["assignments"] = {"KH₂PO₄": "B"}
    response = api_client.post("/stock-solutions/plan", json=payload)
    assert response.status_code == 400
    payload["settings"]["tanks"]["B"]["role"] = "fertilizer"
    response = api_client.post("/stock-solutions/plan", json=payload)
    assert response.status_code == 200, response.text
    result = response.json()
    tank = result["tanks"][0]
    assert tank["id"] == "B"
    assert tank["actual_liters"] == 80
    assert tank["available_liters"] == 50
    assert tank["dose_l_per_final_m3"] == pytest.approx(5)
    assert result["settings"]["material_fingerprints"]["KH₂PO₄"] == fingerprint
    assert result["settings"]["tanks"]["B"]["prepared"] == prepared


@pytest.mark.parametrize("actual, available", [(101, 50), (40, 50)])
def test_priority07_contradictory_prepared_volume_rejected(api_client, actual, available):
    payload = {
        "recipe": {"liters": 1000, "fertilizers": [{"name": "KNO₃", "grams": 100}]},
        "settings": {
            "mode": "ab",
            "tanks": {
                "A": {
                    "liters": 100,
                    "prepared": {
                        "actual_liters": actual,
                        "available_liters": available,
                        "amounts_per_l": {"KNO₃": 20},
                    },
                },
                "B": {},
            },
            "assignments": {"KNO₃": "A"},
        },
    }
    response = api_client.post("/stock-solutions/plan", json=payload)
    assert response.status_code == 422, response.text


@pytest.mark.parametrize("acid,element,equivalents", [("HNO3", "N", 1), ("H2SO4", "S", 2), ("H3PO4", "P", 1)])
def test_preparation_water_acid_estimate_is_scaled_to_delivered_stock(api_client, acid, element, equivalents):
    settings = {
        "mode": "ab",
        "tanks": {"A": {"liters": 100, "factor": 100}, "B": {"liters": 100, "factor": 100}},
        "assignments": {"KNO₃": "A"},
        "water_acid_advice": {
            "A": {
                "chemical": acid,
                "concentration_wt_percent": 20,
                "density_g_ml": 1.1,
                "water_liters": 80,
                "alkalinity_meq_l": 3,
                "residual_meq_l": 1,
            }
        },
    }
    recipe = {"liters": 1000, "fertilizers": [{"name": "KNO₃", "grams": 10}]}
    response = api_client.post("/stock-solutions/plan", json={"settings": settings, "recipe": recipe})
    assert response.status_code == 200, response.text
    report = response.json()
    advice = report["delivery"]["manual_ph"]["A"]["water_treatment"]
    atomic_mass = {"N": 14.0067, "P": 30.973762, "S": 32.065}[element]
    assert advice["estimated_final_mg_l"] == pytest.approx(0.16 / equivalents * atomic_mass * 0.1)
    assert report["exportable"]


@pytest.mark.parametrize(
    "acid,percent,density,element",
    [
        ("HNO3", 38, 1.2335, "N_total"),
        ("H2SO4", 20, 1.139, "S"),
        ("H3PO4", 15, 1.082, "P"),
    ],
)
def test_matched_water_treatment_counts_once_in_solver(api_client, acid, percent, density, element):
    advice = {
        "chemical": acid,
        "concentration_wt_percent": percent,
        "density_g_ml": density,
        "water_liters": 990,
        "alkalinity_meq_l": 2,
        "residual_meq_l": 1,
    }
    recipe = {"liters": 1000, "fertilizers": [{"name": "KNO₃", "grams": 10}]}
    response = api_client.post(
        "/stock-solutions/plan",
        json={
            "recipe": recipe,
            "settings": {"mode": "direct", "water_acid_advice": {"direct": advice}},
        },
    )
    assert response.status_code == 200, response.text
    result = response.json()["delivery"]["manual_ph"]["direct"]["water_treatment"]
    product = result["matched_solver_product"]
    assert product
    solve = api_client.post(
        "/solve",
        json={
            "liters": 1000,
            "targets": {element: 50},
            "solver_config": {"s_objective_enabled": True},
            "fertilizers_allowed": [product, "KNO₃"],
            "fixed_grams": {product: result["delivered_product_ml"]},
            "ph_adjuster_names": [product],
        },
    )
    assert solve.status_code == 200, solve.text
    row = solve.json()["nutrient_diagnostics"]["contribution_balance"]["elements"][element]
    assert row["ph_adjuster_contribution_mg_per_l"] == pytest.approx(result["estimated_final_mg_l"], rel=1e-4)


@pytest.mark.parametrize("final_liters", [10_000, 100_000])
def test_whole_irrigation_acid_targets_actual_carrier(api_client, final_liters):
    def plan(liters, factor):
        body = {
            "recipe": {"liters": liters, "fertilizers": [{"name": "KNO₃", "grams": liters / 100}]},
            "settings": {
                "mode": "ab",
                "tanks": {"A": {"liters": 5000, "factor": factor}, "B": {"liters": 5000, "factor": factor}},
                "assignments": {"KNO₃": "A"},
                "carrier_temperature": {
                    "temperature_c": 25,
                    "chemistry_evidence": {"measured_ph": 7.5, "alkalinity_mg_l_as_caco3": 120},
                },
                "irrigation_acid": {
                    "chemical": "HNO3",
                    "target_ph": 5.8,
                    "density_g_ml": 1.2335,
                    "concentration_wt_percent": 38,
                },
            },
        }
        response = api_client.post("/stock-solutions/plan", json=body)
        assert response.status_code == 200, response.text
        return response.json()["delivery"]["irrigation_acid"]

    expected = plan(1000, 100)
    actual = plan(final_liters, 200)
    assert actual["status"] == "estimated" and actual["matched_solver_product"]
    assert actual["estimated_product_liters"] > 0
    assert actual["carrier_liters"] == pytest.approx(final_liters * 0.995)
    assert actual["water_alkalinity_mg_l_as_caco3"] == pytest.approx(120)
    assert actual["estimated_product_liters"] / expected["estimated_product_liters"] == pytest.approx(
        actual["carrier_liters"] / expected["carrier_liters"]
    )


@pytest.mark.parametrize(
    "temperature,target,status,reason",
    [
        (20, 5.8, "estimated", None),
        (30, 5.8, "estimated", None),
        (46, 5.8, "unavailable", "temperature_out_of_model_range"),
        (25, 8.0, "unavailable", "acid_cannot_raise_ph"),
    ],
)
def test_irrigation_acid_declared_approximate_temperature(api_client, temperature, target, status, reason):
    payload = {
        "recipe": {"liters": 1000, "fertilizers": []},
        "settings": {
            "mode": "direct",
            "carrier_temperature": {
                "chemistry_evidence": {"measured_ph": 7.5, "alkalinity_mg_l_as_caco3": 120},
            },
            "irrigation_acid": {
                "chemical": "HNO3",
                "target_ph": target,
                "density_g_ml": 1.2335,
                "concentration_wt_percent": 38,
                "water_temperature_c": temperature,
            },
        },
    }
    response = api_client.post("/stock-solutions/plan", json=payload)
    assert response.status_code == 200, response.text
    result = response.json()
    acid = result["delivery"]["irrigation_acid"]
    assert result["exportable"]
    assert acid["status"] == status
    assert acid["model_temperature_c"] == temperature
    assert not acid["temperature_assumed"]
    assert not acid["hardware_command"]
    if reason:
        assert acid["reason"] == reason
        assert "estimated_product_liters" not in acid
    else:
        assert acid["estimated_product_liters"] > 0
        assert acid["estimated_final_mg_l"] > 0


@pytest.mark.parametrize("phosphorus_target,expected_status", [(50, "excess"), (100, "needs_review")])
def test_acid_comparison_flags_known_sulfur_excess_and_preserves_unknowns(
    api_client, phosphorus_target, expected_status
):
    payload = {
        "recipe": {"liters": 1000, "fertilizers": [], "water_mg_l": {"SO4": 125, "NO3": 0, "NH4": 0}},
        "settings": {
            "mode": "direct",
            "carrier_temperature": {
                "chemistry_evidence": {"measured_ph": 7.5, "alkalinity_mg_l_as_caco3": 120},
            },
            "acid_targets_mg_l": {"S": 32, "P": phosphorus_target, "N_NO3": 150, "N_total": 160},
            "irrigation_acid": {
                "chemical": "HNO3",
                "target_ph": 5.8,
                "density_g_ml": 1.2335,
                "concentration_wt_percent": 38,
            },
        },
    }
    response = api_client.post("/stock-solutions/plan", json=payload)
    assert response.status_code == 200, response.text
    result = response.json()
    acid = result["delivery"]["irrigation_acid"]
    comparison = acid["nutrient_comparison"]
    candidates = {row["chemical"]: row for row in comparison["candidates"]}
    sulfur = candidates["H2SO4"]["nutrients"]["S"]
    assert sulfur["water_known_mg_per_l"] == pytest.approx(125 * 32.06 / 96.06, rel=1e-3)
    assert sulfur["excess_mg_per_l"] > sulfur["water_known_mg_per_l"] - 32
    assert candidates["H2SO4"]["status"] == "excess"
    phosphorus = candidates["H3PO4"]["nutrients"]["P"]
    assert not phosphorus["water_complete"]
    assert 50 < phosphorus["acid_mg_per_l"] < 100
    assert candidates["H3PO4"]["status"] == expected_status
    assert phosphorus["remaining_need_mg_per_l"] is None
    if expected_status == "excess":
        assert phosphorus["excess_mg_per_l"] == pytest.approx(phosphorus["acid_mg_per_l"] - phosphorus_target)
    else:
        assert phosphorus["excess_mg_per_l"] is None
    assert candidates["HNO3"]["nutrients"]["N_NO3"]["acid_mg_per_l"] == pytest.approx(acid["estimated_final_mg_l"])
    assert comparison["preferred_candidates"] == ["HNO3"]
    budget = comparison["water_budget"]
    assert set(budget) == set(payload["settings"]["acid_targets_mg_l"])
    assert budget["S"]["acid_mg_per_l"] == 0
    assert budget["S"]["excess_mg_per_l"] == pytest.approx(sulfur["water_known_mg_per_l"] - 32)
    assert budget["P"]["excess_mg_per_l"] is None
    assert budget["P"]["remaining_need_mg_per_l"] is None
    assert not budget["P"]["water_complete"]
    assert budget["N_NO3"]["water_complete"]
    assert budget["N_NO3"]["excess_mg_per_l"] == 0
    assert result["exportable"]
    assert "estimated_product_liters" not in candidates["H2SO4"]


def test_direct_water_treatments_cannot_be_counted_twice(api_client):
    response = api_client.post(
        "/stock-solutions/plan",
        json={
            "recipe": {"liters": 1000, "fertilizers": []},
            "settings": {
                "mode": "direct",
                "irrigation_acid": {
                    "chemical": "HNO3",
                    "target_ph": 5.8,
                    "concentration_wt_percent": 38,
                    "density_g_ml": 1.2335,
                },
                "water_acid_advice": {
                    "direct": {
                        "chemical": "HNO3",
                        "concentration_wt_percent": 38,
                        "density_g_ml": 1.2335,
                        "water_liters": 990,
                        "alkalinity_meq_l": 2,
                        "residual_meq_l": 1,
                    }
                },
            },
        },
    )
    assert response.status_code == 200, response.text
    result = response.json()
    acid = result["delivery"]["irrigation_acid"]
    assert acid["status"] == "unavailable"
    assert acid["reason"] == "overlapping_direct_treatment"
    assert "estimated_product_liters" not in acid
    assert "water_treatment" not in result["delivery"]["manual_ph"]["direct"]
    assert result["exportable"]


@pytest.mark.parametrize("inlet_ph,expected", [(7.5, "estimated"), (8.4, "unavailable")])
def test_manual_acid_accepts_bicarbonate_only_and_no_density_with_limits(api_client, inlet_ph, expected):
    response = api_client.post(
        "/stock-solutions/plan",
        json={
            "recipe": {"liters": 1000, "fertilizers": [], "water_mg_l": {"HCO3": 146.4}},
            "settings": {
                "mode": "direct",
                "carrier_temperature": {"chemistry_evidence": {"measured_ph": inlet_ph}},
                "irrigation_acid": {
                    "chemical": "HNO3",
                    "target_ph": 5.8,
                    "concentration_wt_percent": 38,
                },
            },
        },
    )
    assert response.status_code == 200, response.text
    result = response.json()
    acid = result["delivery"]["irrigation_acid"]
    assert result["exportable"]
    assert acid["status"] == expected
    if expected == "estimated":
        assert acid["alkalinity_basis"] == "bicarbonate_only_approximation"
        assert acid["estimated_product_g"] > 0
        assert acid["estimated_final_mg_l"] > 0
        assert acid["estimated_product_liters"] is None
        assert acid["matched_solver_product"] is None
    else:
        assert acid["reason"] == "missing_alkalinity"


@pytest.mark.parametrize("chemical,element", [("HNO3", "N_total"), ("H2SO4", "S"), ("H3PO4", "P")])
def test_custom_acid_registered_once_and_counted_in_existing_solver(api_client, chemical, element):
    declaration = {"chemical": chemical, "concentration_wt_percent": 31.25, "density_g_ml": 1.23}
    before = api_client.get("/fertilizers").json()
    payload = {"products": [declaration, declaration]}
    registered = api_client.post("/fertilizers/acid-products", json=payload)
    assert registered.status_code == 200, registered.text
    name, repeated = registered.json()["names"]
    assert name == repeated
    after = api_client.get("/fertilizers").json()
    assert len(after) == len(before) + 1
    assert {row["name"] for row in before} <= {row["name"] for row in after}
    material = next(row for row in after if row["name"] == name)
    assert material["liquid"] and material["weight_factor"] == 1.23
    assert material["solver_max_dose_per_l"] == 0
    assert material["catalogue_id"].startswith("user-")
    again = api_client.post("/fertilizers/acid-products", json=payload)
    assert again.json()["names"] == [name, name]
    assert again.json()["count"] == len(after)
    plan = api_client.post(
        "/stock-solutions/plan",
        json={
            "recipe": {"liters": 1000, "fertilizers": []},
            "settings": {
                "mode": "direct",
                "carrier_temperature": {
                    "chemistry_evidence": {"measured_ph": 7.5, "alkalinity_mg_l_as_caco3": 120},
                },
                "irrigation_acid": {**declaration, "target_ph": 5.8},
            },
        },
    )
    assert plan.status_code == 200, plan.text
    acid = plan.json()["delivery"]["irrigation_acid"]
    assert acid["matched_solver_product"] == name
    dose = acid["delivered_product_ml"]
    assert dose > 0
    solved = api_client.post(
        "/solve",
        json={
            "liters": 1000,
            "targets": {element: 100, "K": 100},
            "fertilizers_allowed": [name, "KNO₃"],
            "fixed_grams": {name: dose},
            "ph_adjuster_names": [name],
            "solver_config": {"s_objective_enabled": True},
        },
    )
    assert solved.status_code == 200, solved.text
    row = solved.json()["nutrient_diagnostics"]["contribution_balance"]["elements"][element]
    assert row["ph_adjuster_contribution_mg_per_l"] == pytest.approx(acid["estimated_final_mg_l"], rel=1e-4)


def test_manual_acid_solve_keeps_delivery_and_recipe_report(api_client):
    declared = {"chemical": "HNO3", "concentration_wt_percent": 37.1, "density_g_ml": 1.22}
    added = api_client.post("/fertilizers/acid-products", json={"products": [declared]})
    assert added.status_code == 200, added.text
    name = added.json()["names"][0]
    settings = {
        "mode": "direct",
        "carrier_temperature": {
            "chemistry_evidence": {"measured_ph": 7.5, "alkalinity_mg_l_as_caco3": 120},
        },
        "irrigation_acid": {**declared, "target_ph": 5.8},
    }
    water = {"mg_per_l": {"NO3": 0, "NH4": 0, "K": 0, "CaCO3": 120}}
    initial = api_client.post(
        "/stock-solutions/plan",
        json={"recipe": {"liters": 1000, "fertilizers": [], "water_mg_l": water["mg_per_l"]}, "settings": settings},
    )
    assert initial.status_code == 200, initial.text
    dose = initial.json()["delivery"]["irrigation_acid"]["delivered_product_ml"]
    solved = api_client.post(
        "/solve",
        json={
            "liters": 1000,
            "targets": {"N_total": 100, "K": 200},
            "water_profile": water,
            "fertilizers_allowed": [name, "KNO₃"],
            "fixed_grams": {name: dose},
            "ph_adjuster_names": [name],
            "stock_settings": settings,
        },
    )
    assert solved.status_code == 200, solved.text
    result = solved.json()
    delivery = result["delivery_plan"]
    assert delivery["complete"]
    assert delivery["settings"]["acid_targets_mg_l"] == {"N_total": 100, "K": 200}
    assert "can_apply" in result["delivery_checks"]
    material = delivery["final_solution"]["contribution_balance"]["material_sources"][name]
    assert material["role"] == "ph_adjuster"
    assert material["dose"] == pytest.approx(dose)
    saved = api_client.post(
        "/recipes",
        json={
            "name": "Manual custom acid delivery report",
            "liters": 1000,
            "fertilizers": result["fertilizers"],
            "ph_adjuster_names": [name],
            "water_mg_l": water["mg_per_l"],
            "stock_solution": delivery["settings"],
        },
    )
    assert saved.status_code == 200, saved.text
    loaded = api_client.get(f"/recipes/{saved.json()['filename']}")
    assert loaded.status_code == 200, loaded.text
    recipe = loaded.json()
    assert recipe["ph_adjuster_names"] == [name]
    assert recipe["stock_solution"]["irrigation_acid"]["concentration_wt_percent"] == 37.1
    rebuilt = api_client.post("/stock-solutions/plan", json={"recipe": recipe, "settings": recipe["stock_solution"]})
    assert rebuilt.status_code == 200, rebuilt.text
    rebuilt_material = rebuilt.json()["final_solution"]["contribution_balance"]["material_sources"][name]
    assert rebuilt_material["dose"] == pytest.approx(dose)


def test_confirmed_stock_water_acid_is_not_a_second_liquid_stream(api_client):
    product = {"chemical": "HNO3", "concentration_wt_percent": 38, "density_g_ml": 1.2335}
    registered = api_client.post("/fertilizers/acid-products", json={"products": [product]})
    assert registered.status_code == 200, registered.text
    name = registered.json()["names"][0]
    settings = {
        "mode": "ab",
        "tanks": {"A": {"liters": 100, "factor": 100}, "B": {"liters": 100, "factor": 100}},
        "assignments": {"KNO₃": "A", name: "separate"},
        "water_acid_advice": {
            "A": {**product, "water_liters": 80, "alkalinity_meq_l": 3, "residual_meq_l": 1},
        },
    }
    recipe = {"liters": 1000, "fertilizers": [{"name": "KNO₃", "grams": 10}]}
    first = api_client.post("/stock-solutions/plan", json={"recipe": recipe, "settings": settings})
    assert first.status_code == 200, first.text
    advice = first.json()["delivery"]["manual_ph"]["A"]["water_treatment"]
    dose = advice["delivered_product_ml"]
    recipe["fertilizers"].append({"name": name, "grams": dose})
    recipe["ph_adjuster_names"] = [name]
    response = api_client.post("/stock-solutions/plan", json={"recipe": recipe, "settings": settings})
    assert response.status_code == 200, response.text
    plan = response.json()
    assert plan["delivery"]["carrier_water_liters"] == pytest.approx(990)
    assert plan["delivery"]["direct_liquid_liters"] == 0
    ingredient = next(item for item in plan["ingredients"] if item["name"] == name)
    assert ingredient["stock_water_treatment_ml"] == pytest.approx(dose)
    assert ingredient["separate_delivery_ml"] == pytest.approx(0)
    assert plan["delivery"]["manual_ph"]["A"]["water_treatment"]["accounted_in_stock"]
    assert not plan["delivery"]["acid_accounting"]["requires_review"]
    receipt = plan["delivery"]["acid_receipt"]
    assert receipt["route"] == "stock_preparation"
    assert receipt["status"] == "blocked"  # No carrier pH target was supplied.
    assert receipt["independent_dose_liters"] is None
    assert receipt["placements"][0]["stock_water_treatment_ml"] == pytest.approx(dose)
    assert receipt["placements"][0]["separate_delivery_ml"] == 0
    row = plan["final_solution"]["contribution_balance"]["elements"]["N_total"]
    assert row["ph_adjuster_contribution_mg_per_l"] == pytest.approx(advice["estimated_final_mg_l"], rel=1e-4)


def test_whole_water_acid_volume_and_estimate_are_stable_after_confirmation(api_client):
    product = {"chemical": "HNO3", "concentration_wt_percent": 38, "density_g_ml": 1.2335}
    registered = api_client.post("/fertilizers/acid-products", json={"products": [product]})
    assert registered.status_code == 200, registered.text
    name = registered.json()["names"][0]
    settings = {
        "mode": "direct",
        "carrier_temperature": {
            "chemistry_evidence": {"measured_ph": 7.5, "alkalinity_mg_l_as_caco3": 120},
        },
        "irrigation_acid": {**product, "target_ph": 5.8},
    }
    recipe = {"liters": 1000, "fertilizers": []}
    first = api_client.post("/stock-solutions/plan", json={"recipe": recipe, "settings": settings})
    assert first.status_code == 200, first.text
    acid = first.json()["delivery"]["irrigation_acid"]
    dose = acid["delivered_product_ml"]
    assert acid["estimated_treated_water_liters"] + dose / 1000 == pytest.approx(1000)
    recipe["fertilizers"] = [{"name": name, "grams": dose}]
    recipe["ph_adjuster_names"] = [name]
    response = api_client.post("/stock-solutions/plan", json={"recipe": recipe, "settings": settings})
    assert response.status_code == 200, response.text
    result = response.json()
    actual = result["delivery"]["irrigation_acid"]
    assert actual["delivered_product_ml"] == pytest.approx(dose)
    assert actual["estimated_treated_water_liters"] == pytest.approx(result["makeup_water_liters"])
    assert not result["delivery"]["acid_accounting"]["requires_review"]
    receipt = result["delivery"]["acid_receipt"]
    assert receipt["status"] == "received"
    assert receipt["route"] == "direct_preparation"
    assert receipt["upstream_dose_liters"] == pytest.approx(dose / 1000)
    assert receipt["independent_dose_liters"] == 0
    assert receipt["hardware_command"] is False
    assert receipt["execution_authorized"] is False
    assert receipt["fingerprint"] != first.json()["delivery"]["acid_receipt"]["fingerprint"]
    confirmation = api_client.post(
        "/stock-solutions/plan",
        json={"recipe": recipe, "settings": result["settings"], "acid_receipt_fingerprint": receipt["fingerprint"]},
    )
    assert confirmation.status_code == 200, confirmation.text
    assert confirmation.json()["delivery"]["confirmed_acid_receipt_fingerprint"] == receipt["fingerprint"]
    changed = {**result["settings"], "irrigation_acid": {**product, "target_ph": 6.0}}
    stale = api_client.post(
        "/stock-solutions/plan",
        json={"recipe": recipe, "settings": changed, "acid_receipt_fingerprint": receipt["fingerprint"]},
    )
    assert stale.status_code == 400


def test_invalid_manual_water_treatment_keeps_the_ordinary_recipe(api_client):
    response = api_client.post(
        "/stock-solutions/plan",
        json={
            "recipe": {"liters": 1000, "fertilizers": []},
            "settings": {
                "mode": "direct",
                "water_acid_advice": {
                    "direct": {
                        "chemical": "HNO3",
                        "concentration_wt_percent": 38,
                        "density_g_ml": 1.2335,
                        "water_liters": 1001,
                        "alkalinity_meq_l": 2,
                        "residual_meq_l": 1,
                    }
                },
            },
        },
    )
    assert response.status_code == 200, response.text
    plan = response.json()
    assert plan["exportable"]
    advice = plan["delivery"]["manual_ph"]["direct"]["water_treatment"]
    assert advice["status"] == "unavailable"
    assert advice["reason"] == "preparation_water_exceeds_volume"
    assert "estimated_product_ml" not in advice


def test_preparation_water_and_other_liquid_must_fit_tank(api_client):
    acid = {"chemical": "HNO3", "concentration_wt_percent": 38, "density_g_ml": 1.2335}
    other = {"chemical": "H2SO4", "concentration_wt_percent": 30, "density_g_ml": 1.22}
    registered = api_client.post("/fertilizers/acid-products", json={"products": [other]})
    assert registered.status_code == 200, registered.text
    name = registered.json()["names"][0]
    response = api_client.post(
        "/stock-solutions/plan",
        json={
            "recipe": {"liters": 1000, "fertilizers": [{"name": name, "grams": 900}]},
            "settings": {
                "mode": "ab",
                "tanks": {"A": {"liters": 1, "factor": 1000}, "B": {"liters": 1, "factor": 1000}},
                "assignments": {name: "A"},
                "water_acid_advice": {
                    "A": {**acid, "water_liters": 0.2, "alkalinity_meq_l": 3, "residual_meq_l": 1},
                },
            },
        },
    )
    assert response.status_code == 200, response.text
    plan = response.json()
    advice = plan["delivery"]["manual_ph"]["A"]["water_treatment"]
    assert advice["status"] == "unavailable"
    assert advice["reason"] == "preparation_water_exceeds_volume"
    assert plan["delivery"]["acid_accounting"]["requires_review"]
    assert plan["ingredients"][0]["recipe_amount"] == 900


@pytest.mark.parametrize(
    "water, evidence, expected",
    [
        ({}, {}, "unavailable"),
        ({}, {"measured_ph": 7.5}, "unavailable"),
        ({"HCO3": 146.4}, {"measured_ph": 7.5}, "estimated"),
        ({"CaCO3": 120}, {"measured_ph": 7.5}, "estimated"),
        ({}, {"measured_ph": 7.5, "alkalinity_mg_l_as_caco3": 120}, "estimated"),
    ],
)
def test_manual_minimum_water_inputs_preserve_recipe(api_client, water, evidence, expected):
    recipe = {"liters": 1000, "fertilizers": [{"name": "KNO₃", "grams": 100}], "water_mg_l": water}
    settings = {"mode": "direct", "carrier_temperature": {"chemistry_evidence": evidence}}
    original = api_client.post("/stock-solutions/plan", json={"recipe": recipe, "settings": settings})
    assert original.status_code == 200, original.text
    settings["irrigation_acid"] = {
        "chemical": "HNO3",
        "target_ph": 5.8,
        "concentration_wt_percent": 38,
    }
    response = api_client.post("/stock-solutions/plan", json={"recipe": recipe, "settings": settings})
    assert response.status_code == 200, response.text
    plan = response.json()
    acid = plan["delivery"]["irrigation_acid"]
    assert plan["exportable"] and plan["complete"]
    assert plan["ingredients"] == original.json()["ingredients"]
    assert plan["final_solution"] == original.json()["final_solution"]
    assert acid["status"] == expected
    assert not acid["hardware_command"]
    if expected == "estimated":
        assert acid["temperature_assumed"]
        assert acid["estimated_product_g"] > 0
        assert acid["estimated_product_liters"] is None
    else:
        assert "estimated_product_g" not in acid


@pytest.mark.parametrize("chemical", ["HNO3", "H2SO4", "H3PO4"])
def test_acid_temperature_changes_actual_demand_and_preserves_input_origin(api_client, chemical):
    def plan(temperature, source=None, policy="research_range", carrier_temp=None):
        acid = {"chemical": chemical, "target_ph": 5.8, "concentration_wt_percent": 38}
        if temperature is not None:
            acid["water_temperature_c"] = temperature
        if source is not None:
            acid["water_temperature_source"] = source
        settings = {
            "mode": "direct",
            "temperature_policy": policy,
            "carrier_temperature": {
                "temperature_c": carrier_temp,
                "chemistry_evidence": {"measured_ph": 7.5, "alkalinity_mg_l_as_caco3": 120},
            },
            "irrigation_acid": acid,
        }
        response = api_client.post(
            "/stock-solutions/plan",
            json={"recipe": {"liters": 1000, "fertilizers": []}, "settings": settings},
        )
        assert response.status_code == 200, response.text
        result = response.json()
        assert result["exportable"]
        return result["delivery"]["irrigation_acid"]

    cold = plan(5, "approximate")
    warm = plan(45, "measured")
    assumed = plan(None, policy="fixed_25", carrier_temp=25)
    inherited = plan(None, carrier_temp=20)
    for result in (cold, warm, assumed, inherited):
        assert result["status"] == "estimated"
        assert result["estimated_product_g"] > 0
        assert not result["hardware_command"]
    assert cold["temperature_source"] == "approximate"
    assert warm["temperature_source"] == "measured"
    assert cold["estimated_product_g"] != pytest.approx(warm["estimated_product_g"], rel=1e-5)
    assert assumed["temperature_source"] == "reference" and assumed["temperature_assumed"]
    assert assumed["model_temperature_c"] == 25
    assert inherited["temperature_source"] == "carrier_declared" and not inherited["temperature_assumed"]
    assert inherited["model_temperature_c"] == 20
    outside = plan(46, "measured")
    assert outside["status"] == "unavailable"
    assert outside["reason"] == "temperature_out_of_model_range"
    assert outside["temperature_source"] == "measured"
    assert "estimated_product_g" not in outside


@pytest.mark.parametrize("form", ["anhydrous", "monohydrate", "solution"])
def test_citric_acid_uses_shared_equilibrium_and_product_form(api_client, form):
    acid = {
        "chemical": "C6H8O7",
        "target_ph": 5.8,
        "concentration_wt_percent": 50 if form == "solution" else 100,
        "citric_form": form,
        "water_temperature_c": 25,
    }
    settings = {
        "mode": "direct",
        "carrier_temperature": {"chemistry_evidence": {"measured_ph": 7.5, "alkalinity_mg_l_as_caco3": 120}},
        "irrigation_acid": acid,
        "acid_targets_mg_l": {"S": 32, "P": 50, "N_total": 150},
    }
    response = api_client.post(
        "/stock-solutions/plan", json={"recipe": {"liters": 1000, "fertilizers": []}, "settings": settings}
    )
    assert response.status_code == 200, response.text
    report = response.json()["delivery"]["irrigation_acid"]
    assert report["status"] == "estimated"
    assert report["estimated_product_g"] > 0
    assert report["nutrient_additions_mg_l"] == {"N_total": 0, "P": 0, "S": 0}
    assert report["estimated_product_ml"] is None
    assert report["transfer_available"] is (form != "solution")
    rows = {r["chemical"]: r for r in report["nutrient_comparison"]["candidates"]}
    assert len(rows) == 5
    assert rows["urea_sulfuric"]["status"] == "unavailable"
    ratio = 210.139 / 192.124 if form == "monohydrate" else (2 if form == "solution" else 1)
    assert report["estimated_product_g"] == pytest.approx(rows["C6H8O7"]["pure_anhydrous_g"] * ratio)


def test_urea_sulfuric_endpoint_and_actual_nitrogen_sulfur(api_client):
    acid = {
        "chemical": "urea_sulfuric",
        "target_ph": 5.8,
        "water_temperature_c": 25,
        "urea_sulfuric_endpoint": {
            "product_g_per_l_water": 0.25,
            "nitrogen_wt_percent": 10,
            "sulfur_wt_percent": 18,
            "inlet_ph": 7.5,
            "target_ph": 5.8,
            "temperature_c": 25,
            "alkalinity_mg_l_as_caco3": 120,
        },
    }
    settings = {
        "mode": "direct",
        "carrier_temperature": {"chemistry_evidence": {"measured_ph": 7.5, "alkalinity_mg_l_as_caco3": 120}},
        "irrigation_acid": acid,
        "acid_targets_mg_l": {"S": 32, "N_total": 150},
    }
    body = {"recipe": {"liters": 1000, "fertilizers": []}, "settings": settings}
    response = api_client.post("/stock-solutions/plan", json=body)
    assert response.status_code == 200, response.text
    report = response.json()["delivery"]["irrigation_acid"]
    assert report["status"] == "estimated"
    assert report["estimated_product_g"] == pytest.approx(250)
    assert report["nutrient_additions_mg_l"] == pytest.approx({"N_UREA": 25, "N_total": 25, "S": 45})
    rows = {r["chemical"]: r for r in report["nutrient_comparison"]["candidates"]}
    assert rows["urea_sulfuric"]["status"] == "excess"
    acid["target_ph"] = 6.0
    response = api_client.post("/stock-solutions/plan", json=body)
    assert response.status_code == 200, response.text
    assert response.json()["delivery"]["irrigation_acid"]["reason"] == "urea_sulfuric_endpoint_mismatch"
    assert response.json()["exportable"]


def test_comparison_includes_urea_endpoint_without_selecting_it(api_client):
    settings = {
        "mode": "direct",
        "carrier_temperature": {"chemistry_evidence": {"measured_ph": 7.5, "alkalinity_mg_l_as_caco3": 120}},
        "acid_targets_mg_l": {"S": 32, "P": 50, "N_total": 150},
        "irrigation_acid": {
            "chemical": "HNO3",
            "target_ph": 5.8,
            "concentration_wt_percent": 38,
            "urea_sulfuric_endpoint": {
                "product_g_per_l_water": 0.25,
                "nitrogen_wt_percent": 10,
                "sulfur_wt_percent": 18,
                "inlet_ph": 7.5,
                "target_ph": 5.8,
                "temperature_c": 25,
                "alkalinity_mg_l_as_caco3": 120,
            },
        },
    }
    response = api_client.post(
        "/stock-solutions/plan",
        json={"recipe": {"liters": 1000, "fertilizers": [], "water_mg_l": {"SO4": 125}}, "settings": settings},
    )
    assert response.status_code == 200, response.text
    report = response.json()["delivery"]["irrigation_acid"]["nutrient_comparison"]
    rows = {r["chemical"]: r for r in report["candidates"]}
    assert len(rows) == 5
    assert rows["urea_sulfuric"]["status"] == "excess"
    assert rows["urea_sulfuric"]["estimated_product_g"] == pytest.approx(250)
    assert rows["C6H8O7"]["status"] == "excess"
    assert rows["C6H8O7"]["nutrients"]["S"]["acid_mg_per_l"] == 0
    assert rows["HNO3"]["pure_acid_g"] > 0


@pytest.mark.parametrize("kind", ["citric_solid", "citric_liquid", "urea_sulfuric"])
def test_supplemental_acid_transfer_uses_existing_fixed_dose_solver(api_client, kind):
    acid = {
        "chemical": "C6H8O7",
        "target_ph": 5.8,
        "concentration_wt_percent": 99.5,
        "citric_form": "anhydrous",
    }
    if kind == "citric_liquid":
        acid.update(citric_form="solution", concentration_wt_percent=30, density_g_ml=1.15)
    elif kind == "urea_sulfuric":
        acid = {
            "chemical": "urea_sulfuric",
            "target_ph": 5.8,
            "density_g_ml": 1.5,
            "urea_sulfuric_endpoint": {
                "product_g_per_l_water": 0.1,
                "nitrogen_wt_percent": 15,
                "sulfur_wt_percent": 18,
                "inlet_ph": 7.5,
                "target_ph": 5.8,
                "temperature_c": 25,
                "alkalinity_mg_l_as_caco3": 120,
            },
        }
    settings = {
        "mode": "direct",
        "carrier_temperature": {"chemistry_evidence": {"measured_ph": 7.5, "alkalinity_mg_l_as_caco3": 120}},
        "irrigation_acid": acid,
    }
    recipe = {"liters": 1000, "fertilizers": []}
    first = api_client.post("/stock-solutions/plan", json={"recipe": recipe, "settings": settings})
    assert first.status_code == 200, first.text
    report = first.json()["delivery"]["irrigation_acid"]
    assert report["transfer_available"] is True
    payload = {"products": [report["product_declaration"], report["product_declaration"]]}
    added = api_client.post("/fertilizers/acid-products", json=payload)
    assert added.status_code == 200, added.text
    name, duplicate = added.json()["names"]
    assert name == duplicate
    dose = report["delivered_recipe_amount"]
    solved = api_client.post(
        "/solve",
        json={
            "liters": 1000,
            "targets": {"K": 100, "N_total": 100},
            "fertilizers_allowed": [name, "KNO₃"],
            "fixed_grams": {name: dose},
            "ph_adjuster_names": [name],
            "stock_settings": settings,
        },
    )
    assert solved.status_code == 200, solved.text
    result = solved.json()
    plan = result["delivery_plan"]
    row = next(item for item in plan["ingredients"] if item["name"] == name)
    assert row["recipe_amount"] == pytest.approx(dose)
    assert row["unit"] == ("g" if kind == "citric_solid" else "mL")
    assert not plan["delivery"]["acid_accounting"]["requires_review"]
    balance = plan["final_solution"]["contribution_balance"]["elements"]
    for element in ("N_total", "S"):
        assert balance[element]["ph_adjuster_contribution_mg_per_l"] == pytest.approx(
            report["nutrient_additions_mg_l"][element], abs=1e-8
        )


def test_manual_acid_zero_demand_preserves_delivery_settings_after_clearing_fixed_dose(api_client):
    declared = {"chemical": "HNO3", "concentration_wt_percent": 37.1, "density_g_ml": 1.22}
    settings = {
        "mode": "direct",
        "carrier_temperature": {
            "chemistry_evidence": {"measured_ph": 7.5, "alkalinity_mg_l_as_caco3": 120},
        },
        "irrigation_acid": {**declared, "target_ph": 7.5},
    }
    response = api_client.post(
        "/solve",
        json={
            "liters": 1000,
            "targets": {"K": 100},
            "water_profile": {"mg_per_l": {"K": 0, "NO3": 0, "NH4": 0, "CaCO3": 120}},
            "fertilizers_allowed": ["KNO₃"],
            "fixed_grams": {},
            "ph_adjuster_names": [],
            "stock_settings": settings,
        },
    )
    assert response.status_code == 200, response.text
    plan = response.json()["delivery_plan"]
    advice = plan["delivery"]["irrigation_acid"]
    assert advice["status"] == "estimated"
    assert advice["delivered_product_ml"] == 0
    receipt = plan["delivery"]["acid_receipt"]
    assert receipt["status"] == "received"
    assert receipt["route"] == "zero"
    assert receipt["upstream_dose_liters"] == receipt["independent_dose_liters"] == 0
    assert plan["settings"]["irrigation_acid"]["target_ph"] == 7.5
    assert not plan["delivery"]["acid_accounting"]["requires_review"]
    assert all(row["name"] == "KNO₃" for row in plan["ingredients"])


def test_manual_acid_unknown_demand_does_not_report_old_dose_as_zero(api_client):
    product = {"chemical": "HNO3", "concentration_wt_percent": 38, "density_g_ml": 1.2335}
    registered = api_client.post("/fertilizers/acid-products", json={"products": [product]})
    assert registered.status_code == 200, registered.text
    name = registered.json()["names"][0]
    response = api_client.post(
        "/stock-solutions/plan",
        json={
            "recipe": {
                "liters": 1000,
                "fertilizers": [{"name": name, "grams": 10}],
                "ph_adjuster_names": [name],
            },
            "settings": {"mode": "direct", "irrigation_acid": {**product, "target_ph": 5.8}},
        },
    )
    assert response.status_code == 200, response.text
    accounting = response.json()["delivery"]["acid_accounting"]
    row = next(item for item in accounting["rows"] if item.get("name") == name)
    assert row["expected_ml"] is None
    assert row["recipe_ml"] == 10
    assert accounting["requires_review"]
    receipt = response.json()["delivery"]["acid_receipt"]
    assert receipt["status"] == "blocked"
    assert receipt["upstream_dose_liters"] is None
    assert receipt["independent_dose_liters"] is None


def test_direct_preparation_water_acid_accounts_for_other_liquid(api_client):
    acid = {"chemical": "HNO3", "concentration_wt_percent": 38, "density_g_ml": 1.2335}
    other = {"chemical": "H2SO4", "concentration_wt_percent": 30, "density_g_ml": 1.22}
    registered = api_client.post("/fertilizers/acid-products", json={"products": [other]})
    assert registered.status_code == 200, registered.text
    name = registered.json()["names"][0]
    response = api_client.post(
        "/stock-solutions/plan",
        json={
            "recipe": {"liters": 1, "fertilizers": [{"name": name, "grams": 900}]},
            "settings": {
                "mode": "direct",
                "water_acid_advice": {
                    "direct": {**acid, "water_liters": 0.2, "alkalinity_meq_l": 3, "residual_meq_l": 1},
                },
            },
        },
    )
    assert response.status_code == 200, response.text
    plan = response.json()
    advice = plan["delivery"]["manual_ph"]["direct"]["water_treatment"]
    assert advice["status"] == "unavailable"
    assert advice["reason"] == "preparation_water_exceeds_volume"
    assert plan["delivery"]["acid_accounting"]["requires_review"]
    assert plan["ingredients"][0]["recipe_amount"] == 900
    assert plan["makeup_water_liters"] == pytest.approx(0.1)


def test_treatment_of_partial_stock_water_respects_total_declared_preparation_water(api_client):
    acid = {"chemical": "HNO3", "concentration_wt_percent": 38, "density_g_ml": 1.2335}
    other = {"chemical": "H2SO4", "concentration_wt_percent": 30, "density_g_ml": 1.22}
    registered = api_client.post("/fertilizers/acid-products", json={"products": [other]})
    assert registered.status_code == 200, registered.text
    name = registered.json()["names"][0]
    response = api_client.post(
        "/stock-solutions/plan",
        json={
            "recipe": {"liters": 1000, "fertilizers": [{"name": name, "grams": 900}]},
            "settings": {
                "mode": "ab",
                "tanks": {
                    "A": {"liters": 1, "factor": 1000, "preparation_water_liters": 0.2},
                    "B": {"liters": 1, "factor": 1000},
                },
                "assignments": {name: "A"},
                "water_acid_advice": {
                    "A": {**acid, "water_liters": 0.05, "alkalinity_meq_l": 3, "residual_meq_l": 1},
                },
            },
        },
    )
    assert response.status_code == 200, response.text
    plan = response.json()
    advice = plan["delivery"]["manual_ph"]["A"]["water_treatment"]
    assert advice["status"] == "unavailable"
    assert advice["reason"] == "preparation_water_exceeds_volume"
    assert plan["delivery"]["acid_accounting"]["requires_review"]


@pytest.mark.parametrize("chemical", ["HNO3", "H2SO4", "H3PO4", "C6H8O7", "urea_sulfuric"])
def test_manual_acid_end_to_end_save_reload_and_volume_balance(api_client, chemical):
    acid = {"chemical": chemical, "target_ph": 5.8, "concentration_wt_percent": 30, "density_g_ml": 1.2}
    if chemical == "C6H8O7":
        acid.update(citric_form="solution")
    if chemical == "urea_sulfuric":
        acid.pop("concentration_wt_percent")
        acid.update(
            density_g_ml=1.5,
            urea_sulfuric_endpoint={
                "product_g_per_l_water": 0.1,
                "nitrogen_wt_percent": 15,
                "sulfur_wt_percent": 18,
                "inlet_ph": 7.5,
                "target_ph": 5.8,
                "temperature_c": 25,
                "alkalinity_mg_l_as_caco3": 120,
            },
        )
    water = {"K": 0, "NO3": 0, "NH4": 0, "SO4": 125, "CaCO3": 120}
    settings = {
        "mode": "direct",
        "carrier_temperature": {"chemistry_evidence": {"measured_ph": 7.5, "alkalinity_mg_l_as_caco3": 120}},
        "irrigation_acid": acid,
    }
    first = api_client.post(
        "/stock-solutions/plan",
        json={"recipe": {"liters": 1000, "fertilizers": [], "water_mg_l": water}, "settings": settings},
    )
    assert first.status_code == 200, first.text
    report = first.json()["delivery"]["irrigation_acid"]
    assert report["status"] == "estimated"
    registered = api_client.post("/fertilizers/acid-products", json={"products": [report["product_declaration"]]})
    assert registered.status_code == 200, registered.text
    name = registered.json()["names"][0]
    dose = report["delivered_product_ml"]
    assert dose > 0
    solved = api_client.post(
        "/solve",
        json={
            "liters": 1000,
            "targets": {"K": 100},
            "water_profile": {"mg_per_l": water},
            "fertilizers_allowed": [name, "KNO₃"],
            "fixed_grams": {name: dose},
            "ph_adjuster_names": [name],
            "stock_settings": settings,
        },
    )
    assert solved.status_code == 200, solved.text
    result = solved.json()
    plan = result["delivery_plan"]
    assert not plan["delivery"]["acid_accounting"]["requires_review"]
    assert plan["makeup_water_liters"] + plan["delivery"]["direct_liquid_liters"] == pytest.approx(1000)
    assert plan["delivery"]["direct_liquid_liters"] == pytest.approx(dose / 1000)
    material = plan["final_solution"]["contribution_balance"]["material_sources"][name]
    assert material["dose"] == pytest.approx(dose)
    assert material["role"] == "ph_adjuster"
    saved = api_client.post(
        "/recipes",
        json={
            "name": f"End to end acid {chemical}",
            "liters": 1000,
            "fertilizers": result["fertilizers"],
            "ph_adjuster_names": [name],
            "water_mg_l": water,
            "stock_solution": plan["settings"],
        },
    )
    assert saved.status_code == 200, saved.text
    loaded = api_client.get(f"/recipes/{saved.json()['filename']}")
    assert loaded.status_code == 200, loaded.text
    recipe = loaded.json()
    rebuilt = api_client.post("/stock-solutions/plan", json={"recipe": recipe, "settings": recipe["stock_solution"]})
    assert rebuilt.status_code == 200, rebuilt.text
    reconstructed = rebuilt.json()
    assert reconstructed["delivery"]["acid_accounting"] == plan["delivery"]["acid_accounting"]
    assert reconstructed["delivery"]["acid_receipt"] == plan["delivery"]["acid_receipt"]
    assert reconstructed["final_solution"]["contribution_balance"] == plan["final_solution"]["contribution_balance"]


def test_c16_prepared_acid_independent_receipt_without_equipment(api_client):
    product = {"chemical": "HNO3", "concentration_wt_percent": 38, "density_g_ml": 1.2335}
    registered = api_client.post("/fertilizers/acid-products", json={"products": [product]})
    assert registered.status_code == 200, registered.text
    name = registered.json()["names"][0]
    settings = {
        "mode": "ab",
        "tanks": {"A": {"liters": 100, "factor": 100}, "B": {"liters": 100, "factor": 100}},
        "assignments": {"KNO₃": "A", name: "separate"},
        "carrier_temperature": {
            "chemistry_evidence": {"measured_ph": 7.5, "alkalinity_mg_l_as_caco3": 120},
        },
        "irrigation_acid": {**product, "target_ph": 5.8},
    }
    recipe = {"liters": 1000, "fertilizers": [{"name": "KNO₃", "grams": 10}]}
    first = api_client.post("/stock-solutions/plan", json={"recipe": recipe, "settings": settings})
    assert first.status_code == 200, first.text
    dose = first.json()["delivery"]["irrigation_acid"]["delivered_product_ml"]
    assert dose > 0
    assert first.json()["delivery"]["acid_receipt"]["status"] == "blocked"
    recipe["fertilizers"].append({"name": name, "grams": dose})
    recipe["ph_adjuster_names"] = [name]
    response = api_client.post("/stock-solutions/plan", json={"recipe": recipe, "settings": settings})
    assert response.status_code == 200, response.text
    plan = response.json()
    receipt = plan["delivery"]["acid_receipt"]
    assert receipt["status"] == "received", receipt
    assert receipt["route"] == "independent"
    assert receipt["independent_dose_liters"] == pytest.approx(dose / 1000)
    assert receipt["carrier_liters"] == pytest.approx(990 - dose / 1000)
    assert receipt["final_liters"] == 1000
    assert not receipt["execution_authorized"]
    confirmed = api_client.post(
        "/stock-solutions/plan",
        json={"recipe": recipe, "settings": plan["settings"], "acid_receipt_fingerprint": receipt["fingerprint"]},
    )
    assert confirmed.status_code == 200, confirmed.text
    assert confirmed.json()["delivery"]["confirmed_acid_receipt_fingerprint"] == receipt["fingerprint"]


@pytest.mark.parametrize("mode,count", [("direct", 0), ("ab", 2), ("multi", 12)])
def test_manual_ec_observations_bound_to_preparation_without_changing_nutrients(api_client, mode, count):
    names = [
        "KNO₃",
        "KH₂PO₄",
        "K₂SO₄",
        "MgSO₄·7H₂O",
        "NH₄H₂PO₄",
        "H₃BO₃",
        "CuSO₄·5H₂O",
        "K₂HPO₄",
        "(NH₄)₂SO₄",
        "NH₄NO₃",
        "CO(NH₂)₂",
        "KCl",
    ][: count or 2]
    tanks = {name: {"liters": 1000, "factor": 100} for name in "ABCDEFGHIJKL"[:count]}
    payload = {
        "recipe": {"liters": 1000, "fertilizers": [{"name": name, "grams": 0.1} for name in names]},
        "settings": {"mode": mode, "tanks": tanks, "assignments": dict(zip(names, tanks, strict=False))},
    }

    def plan():
        response = api_client.post("/stock-solutions/plan", json=payload)
        assert response.status_code == 200, response.text
        return response.json()

    initial = plan()
    assert initial["exportable"]
    evidence = initial["delivery"]["manual_ec"]
    assert evidence["status"] == "not_recorded"
    assert evidence["scopes"] == [*tanks, "final"]
    values = dict.fromkeys(evidence["scopes"], 1.25)
    values["final"] = 0
    payload["settings"] = initial["settings"]
    payload["settings"]["manual_ec_measurements"] = {
        "preparation_fingerprint": evidence["preparation_fingerprint"],
        "values_mS_cm_at_25": values,
    }
    measured = plan()
    assert measured["delivery"]["manual_ec"]["status"] == "recorded"
    assert measured["delivery"]["manual_ec"]["values_mS_cm_at_25"] == values
    assert not measured["delivery"]["manual_ec"]["live_measurement"]
    assert not measured["delivery"]["manual_ec"]["hardware_command"]
    assert measured["final_solution"] == initial["final_solution"]
    assert measured["ingredients"] == initial["ingredients"]
    assert measured["tanks"] == initial["tanks"]
    payload["settings"] = measured["settings"]
    assert plan()["delivery"]["manual_ec"]["status"] == "recorded"
    payload["recipe"]["liters"] = 2000
    stale = plan()["delivery"]["manual_ec"]
    assert stale["status"] == "stale"
    assert stale["values_mS_cm_at_25"] == {}
    payload["settings"]["manual_ec_measurements"]["values_mS_cm_at_25"]["final"] = -1
    assert api_client.post("/stock-solutions/plan", json=payload).status_code == 422
