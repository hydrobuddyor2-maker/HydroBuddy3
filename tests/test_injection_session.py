import json
import math
from copy import deepcopy

import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature


def _payload(api_client):
    point = {"min_flow_l_per_h": 0, "max_flow_l_per_h": 100, "calibrated_pressure_bar": 2}
    meter = {
        "raw_unit": "register",
        "raw_low": 0,
        "raw_high": 10,
        "flow_low_m3_h": 0,
        "flow_high_m3_h": 10,
        "pulses_per_liter": 10,
    }
    profile = {
        "profile_id": "session-a",
        "revision": 1,
        "name": "Session A",
        "transport": "manual",
        "pumps": {"A": point, "B": point},
        "flowmeters": dict.fromkeys(("main", "A", "B"), meter),
        "simultaneous_max_flow_l_per_h": 100,
    }
    validated = api_client.post("/stock-solutions/equipment-profile/validate", json=profile)
    assert validated.status_code == 200, validated.text
    samples = {
        channel: {
            "sampled_at_s": 100,
            "quality": "good",
            "raw_unit": "register",
            "raw": value,
            "counter": {"epoch": "run-1", "count": 2000},
        }
        for channel, value in (("main", 0.98), ("A", 0.01), ("B", 0.01))
    }
    return {
        "recipe": {"liters": 1000, "fertilizers": [{"name": "KNO₃", "grams": 10}, {"name": "KH₂PO₄", "grams": 10}]},
        "settings": {
            "mode": "ab",
            "tanks": {"A": {"liters": 1000, "factor": 100}, "B": {"liters": 1000, "factor": 100}},
            "assignments": {"KNO₃": "A", "KH₂PO₄": "B"},
        },
        "session_preview": {
            "session_id": "irrigation-1",
            "evaluated_at_s": 101,
            "max_sample_age_s": 2,
            "minimum_main_flow_m3_h": 0.01,
            "tolerance_percent": 5,
            "communication_ok": True,
            "previous_stop_latched": False,
            "profile": profile,
            "profile_fingerprint": validated.json()["fingerprint"],
            "main_flow_basis": "carrier",
            "pumps": {
                channel: {**point, "operating_pressure_bar": 2, "available_liters": 500} for channel in ("A", "B")
            },
            "samples": samples,
            "counter_baselines": {channel: {"epoch": "run-1", "count": 1000} for channel in samples},
            "previous_counters": {channel: {"epoch": "run-1", "count": 1500} for channel in samples},
        },
    }


def _preview(api_client, payload):
    response = api_client.post("/stock-solutions/plan", json=payload)
    assert response.status_code == 200, response.text
    result = response.json()["session_preview"]
    assert not result["hardware_command"]
    assert not result["live_measurement"]
    assert not result["automatic_restart_allowed"]
    assert result["authorization"] == "not_authorized"
    return result


def test_session_preview_reuses_volumetric_targets_and_counter_totals(api_client):
    payload = _payload(api_client)
    result = _preview(api_client, payload)
    assert not result["stop_required"], result
    assert result["targets"]["final_flow_l_per_h"] == pytest.approx(1000)
    assert result["meters"]["main"]["flow_m3_h"] == pytest.approx(0.98)
    assert result["meters"]["main"]["session_volume_m3"] == pytest.approx(0.1)
    assert result["meters"]["A"]["session_volume_m3"] == pytest.approx(0.1)
    assert [row["status"] for row in result["comparisons"]] == ["within_tolerance", "within_tolerance"]
    assert [row["target_l_per_h"] for row in result["comparisons"]] == pytest.approx([10, 10])
    payload["session_preview"]["samples"]["main"]["raw"] = 1.96
    payload["session_preview"]["samples"]["A"]["raw"] = 0.018
    payload["session_preview"]["samples"]["B"]["raw"] = 0.022
    revised = _preview(api_client, payload)
    assert not revised["stop_required"], revised
    assert revised["targets"]["final_flow_l_per_h"] == pytest.approx(2000)
    assert [row["target_l_per_h"] for row in revised["comparisons"]] == pytest.approx([20, 20])
    assert [row["difference_percent"] for row in revised["comparisons"]] == pytest.approx([-10, 10])
    assert [row["status"] for row in revised["comparisons"]] == ["under_injection", "over_injection"]
    draft = revised["targets"]["controller_draft"]
    assert draft["preparation_fingerprint"] == result["targets"]["controller_draft"]["preparation_fingerprint"]


@pytest.mark.parametrize(
    "change,reason",
    [
        ("zero_flow", "insufficient_main_flow"),
        ("threshold", "insufficient_main_flow"),
        ("stale", "main:invalid_sample_time"),
        ("future", "main:invalid_sample_time"),
        ("fault", "A:invalid_sample_quality_or_unit"),
        ("wrong_unit", "A:invalid_sample_quality_or_unit"),
        ("missing", "B:missing_meter_or_sample"),
        ("reset", "main:counter_discontinuity"),
        ("epoch", "main:counter_discontinuity"),
        ("missing_baseline", "main:counter_evidence_incomplete"),
        ("disconnected", "communication_lost"),
        ("latched", "previous_stop_latched"),
        ("changed_profile", "equipment_profile_changed"),
        ("wrong_basis", "wrong_main_flow_basis"),
    ],
)
def test_session_preview_suppresses_targets_on_invalid_evidence(api_client, change, reason):
    payload = _payload(api_client)
    settings = payload["session_preview"]
    samples = settings["samples"]
    if change == "zero_flow":
        samples["main"]["raw"] = 0
    elif change == "threshold":
        samples["main"]["raw"] = 0.01
    elif change == "stale":
        samples["main"]["sampled_at_s"] = 98
    elif change == "future":
        samples["main"]["sampled_at_s"] = 102
    elif change == "fault":
        samples["A"]["quality"] = "fault"
    elif change == "wrong_unit":
        samples["A"]["raw_unit"] = "mA"
    elif change == "missing":
        del samples["B"]
    elif change == "reset":
        samples["main"]["counter"]["count"] = 1200
    elif change == "epoch":
        samples["main"]["counter"]["epoch"] = "reset-2"
    elif change == "missing_baseline":
        del settings["counter_baselines"]["main"]
    elif change == "disconnected":
        settings["communication_ok"] = False
    elif change == "latched":
        settings["previous_stop_latched"] = True
    elif change == "changed_profile":
        settings["profile"]["revision"] = 2
    elif change == "wrong_basis":
        settings["main_flow_basis"] = "final"
    result = _preview(api_client, payload)
    assert result["stop_required"] and result["stop_latched_preview"]
    assert reason in result["stop_reasons"]
    assert result["targets"] is None
    assert result["comparisons"] == []


def test_session_preview_capacity_review_and_no_automatic_restart(api_client):
    payload = _payload(api_client)
    payload["session_preview"]["samples"]["main"]["raw"] = 9.8
    payload["session_preview"]["samples"]["A"]["raw"] = 0.1
    payload["session_preview"]["samples"]["B"]["raw"] = 0.1
    result = _preview(api_client, payload)
    assert result["stop_required"]
    assert "target_requires_equipment_or_preparation_review" in result["stop_reasons"]
    assert result["targets"] is None
    assert "simultaneous_capacity_exceeded" in result["diagnostic_targets"]["findings"]
    recovered = deepcopy(_payload(api_client))
    recovered["session_preview"]["previous_stop_latched"] = result["stop_latched_preview"]
    result = _preview(api_client, recovered)
    assert result["stop_required"] and result["targets"] is None


def _gateway_payload(api_client):
    payload = _payload(api_client)
    settings = payload["session_preview"]
    profile = settings["profile"]
    profile["transport"] = "ble_gateway"
    profile["ble_binding"] = {
        "device_id": "test-gateway",
        "service_uuid": "12345678-1234-1234-1234-123456789abc",
        "characteristic_uuid": "87654321-4321-4321-4321-cba987654321",
        "max_sample_age_s": 2,
    }
    descriptor = api_client.post("/stock-solutions/equipment-profile/validate", json=profile)
    assert descriptor.status_code == 200, descriptor.text
    settings["profile_fingerprint"] = descriptor.json()["fingerprint"]
    settings["gateway_frame"] = {
        "schema_version": 1,
        "device_id": "test-gateway",
        "boot_id": "boot-a",
        "sequence": 2,
        "profile_fingerprint": settings["profile_fingerprint"],
        "samples": settings.pop("samples"),
    }
    settings["gateway_previous"] = {
        "boot_id": "boot-a",
        "sequence": 1,
        "profile_fingerprint": settings["profile_fingerprint"],
    }
    return payload


def test_gateway_read_only_review_and_integrated_preview(api_client):
    payload = _gateway_payload(api_client)
    settings = payload["session_preview"]
    review_payload = {
        "profile": settings["profile"],
        "evaluated_at_s": settings["evaluated_at_s"],
        "frame": settings["gateway_frame"],
        "previous": settings["gateway_previous"],
    }
    response = api_client.post("/stock-solutions/gateway/review", json=review_payload)
    assert response.status_code == 200, response.text
    review = response.json()
    assert review["accepted"] and review["checkpoint"]["sequence"] == 2
    assert not review["device_authentication_verified"] and not review["hardware_command"]
    result = _preview(api_client, payload)
    assert not result["stop_required"], result
    assert result["source"] == "supplied_gateway_frame"
    assert result["gateway_review"] == review
    assert result["targets"]["final_flow_l_per_h"] == pytest.approx(1000)
    assert result["meters"]["main"]["session_volume_m3"] == pytest.approx(0.1)


@pytest.mark.parametrize(
    "change,reason",
    [
        ("replay", "gateway_sequence_not_increasing"),
        ("boot", "gateway_boot_changed"),
        ("identity", "gateway_device_mismatch"),
        ("profile", "equipment_profile_changed"),
        ("mapping", "gateway_meter_mapping_mismatch"),
        ("stale", "main:invalid_sample_time"),
        ("fault", "main:invalid_sample_quality_or_unit"),
        ("range", "main:invalid_calibration_sample"),
    ],
)
def test_gateway_fault_injection_never_restores_targets(api_client, change, reason):
    payload = _gateway_payload(api_client)
    settings = payload["session_preview"]
    frame = settings["gateway_frame"]
    if change == "replay":
        frame["sequence"] = 1
    elif change == "boot":
        frame["boot_id"] = "boot-b"
    elif change == "identity":
        frame["device_id"] = "other"
    elif change == "profile":
        frame["profile_fingerprint"] = "a" * 64
    elif change == "mapping":
        del frame["samples"]["A"]
    elif change == "stale":
        frame["samples"]["main"]["sampled_at_s"] = 90
    elif change == "fault":
        frame["samples"]["main"]["quality"] = "fault"
    elif change == "range":
        frame["samples"]["main"]["raw"] = 11
    result = _preview(api_client, payload)
    assert result["stop_required"] and result["targets"] is None
    assert reason in result["stop_reasons"]
    assert not result["gateway_review"]["accepted"]
    assert result["gateway_review"]["checkpoint"] is None
    recovered = _gateway_payload(api_client)
    recovered["session_preview"]["previous_stop_latched"] = result["stop_latched_preview"]
    assert _preview(api_client, recovered)["targets"] is None


def test_gateway_rejects_mixed_manual_samples_and_commands(api_client):
    payload = _gateway_payload(api_client)
    settings = payload["session_preview"]
    settings["samples"] = settings["gateway_frame"]["samples"]
    assert api_client.post("/stock-solutions/plan", json=payload).status_code == 400
    del settings["samples"]
    settings["gateway_frame"]["hardware_command"] = True
    assert api_client.post("/stock-solutions/plan", json=payload).status_code == 422


def test_fixed_session_stop_and_process_limits(api_client):
    payload = _payload(api_client)
    settings = payload["session_preview"]
    settings["mode_settings"] = {"mode": "fixed_session"}
    result = _preview(api_client, payload)
    assert result["stop_required"]
    assert "session_channel_target_reached_review_all_channels" in result["stop_reasons"]
    assert result["mode_review"]["fixed_session"]["A"]["remaining_liters"] == 0
    settings["mode_settings"] = {"pressure_limit": {"minimum": 1, "maximum": 3}}
    result = _preview(api_client, payload)
    assert result["targets"] is None
    assert "pressure:invalid_or_outside_limits" in result["stop_reasons"]


def test_ec_modes_monitor_without_automatic_correction(api_client):
    payload = _payload(api_client)
    settings = payload["session_preview"]
    settings["mode_settings"] = {
        "mode": "target_ec",
        "ec_target_mS_cm": 2,
        "ec_tolerance_mS_cm": 0.1,
        "ec_reading": {
            "sampled_at_s": 100,
            "quality": "good",
            "value": 1,
            "unit": "mS/cm",
            "temperature_basis_c": 25,
        },
    }
    result = _preview(api_client, payload)
    assert "ec_deviation_requires_review" in result["stop_reasons"]
    assert result["mode_review"]["ec"]["comparable"]
    response = api_client.post("/stock-solutions/plan", json=payload)
    assert response.status_code == 200, response.text
    calculated = response.json()["final_solution"]["ec"]
    assert result["mode_review"]["ec"]["expected_estimate_mS_cm"] == calculated["ec_mS_per_cm"]["25.0"]
    assert result["mode_review"]["ec"]["coverage"] == calculated["coverage"]
    assert not result["mode_review"]["automatic_correction_allowed"]
    settings["mode_settings"]["mode"] = "hybrid"
    settings["mode_settings"]["ec_reading"]["temperature_basis_c"] = 20
    result = _preview(api_client, payload)
    assert "ec_evidence_not_comparable" in result["stop_reasons"]
    assert result["mode_review"]["ec"]["measured_mS_cm"] is None


def test_pump_curve_setpoint_is_non_executable(api_client):
    payload = _payload(api_client)
    settings = payload["session_preview"]
    profile = settings["profile"]
    profile["pump_curves"] = {
        "A": {
            "unit": "Hz",
            "pressure_bar": 2,
            "points": [{"flow_l_per_h": 0, "setpoint": 0}, {"flow_l_per_h": 100, "setpoint": 50}],
        }
    }
    response = api_client.post("/stock-solutions/equipment-profile/validate", json=profile)
    assert response.status_code == 200, response.text
    settings["profile_fingerprint"] = response.json()["fingerprint"]
    result = _preview(api_client, payload)
    assert result["mode_review"]["pump_setpoints"]["A"]["value"] == pytest.approx(5)
    assert not result["mode_review"]["hardware_command"]
    settings["mode_settings"] = {
        "pressure_reading": {"sampled_at_s": 100, "quality": "good", "value": 2, "unit": "bar"}
    }
    assert _preview(api_client, payload)["mode_review"]["pump_setpoints"]["A"]["value"] == pytest.approx(5)
    settings["mode_settings"]["pressure_reading"]["value"] = 3
    rejected = _preview(api_client, payload)
    assert "A:measured_pressure_outside_pump_calibration" in rejected["stop_reasons"]
    assert rejected["mode_review"]["pump_setpoints"] == {}
    settings["mode_settings"]["pressure_reading"].update(value=2, sampled_at_s=90)
    stale = _preview(api_client, payload)
    assert "A:measured_pressure_outside_pump_calibration" in stale["stop_reasons"]
    settings["max_channel_skew_s"] = 0.2
    settings["mode_settings"]["pressure_reading"]["sampled_at_s"] = 99.5
    skewed = _preview(api_client, payload)
    assert "A:measured_pressure_outside_pump_calibration" in skewed["stop_reasons"]
    settings["mode_settings"]["pressure_reading"]["sampled_at_s"] = 100
    assert _preview(api_client, payload)["mode_review"]["pump_setpoints"]["A"]["value"] == pytest.approx(5)


def _trace_payload(api_client, curves=False):
    payload = _payload(api_client)
    initial = payload.pop("session_preview")
    if curves:
        initial["profile"]["pump_curves"] = {
            channel: {
                "unit": "Hz",
                "pressure_bar": 2,
                "points": [{"flow_l_per_h": 0, "setpoint": 0}, {"flow_l_per_h": 100, "setpoint": 50}],
            }
            for channel in ("A", "B")
        }
        descriptor = api_client.post("/stock-solutions/equipment-profile/validate", json=initial["profile"])
        assert descriptor.status_code == 200, descriptor.text
        initial["profile_fingerprint"] = descriptor.json()["fingerprint"]
    payload["session_trace"] = {"initial": initial, "max_step_gap_s": 3, "acknowledgement_timeout_s": 2}
    return payload


def _trace_step(initial, time, flow=0.98):
    samples = deepcopy(initial["samples"])
    for sample in samples.values():
        sample["sampled_at_s"] = time
        sample["counter"]["count"] += int(time - initial["evaluated_at_s"]) * 100
    samples["main"]["raw"] = flow
    return {"evaluated_at_s": time, "communication_ok": True, "samples": samples}


def _trace_result(api_client, payload):
    response = api_client.post("/stock-solutions/plan", json=payload)
    assert response.status_code == 200, response.text
    result = response.json()["session_trace"]
    assert not result["hardware_command"]
    assert not result["live_measurement"]
    assert not result["automatic_restart_allowed"]
    return result


def test_trace_counters_and_latch_survive_recovery(api_client):
    payload = _trace_payload(api_client)
    trace = payload["session_trace"]
    initial = trace["initial"]
    trace["steps"] = [
        _trace_step(initial, 102),
        _trace_step(initial, 103, 0),
        _trace_step(initial, 104),
    ]
    result = _trace_result(api_client, payload)
    history = result["history"]
    assert history[1]["report"]["meters"]["main"]["session_volume_m3"] == pytest.approx(0.11)
    assert not history[1]["report"]["stop_required"]
    assert "insufficient_main_flow" in history[2]["report"]["stop_reasons"]
    assert "previous_stop_latched" in history[3]["report"]["stop_reasons"]
    assert history[3]["report"]["targets"] is None
    assert result["stop_latched"]


@pytest.mark.parametrize(
    "change,reason",
    [
        ("time_gap", "trace_watchdog_or_time_order"),
        ("emergency", "simulated_emergency_stop"),
        ("policy", "trace_mode_or_limits_changed"),
    ],
)
def test_trace_watchdog_emergency_and_policy(api_client, change, reason):
    payload = _trace_payload(api_client)
    trace = payload["session_trace"]
    step = _trace_step(trace["initial"], 102)
    if change == "time_gap":
        step = _trace_step(trace["initial"], 106)
    elif change == "emergency":
        step["emergency_stop"] = True
    else:
        step["mode_readings"] = {"mode": "fixed_session"}
    trace["steps"] = [step]
    report = _trace_result(api_client, payload)["history"][1]["report"]
    assert reason in report["stop_reasons"]
    assert report["targets"] is None


def test_trace_numbered_proposals_acknowledgement_and_timeout(api_client):
    payload = _trace_payload(api_client, curves=True)
    trace = payload["session_trace"]
    result = _trace_result(api_client, payload)
    proposal = result["history"][0]["proposal"]
    assert proposal["sequence"] == 1
    assert proposal["setpoint_estimates"]["A"]["value"] == pytest.approx(5)
    assert not proposal["hardware_command"]
    step = _trace_step(trace["initial"], 102)
    step["acknowledgement"] = {
        "sequence": 1,
        "fingerprint": proposal["fingerprint"],
        "status": "accepted",
        "acknowledged_at_s": 102,
    }
    trace["steps"] = [step]
    result = _trace_result(api_client, payload)
    assert result["history"][1]["acknowledgement"] == "acknowledged"
    assert result["history"][1]["proposal"]["sequence"] == 2
    step["acknowledgement"]["sequence"] = 2
    result = _trace_result(api_client, payload)
    assert result["stop_latched"]
    assert "acknowledgement_mismatch_or_expired" in result["history"][1]["report"]["stop_reasons"]
    trace["steps"] = [_trace_step(trace["initial"], 104)]
    result = _trace_result(api_client, payload)
    assert "acknowledgement_timeout" in result["history"][1]["report"]["stop_reasons"]
    assert result["pending_proposal"] is None


@pytest.mark.parametrize(
    "change,reason",
    [
        ("time_regressed", "main:trace_sample_time_regressed"),
        ("changed_at_same_time", "main:trace_sample_changed_at_same_time"),
    ],
)
def test_trace_rejects_inconsistent_sample_time(api_client, change, reason):
    payload = _trace_payload(api_client)
    trace = payload["session_trace"]
    initial = trace["initial"]
    step = _trace_step(initial, 101.5)
    step["samples"]["main"]["sampled_at_s"] = 99.5 if change == "time_regressed" else 100
    step["samples"]["main"]["raw"] = 0.9
    trace["steps"] = [step, _trace_step(initial, 102)]
    result = _trace_result(api_client, payload)
    assert reason in result["history"][1]["report"]["stop_reasons"]
    assert result["history"][1]["report"]["targets"] is None
    assert result["history"][2]["report"]["targets"] is None
    assert result["stop_latched"]


def test_trace_rejects_switch_from_gateway_to_manual(api_client):
    payload = _gateway_payload(api_client)
    initial = payload.pop("session_preview")
    manual_initial = {**initial, "samples": initial["gateway_frame"]["samples"]}
    step = _trace_step(manual_initial, 102)
    payload["session_trace"] = {
        "initial": initial,
        "max_step_gap_s": 3,
        "acknowledgement_timeout_s": 2,
        "steps": [step, _trace_step(manual_initial, 103)],
    }
    result = _trace_result(api_client, payload)
    assert not result["history"][0]["report"]["stop_required"]
    assert "trace_observation_source_changed" in result["history"][1]["report"]["stop_reasons"]
    assert result["history"][1]["report"]["targets"] is None
    assert result["history"][2]["report"]["targets"] is None
    assert result["stop_latched"]


def test_session_product_amount_requires_declared_prepared_concentration(api_client):
    payload = _payload(api_client)
    result = _preview(api_client, payload)
    assert result["session_material_amounts"]["A"]["status"] == "prepared_concentration_not_declared"
    assert result["session_material_amounts"]["A"]["materials"] == []
    settings = payload["session_preview"]
    payload["settings"]["tanks"]["A"]["prepared"] = {
        "actual_liters": 100,
        "available_liters": 50,
        "amounts_per_l": {"KNO₃": 1},
    }
    settings["pumps"]["A"]["available_liters"] = 50
    settings["previous_counters"]["A"]["count"] = 1050
    settings["samples"]["A"]["counter"]["count"] = 1100
    result = _preview(api_client, payload)
    assert result["meters"]["A"]["session_volume_m3"] == pytest.approx(0.01)
    amounts = result["session_material_amounts"]["A"]
    assert amounts["status"] == "calculated_from_declared_concentration_and_counter"
    assert amounts["materials"] == [{"name": "KNO₃", "concentration_per_l": 1, "amount": 10, "unit": "g"}]
    assert result["session_material_amounts"]["B"]["materials"] == []
    settings["samples"]["A"]["counter"]["epoch"] = "reset"
    result = _preview(api_client, payload)
    assert result["session_material_amounts"]["A"]["status"] == "counter_volume_unavailable"
    assert result["session_material_amounts"]["A"]["materials"] == []
    settings["samples"]["A"]["counter"]["epoch"] = "run-1"
    settings["communication_ok"] = False
    result = _preview(api_client, payload)
    assert result["session_material_amounts"]["A"]["status"] == "observation_context_invalid"
    assert result["session_material_amounts"]["A"]["materials"] == []


def _ec_counter_fixture(settings):
    # EC adjustment needs actual cumulative budgets; the generic 100 L per stock
    # fixture represents overdelivery for a 10 L target, not a valid correction.
    for channel in ("main", "A", "B"):
        settings["samples"][channel]["counter"]["count"] = 1000
        settings["previous_counters"][channel]["count"] = 1000


def test_bounded_ec_adjustment_preserves_ratio_and_limits(api_client):
    payload = _payload(api_client)
    payload["recipe"].update(osmosis_percent=100, water_mg_l={})
    settings = payload["session_preview"]
    _ec_counter_fixture(settings)
    settings["profile"]["pump_curves"] = {
        channel: {
            "unit": "Hz",
            "pressure_bar": 2,
            "points": [{"flow_l_per_h": 0, "setpoint": 0}, {"flow_l_per_h": 100, "setpoint": 50}],
        }
        for channel in ("A", "B")
    }
    validated = api_client.post("/stock-solutions/equipment-profile/validate", json=settings["profile"])
    assert validated.status_code == 200, validated.text
    settings["profile_fingerprint"] = validated.json()["fingerprint"]
    settings["mode_settings"] = {
        "mode": "target_ec",
        "ec_target_mS_cm": 2,
        "ec_tolerance_mS_cm": 0.1,
        "ec_reading": {
            "sampled_at_s": 100,
            "quality": "good",
            "value": 1,
            "unit": "mS/cm",
            "temperature_basis_c": 25,
        },
        "ec_adjustment": {
            "sensitivity_mS_cm_per_multiplier": 1,
            "minimum_multiplier": 0.9,
            "maximum_multiplier": 1.1,
            "maximum_step": 0.05,
            "mixing_delay_s": 5,
            "previous_multiplier": 1,
            "last_change_at_s": 90,
        },
    }
    result = _preview(api_client, payload)
    assert not result["stop_required"], result
    correction = result["mode_review"]["ec_adjustment"]
    assert correction["multiplier"] == pytest.approx(1.05)
    assert correction["corrected_flow_l_per_h"] == pytest.approx({"A": 10.5, "B": 10.5})
    assert correction["pump_setpoints"]["A"]["value"] == pytest.approx(5.25)
    nominal = api_client.post("/stock-solutions/plan", json=payload).json()["final_solution"]
    delivered = correction["estimated_solution"]
    expected_k = (
        (nominal["water_elements_mg_per_l"].get("K", 0) + 1.05 * nominal["fertilizer_elements_mg_per_l"]["K"])
        * 1000
        / 1001
    )
    assert delivered["elements_mg_per_l"]["K"] == pytest.approx(expected_k)
    assert delivered["ec"]["ec_mS_per_cm"]["25.0"] > nominal["ec"]["ec_mS_per_cm"]["25.0"]
    assert result["mode_review"]["automatic_correction_allowed"]
    settings["max_channel_skew_s"] = 0.2
    settings["mode_settings"]["ec_reading"]["sampled_at_s"] = 99.5
    skewed = _preview(api_client, payload)
    assert "ec_flow_sample_skew_exceeds_declared_limit" in skewed["stop_reasons"]
    assert skewed["mode_review"]["pump_setpoints"] == {}
    assert skewed["mode_review"]["ec_adjustment"] is None
    settings["mode_settings"]["ec_reading"]["sampled_at_s"] = 100
    del settings["max_channel_skew_s"]
    settings["mode_settings"]["ec_reading"]["value"] = 2
    hold = _preview(api_client, payload)
    assert hold["mode_review"]["ec_adjustment"]["decision"] == "hold"
    assert not hold["mode_review"]["automatic_correction_allowed"]
    assert hold["mode_review"]["effective_flow_targets_l_per_h"] == pytest.approx({"A": 10, "B": 10})
    settings["mode_settings"]["ec_reading"]["value"] = 1
    settings["mode_settings"]["pressure_reading"] = {"sampled_at_s": 100, "quality": "good", "value": 3, "unit": "bar"}
    unsafe = _preview(api_client, payload)
    assert "A:measured_pressure_outside_pump_calibration" in unsafe["stop_reasons"]
    assert unsafe["mode_review"]["ec_adjustment"] is None
    assert not unsafe["mode_review"]["automatic_correction_allowed"]
    del settings["mode_settings"]["pressure_reading"]
    # Reuse the same input but constrain the final potassium concentration.
    policy = settings["mode_settings"]["ec_adjustment"]
    policy["nutrient_bounds_mg_per_l"] = {"K": {"maximum": 0.0}}
    blocked = _preview(api_client, payload)
    assert "ec_nutrient_bounds_require_review" in blocked["stop_reasons"]
    assert blocked["mode_review"]["ec"]["blocked_nutrients"] == ["K"]
    assert not blocked["mode_review"]["pump_setpoints"]
    policy["nutrient_bounds_mg_per_l"]["K"]["maximum"] = 100
    payload["recipe"]["water_mg_l"] = {"K": 0}
    settings["mode_settings"]["mode"] = "hybrid"
    hybrid = _preview(api_client, payload)
    assert not hybrid["stop_required"], hybrid
    assert hybrid["mode_review"]["ec_adjustment"]["estimated_solution"]["elements_mg_per_l"]["K"] < 100
    assert hybrid["mode_review"]["ph"]["correction"] == "requires_stage_8"
    settings["mode_settings"]["mode"] = "target_ec"
    payload["recipe"]["water_mg_l"] = {}
    del policy["nutrient_bounds_mg_per_l"]
    settings["mode_settings"]["ec_adjustment"]["last_change_at_s"] = 100
    result = _preview(api_client, payload)
    assert result["mode_review"]["ec_adjustment"]["multiplier"] == 1
    assert result["mode_review"]["ec_adjustment"]["waiting_for_mixing"]
    settings["mode_settings"]["ec_adjustment"]["last_change_at_s"] = 90
    settings["mode_settings"]["ec_adjustment"]["previous_multiplier"] = 1.1
    result = _preview(api_client, payload)
    assert "ec_adjustment_outside_approved_limits" in result["stop_reasons"]


def test_c12_ec_trace_advances_checkpoint_only_after_matching_ack(api_client):
    payload = _trace_payload(api_client, curves=True)
    trace = payload["session_trace"]
    trace.update(max_step_gap_s=10, acknowledgement_timeout_s=8)
    payload["recipe"].update(osmosis_percent=100, water_mg_l={})
    initial = trace["initial"]
    _ec_counter_fixture(initial)
    initial["mode_settings"] = {
        "mode": "target_ec",
        "ec_target_mS_cm": 2,
        "ec_tolerance_mS_cm": 0.1,
        "ec_reading": {
            "sampled_at_s": 100,
            "quality": "good",
            "value": 1,
            "unit": "mS/cm",
            "temperature_basis_c": 25,
        },
        "ec_adjustment": {
            "sensitivity_mS_cm_per_multiplier": 1,
            "minimum_multiplier": 0.9,
            "maximum_multiplier": 1.2,
            "maximum_step": 0.05,
            "mixing_delay_s": 5,
            "previous_multiplier": 1,
            "last_change_at_s": 90,
        },
    }
    proposal = _trace_result(api_client, payload)["pending_proposal"]
    assert proposal["ec_multiplier_candidate"] == pytest.approx(1.05)

    def step_at(now, flow):
        step = _trace_step(initial, now)
        step["mode_readings"] = deepcopy(initial["mode_settings"])
        step["mode_readings"]["ec_reading"]["sampled_at_s"] = now
        step["samples"]["main"]["counter"]["count"] = 1000 + 3 * (now - 101)
        for channel in ("A", "B"):
            step["samples"][channel]["raw"] = flow
            step["samples"][channel]["counter"]["count"] = 1000
        return step

    def acknowledge(step, issued):
        step["acknowledgement"] = {
            "sequence": issued["sequence"],
            "fingerprint": issued["fingerprint"],
            "status": "accepted",
            "acknowledged_at_s": step["evaluated_at_s"],
        }

    pending_step = step_at(102, 0.01)
    trace["steps"] = [pending_step]
    pending = _trace_result(api_client, payload)
    assert pending["pending_proposal"] == proposal
    assert pending["history"][1]["report"]["mode_review"]["ec_adjustment"]["previous_multiplier"] == 1

    applied = step_at(103, 0.0105)
    acknowledge(applied, proposal)
    trace["steps"] = [pending_step, applied]
    held = _trace_result(api_client, payload)
    assert not held["stop_latched"], held
    correction = held["history"][-1]["report"]["mode_review"]["ec_adjustment"]
    assert correction["previous_multiplier"] == pytest.approx(1.05)
    assert correction["multiplier"] == pytest.approx(1.05)
    assert correction["last_change_at_s"] == 103
    assert correction["waiting_for_mixing"]

    next_step = step_at(109, 0.0105)
    acknowledge(next_step, held["pending_proposal"])
    trace["steps"].append(next_step)
    result = _trace_result(api_client, payload)
    assert not result["stop_latched"], result
    assert result["pending_proposal"]["ec_multiplier_candidate"] == pytest.approx(1.1)
    next_step["mode_readings"]["ec_adjustment"]["previous_multiplier"] = 1.1
    changed = _trace_result(api_client, payload)
    assert changed["stop_latched"]
    assert "trace_mode_or_limits_changed" in changed["history"][-1]["report"]["stop_reasons"]


def test_gateway_checkpoint_rejects_repeated_sensor_time_even_with_higher_sequence(api_client):
    payload = _gateway_payload(api_client)
    settings = payload["session_preview"]
    frame = settings["gateway_frame"]
    request = {
        "profile": settings["profile"],
        "evaluated_at_s": 101,
        "frame": frame,
        "previous": settings["gateway_previous"],
    }
    first = api_client.post("/stock-solutions/gateway/review", json=request).json()
    assert first["accepted"]
    assert first["checkpoint"]["sample_times"] == dict.fromkeys(frame["samples"], 100)
    settings["gateway_previous"] = first["checkpoint"]
    frame["sequence"] += 1
    repeated = _preview(api_client, payload)
    assert repeated["stop_required"] and repeated["targets"] is None
    assert "main:gateway_sample_time_not_increasing" in repeated["stop_reasons"]
    assert repeated["gateway_review"]["checkpoint"] is None
    for sample in frame["samples"].values():
        sample["sampled_at_s"] = 100.5
    current = _preview(api_client, payload)
    assert current["gateway_review"]["accepted"]
    assert current["gateway_review"]["checkpoint"]["sample_times"]["main"] == 100.5
    settings["gateway_previous"]["sample_times"].pop("A")
    incomplete = _preview(api_client, payload)
    assert "gateway_checkpoint_meter_mapping_mismatch" in incomplete["stop_reasons"]
    assert incomplete["targets"] is None


def _sign_gateway_frame(private_key, frame, raw=None):
    raw = json.dumps(frame, separators=(",", ":"), allow_nan=False).encode() if raw is None else raw
    signature = private_key.sign(raw, ec.ECDSA(hashes.SHA256()))
    r, s = decode_dss_signature(signature)
    return {
        "payload_hex": raw.hex(),
        "signature_hex": (r.to_bytes(32, "big") + s.to_bytes(32, "big")).hex(),
    }


def _signed_gateway_payload(api_client):
    payload = _gateway_payload(api_client)
    settings = payload["session_preview"]
    private_key = ec.generate_private_key(ec.SECP256R1())
    settings["profile"]["ble_binding"].update(
        {
            "public_key_hex": private_key.public_key()
            .public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
            .hex(),
            "frame_characteristic_uuids": ["11111111-1234-1234-1234-123456789abc"],
        }
    )
    descriptor = api_client.post("/stock-solutions/equipment-profile/validate", json=settings["profile"])
    assert descriptor.status_code == 200
    fingerprint = descriptor.json()["fingerprint"]
    settings["profile_fingerprint"] = fingerprint
    settings["gateway_frame"]["profile_fingerprint"] = fingerprint
    settings["gateway_previous"]["profile_fingerprint"] = fingerprint
    settings["gateway_proof"] = _sign_gateway_frame(private_key, settings["gateway_frame"])
    return payload, private_key


def _signed_review_payload(settings):
    return {
        "profile": settings["profile"],
        "evaluated_at_s": settings["evaluated_at_s"],
        "frame": settings["gateway_frame"],
        "previous": settings["gateway_previous"],
        "proof": settings.get("gateway_proof"),
    }


def test_signed_gateway_core_verifies_exact_bytes_and_session_preview(api_client):
    payload, _ = _signed_gateway_payload(api_client)
    settings = payload["session_preview"]
    result = api_client.post("/stock-solutions/gateway/review", json=_signed_review_payload(settings))
    assert result.status_code == 200, result.text
    report = result.json()
    assert report["accepted"] and report["device_authentication_verified"]
    assert not report["hardware_command"] and not report["live_measurement"]
    preview = _preview(api_client, payload)
    assert preview["gateway_review"] == report
    assert not preview["stop_required"]


@pytest.mark.parametrize("fault", ["missing", "changed_frame", "changed_bytes", "wrong_key", "duplicate_key"])
def test_signed_gateway_rejects_bad_evidence_in_api_and_session(api_client, fault):
    payload, private_key = _signed_gateway_payload(api_client)
    settings = payload["session_preview"]
    frame = settings["gateway_frame"]
    if fault == "missing":
        del settings["gateway_proof"]
    elif fault == "changed_frame":
        frame["samples"]["main"]["raw"] = 2
    elif fault == "changed_bytes":
        raw = bytes.fromhex(settings["gateway_proof"]["payload_hex"])
        settings["gateway_proof"]["payload_hex"] = (raw + b" ").hex()
    elif fault == "wrong_key":
        settings["gateway_proof"] = _sign_gateway_frame(ec.generate_private_key(ec.SECP256R1()), frame)
    else:
        raw = ('{"schema_version":1,' + json.dumps(frame)[1:]).encode()
        settings["gateway_proof"] = _sign_gateway_frame(private_key, frame, raw)
    response = api_client.post("/stock-solutions/gateway/review", json=_signed_review_payload(settings))
    assert response.status_code == 200, response.text
    report = response.json()
    assert not report["accepted"] and not report["device_authentication_verified"]
    assert report["checkpoint"] is None
    reason = "gateway_signature_missing" if fault == "missing" else "gateway_signature_invalid"
    assert reason in report["reasons"]
    preview = _preview(api_client, payload)
    assert preview["stop_required"] and preview["targets"] is None
    assert reason in preview["stop_reasons"]


def test_gateway_durable_acceptance_and_explicit_recovery(api_client, monkeypatch, isolated_app_root):
    from types import SimpleNamespace

    monkeypatch.setattr("horticalc.injection_session.time", SimpleNamespace(time=lambda: 101))
    payload, key = _signed_gateway_payload(api_client)
    settings = payload["session_preview"]
    frame = settings["gateway_frame"]
    request = {"profile": settings["profile"], "frame": frame, "proof": _sign_gateway_frame(key, frame)}
    route = "/stock-solutions/gateway/accept"

    def accept():
        response = api_client.post(route, json=request)
        assert response.status_code == 200, response.text
        return response.json()

    first = accept()
    assert first["accepted"] and first["history_persisted"] and not first["hardware_command"]
    history_path = isolated_app_root / "user" / "gateway_history" / (settings["profile_fingerprint"] + ".json")
    before = history_path.read_bytes()
    replay = accept()
    assert not replay["accepted"] and "gateway_sequence_not_increasing" in replay["reasons"]
    assert history_path.read_bytes() == before
    frame["boot_id"] = "new-boot"
    frame["sequence"] = 1
    for sample in frame["samples"].values():
        sample["sampled_at_s"] = 100.5
    request["proof"] = _sign_gateway_frame(key, frame)
    rejected = accept()
    assert not rejected["accepted"] and "gateway_boot_changed" in rejected["reasons"]
    assert rejected["recovery_from_boot_id"] == first["checkpoint"]["boot_id"]
    assert history_path.read_bytes() == before
    request["recover_from_boot_id"] = rejected["recovery_from_boot_id"]
    recovered = accept()
    assert recovered["accepted"] and recovered["boot_recovered"] and recovered["history_persisted"]
    assert recovered["automatic_restart_allowed"] is False
    assert recovered["hardware_command"] is False
    saved = json.loads(history_path.read_text(encoding="utf-8"))
    assert saved["retired_boots"] == [first["checkpoint"]["boot_id"]]
    assert len(saved["recent"]) == 2
    assert saved["recent"][-1]["proof"] == request["proof"]
    request.pop("recover_from_boot_id")
    # The core may have committed recovery before the browser/native CAS failed.
    request["previous"] = first["checkpoint"]
    frame["sequence"] = 2
    for sample in frame["samples"].values():
        sample["sampled_at_s"] = 100.6
    request["proof"] = _sign_gateway_frame(key, frame)
    reconciled = accept()
    assert reconciled["accepted"] and reconciled["client_checkpoint_retired"]
    assert not reconciled["boot_recovered"]
    assert reconciled["previous_checkpoint"] == recovered["checkpoint"]
    request.pop("previous")
    frame["boot_id"] = first["checkpoint"]["boot_id"]
    frame["sequence"] = 100
    for sample in frame["samples"].values():
        sample["sampled_at_s"] = 100.75
    request["proof"] = _sign_gateway_frame(key, frame)
    assert "gateway_retired_boot" in accept()["reasons"]
    # Valid JSON with an altered checkpoint must not become the trusted baseline.
    damaged = json.loads(history_path.read_text(encoding="utf-8"))
    damaged["recent"][-1]["checkpoint"]["sequence"] = 0
    history_path.write_text(json.dumps(damaged), encoding="utf-8")
    before = history_path.read_bytes()
    response = api_client.post(route, json=request)
    assert response.status_code == 400
    assert history_path.read_bytes() == before
    history_path.write_text("{damaged", encoding="utf-8")
    response = api_client.post(route, json=request)
    assert response.status_code == 400
    assert history_path.read_text(encoding="utf-8") == "{damaged"


def test_gateway_acceptance_owns_time_and_requires_signature(api_client, monkeypatch):
    from types import SimpleNamespace

    payload, _ = _signed_gateway_payload(api_client)
    settings = payload["session_preview"]
    monkeypatch.setattr("horticalc.injection_session.time", SimpleNamespace(time=lambda: 10000))
    request = {
        "profile": settings["profile"],
        "frame": settings["gateway_frame"],
        "proof": settings["gateway_proof"],
    }
    route = "/stock-solutions/gateway/accept"
    report = api_client.post(route, json=request).json()
    assert not report["accepted"]
    assert "main:invalid_sample_time" in report["reasons"]
    assert not report["history_persisted"]
    assert api_client.post(route, json={**request, "evaluated_at_s": 101}).status_code == 422
    request.pop("proof")
    assert api_client.post(route, json=request).status_code == 422


def test_c11_counter_epoch_total_and_sensor_metadata(api_client):
    payload = _payload(api_client)
    session = payload["session_preview"]
    session["mode_settings"] = {
        "temperature_reading": {"sampled_at_s": 100, "quality": "good", "value": 24.5, "unit": "°C"},
        "pressure_reading": {"sampled_at_s": 100, "quality": "good", "value": 2, "unit": "bar"},
        "level_reading": {"sampled_at_s": 100, "quality": "unknown", "value": 40, "unit": "L"},
    }
    result = _preview(api_client, payload)
    assert not result["stop_required"], result
    for channel in ("main", "A", "B"):
        meter = result["meters"][channel]
        assert meter["counter_volume_m3"] == pytest.approx(0.2)
        assert meter["session_volume_m3"] == pytest.approx(0.1)
        assert meter["counter"] == {"epoch": "run-1", "count": 2000}
        assert meter["sampled_at_s"] == 100
        assert meter["quality"] == "good"
        assert meter["raw_unit"] == "register"
    sensors = result["mode_review"]["process_observations"]
    assert sensors["temperature"]["value"] == 24.5
    assert sensors["temperature"]["unit"] == "°C"
    assert sensors["pressure"]["value"] == 2
    assert sensors["level"]["value"] is None
    session["samples"]["main"]["counter"]["epoch"] = "reset"
    session["mode_settings"]["temperature_reading"]["sampled_at_s"] = 90
    stale = _preview(api_client, payload)
    assert stale["stop_required"]
    assert stale["meters"]["main"]["counter_volume_m3"] is None
    assert stale["meters"]["main"]["session_volume_m3"] is None
    assert stale["mode_review"]["process_observations"]["temperature"]["value"] is None


def test_c11_counter_independent_quality_and_explicit_overflow(api_client):
    payload = _payload(api_client)
    session = payload["session_preview"]
    counter = session["samples"]["main"]["counter"]
    counter.update(sampled_at_s=100.5, quality="good", sequence=2, event="normal")
    report = _preview(api_client, payload)
    assert report["meters"]["main"]["counter_volume_m3"] == pytest.approx(0.2)
    counter["sampled_at_s"] = 95
    report = _preview(api_client, payload)
    assert "main:counter_evidence_invalid" in report["stop_reasons"]
    assert report["meters"]["main"]["counter_volume_m3"] is None
    counter.update(sampled_at_s=100.5, event="overflow")
    report = _preview(api_client, payload)
    assert "main:counter_discontinuity" in report["stop_reasons"]
    assert report["meters"]["main"]["counter_discontinuity_kind"] == "overflow"
    assert report["meters"]["main"]["session_volume_m3"] is None


@pytest.mark.parametrize("baseline_time", [100, 100.25])
def test_c11_counter_rejects_contradictory_baseline_time(api_client, baseline_time):
    payload = _payload(api_client)
    session = payload["session_preview"]
    session["counter_baselines"]["main"].update(sampled_at_s=baseline_time, quality="good", sequence=1, event="normal")
    session["previous_counters"]["main"].update(sampled_at_s=100, quality="good", sequence=2, event="normal")
    session["samples"]["main"]["counter"].update(sampled_at_s=100.5, quality="good", sequence=3, event="normal")
    result = _preview(api_client, payload)
    assert "main:counter_discontinuity" in result["stop_reasons"]
    assert result["meters"]["main"]["session_volume_m3"] is None
    assert result["meters"]["main"]["counter_volume_m3"] is None
    assert result["targets"] is None
    session["counter_baselines"]["main"]["sampled_at_s"] = 99
    valid = _preview(api_client, payload)
    assert not valid["stop_required"], valid
    assert valid["meters"]["main"]["session_volume_m3"] == pytest.approx(0.1)


def test_c11_counter_conversion_failure_preserves_calibrated_flow(api_client):
    payload = _payload(api_client)
    session = payload["session_preview"]
    session["profile"]["flowmeters"]["main"]["pulses_per_liter"] = 1e-310
    descriptor = api_client.post("/stock-solutions/equipment-profile/validate", json=session["profile"])
    assert descriptor.status_code == 200, descriptor.text
    session["profile_fingerprint"] = descriptor.json()["fingerprint"]
    session["samples"]["main"]["counter"]["count"] = 1001
    session["previous_counters"]["main"]["count"] = 1000
    result = _preview(api_client, payload)
    meter = result["meters"]["main"]
    assert meter["status"] == "valid"
    assert meter["flow_m3_h"] == pytest.approx(0.98)
    assert meter["counter_status"] == "counter_conversion_invalid"
    assert meter["counter_volume_m3"] is None
    assert meter["session_volume_m3"] is None
    assert result["stop_required"]
    assert result["targets"] is None


def test_c11_signed_monitor_stale_counter_does_not_expire_valid_flow(api_client, monkeypatch):
    from types import SimpleNamespace

    monkeypatch.setattr("horticalc.injection_session.time", SimpleNamespace(time=lambda: 101))
    payload, key = _signed_gateway_payload(api_client)
    settings = payload["session_preview"]
    frame = settings["gateway_frame"]
    route = "/stock-solutions/gateway/accept"

    def accept():
        response = api_client.post(
            route,
            json={"profile": settings["profile"], "frame": frame, "proof": _sign_gateway_frame(key, frame)},
        )
        assert response.status_code == 200, response.text
        return response.json()

    for sample in frame["samples"].values():
        sample["counter"].update(sampled_at_s=100, quality="good", sequence=1, event="normal")
    assert accept()["accepted"]
    frame["sequence"] += 1
    for sample in frame["samples"].values():
        sample["sampled_at_s"] = 100.5
        sample["counter"].update(sampled_at_s=100.5, sequence=2, count=2100)
    frame["samples"]["main"]["counter"]["sampled_at_s"] = 90
    report = accept()
    assert report["accepted"]
    monitor = report["monitor"]
    assert monitor["observation_status"] == "partial_or_invalid"
    assert monitor["max_observation_age_s"] == pytest.approx(0.5)
    assert monitor["meters"]["main"]["flow_m3_h"] == pytest.approx(0.98)
    assert monitor["meters"]["main"]["counter_status"] == "counter_evidence_invalid"
    assert monitor["meters"]["main"]["interval_volume_m3"] is None
    assert monitor["meters"]["A"]["interval_volume_m3"] == pytest.approx(0.01)
    assert not monitor["hardware_command"]

    frame["sequence"] += 1
    for sample in frame["samples"].values():
        sample["sampled_at_s"] = 100.75
        sample["counter"].update(sampled_at_s=100.75, sequence=3, count=2200)
    recovered = accept()["monitor"]
    assert recovered["meters"]["main"]["counter_status"] == "counter_evidence_invalid"
    assert recovered["meters"]["main"]["interval_volume_m3"] is None
    assert recovered["meters"]["A"]["interval_volume_m3"] == pytest.approx(0.01)

    frame["sequence"] += 1
    for sample in frame["samples"].values():
        sample["sampled_at_s"] = 100.9
        sample["counter"].update(sampled_at_s=100.9, sequence=4, count=2300)
    next_monitor = accept()["monitor"]
    assert next_monitor["meters"]["main"]["interval_volume_m3"] == pytest.approx(0.01)


def test_c11_trace_allows_new_temperature_observation_without_policy_change(api_client):
    payload = _trace_payload(api_client)
    trace = payload["session_trace"]
    initial = trace["initial"]
    initial["mode_settings"] = {
        "temperature_reading": {"sampled_at_s": 100, "quality": "good", "value": 24, "unit": "°C"}
    }
    step = _trace_step(initial, 102)
    step["mode_readings"] = {"temperature_reading": {"sampled_at_s": 102, "quality": "good", "value": 25, "unit": "°C"}}
    trace["steps"] = [step]
    report = _trace_result(api_client, payload)["history"][1]["report"]
    assert "trace_mode_or_limits_changed" not in report["stop_reasons"]
    assert report["mode_review"]["process_observations"]["temperature"]["value"] == 25


def test_c11_signed_gateway_process_readings_are_bound_to_signature_and_time(api_client):
    payload, key = _signed_gateway_payload(api_client)
    settings = payload["session_preview"]
    settings["profile"]["ble_binding"]["process_sensors"] = ["temperature", "ec"]
    response = api_client.post("/stock-solutions/equipment-profile/validate", json=settings["profile"])
    assert response.status_code == 200, response.text
    fingerprint = response.json()["fingerprint"]
    settings["profile_fingerprint"] = fingerprint
    frame = settings["gateway_frame"]
    frame["profile_fingerprint"] = fingerprint
    settings["gateway_previous"] = None
    frame["process"] = {
        "temperature": {"sampled_at_s": 100, "quality": "good", "value": 24.5, "unit": "°C"},
        "ec": {"sampled_at_s": 100, "quality": "good", "value": 2.1, "unit": "mS/cm", "temperature_basis_c": 25},
    }
    settings["gateway_proof"] = _sign_gateway_frame(key, frame)
    report = api_client.post("/stock-solutions/gateway/review", json=_signed_review_payload(settings)).json()
    assert report["accepted"] and report["device_authentication_verified"]
    assert report["process_observations"]["temperature"]["value"] == 24.5
    assert report["checkpoint"]["process_times"] == {"temperature": 100, "ec": 100}
    preview = _preview(api_client, payload)
    assert preview["mode_review"]["process_observations"]["ec"]["value"] == 2.1
    frame["process"]["temperature"]["value"] = 27
    tampered = api_client.post("/stock-solutions/gateway/review", json=_signed_review_payload(settings)).json()
    assert not tampered["accepted"] and tampered["process_observations"] == {}
    frame["process"]["temperature"]["sampled_at_s"] = 90
    settings["gateway_proof"] = _sign_gateway_frame(key, frame)
    stale = api_client.post("/stock-solutions/gateway/review", json=_signed_review_payload(settings)).json()
    assert not stale["accepted"]
    assert "temperature:invalid_gateway_process_sample" in stale["reasons"]


def test_c11_signed_fault_diagnostic_keeps_independent_flow_without_accepting_frame(api_client, monkeypatch):
    from types import SimpleNamespace

    monkeypatch.setattr("horticalc.injection_session.time", SimpleNamespace(time=lambda: 101))
    payload, key = _signed_gateway_payload(api_client)
    settings = payload["session_preview"]
    frame = settings["gateway_frame"]
    request = {"profile": settings["profile"], "frame": frame, "proof": _sign_gateway_frame(key, frame)}
    route = "/stock-solutions/gateway/accept"
    first = api_client.post(route, json=request).json()
    assert first["accepted"]
    frame["sequence"] += 1
    for sample in frame["samples"].values():
        sample["sampled_at_s"] = 100.5
    frame["samples"]["A"]["quality"] = "fault"
    request["proof"] = _sign_gateway_frame(key, frame)
    request["monitor_diagnostic"] = True
    faulty = api_client.post(route, json=request).json()
    assert not faulty["accepted"] and faulty["checkpoint"] is None and not faulty["history_persisted"]
    assert faulty["samples"] == {}
    diagnostic = faulty["diagnostic_monitor"]
    assert diagnostic["meters"]["main"]["flow_m3_h"] is not None
    assert diagnostic["meters"]["A"]["flow_m3_h"] is None
    assert all(meter["interval_volume_m3"] is None for meter in diagnostic["meters"].values())
    assert diagnostic["hardware_command"] is False
    frame["sequence"] += 1
    for sample in frame["samples"].values():
        sample["sampled_at_s"] = 100.75
    frame["samples"]["A"]["quality"] = "good"
    request["proof"] = _sign_gateway_frame(key, frame)
    resumed = api_client.post(route, json=request).json()
    assert resumed["accepted"]
    assert all(meter["interval_volume_m3"] is None for meter in resumed["monitor"]["meters"].values())


def test_c12_fixed_mode_remaining_water_and_channel_budget(api_client):
    payload = _payload(api_client)
    settings = payload["session_preview"]
    settings["mode_settings"] = {"mode": "fixed_session"}
    for channel in ("A", "B"):
        settings["samples"][channel]["counter"]["count"] = 1050
        settings["previous_counters"][channel]["count"] = 1025
    report = _preview(api_client, payload)
    assert not report["stop_required"], report
    budget = report["mode_review"]["fixed_session_budget"]
    assert budget["water_target_liters"] == pytest.approx(980)
    assert budget["water_remaining_liters"] == pytest.approx(880)
    assert budget["remaining_ratios_l_per_m3"] == pytest.approx({"A": 5 / 0.88, "B": 5 / 0.88})
    assert budget["remaining_duration_h"] == pytest.approx(880 / 980)
    assert report["mode_review"]["effective_flow_targets_l_per_h"] == pytest.approx(
        {"A": 5 * 980 / 880, "B": 5 * 980 / 880}
    )
    assert not budget["all_channels_reached"]
    assert budget["local_counter_stop_required"]
    assert not budget["automatic_restart_allowed"]


def test_c12_fixed_remaining_budget_uses_residual_capacity_not_nominal_flow(api_client):
    payload = _payload(api_client)
    settings = payload["session_preview"]
    for channel in ("A", "B"):
        settings["pumps"][channel]["max_flow_l_per_h"] = 8
        settings["profile"]["pumps"][channel]["max_flow_l_per_h"] = 8
        settings["samples"][channel]["counter"]["count"] = 1050
        settings["previous_counters"][channel]["count"] = 1025
    settings["profile"]["simultaneous_max_flow_l_per_h"] = 15
    descriptor = api_client.post("/stock-solutions/equipment-profile/validate", json=settings["profile"])
    assert descriptor.status_code == 200, descriptor.text
    settings["profile_fingerprint"] = descriptor.json()["fingerprint"]

    nominal = _preview(api_client, payload)
    assert nominal["stop_required"]
    assert "target_requires_equipment_or_preparation_review" in nominal["stop_reasons"]
    settings["mode_settings"] = {"mode": "fixed_session"}
    residual = _preview(api_client, payload)
    assert not residual["stop_required"], residual
    assert residual["targets"]["status"] == "review_required"
    assert residual["mode_review"]["fixed_session_budget"]["nominal_flow_review_only"]
    assert residual["mode_review"]["effective_flow_targets_l_per_h"] == pytest.approx(
        {"A": 5 * 980 / 880, "B": 5 * 980 / 880}
    )
    for channel in ("A", "B"):
        settings["samples"][channel]["counter"]["count"] = 1025
        settings["previous_counters"][channel]["count"] = 1010
    settings["samples"]["main"]["counter"]["count"] = 3000
    outside = _preview(api_client, payload)
    assert outside["stop_required"]
    assert "fixed_remaining_budget_outside_declared_capacity" in outside["stop_reasons"]
    assert not outside["mode_review"]["effective_flow_targets_l_per_h"]
    settings["pumps"]["A"]["operating_pressure_bar"] = 3
    pressure = _preview(api_client, payload)
    assert "target_requires_equipment_or_preparation_review" in pressure["stop_reasons"]


def test_c12_fixed_residual_can_use_disjoint_nominal_pump_ranges(api_client):
    payload = _payload(api_client)
    settings = payload["session_preview"]
    limits = {"A": (1, 8), "B": (12, 20)}
    for channel, (minimum, maximum) in limits.items():
        settings["profile"]["pumps"][channel] = {
            **settings["profile"]["pumps"][channel],
            "min_flow_l_per_h": minimum,
            "max_flow_l_per_h": maximum,
        }
        settings["pumps"][channel].update(min_flow_l_per_h=minimum, max_flow_l_per_h=maximum)
        settings["previous_counters"][channel]["count"] = 1000
    settings["samples"]["main"]["counter"]["count"] = 5900
    settings["samples"]["A"]["counter"]["count"] = 1075
    settings["samples"]["B"]["counter"]["count"] = 1025
    settings["samples"]["A"]["raw"] = 0.005
    settings["samples"]["B"]["raw"] = 0.015
    settings["profile"]["simultaneous_max_flow_l_per_h"] = 25
    descriptor = api_client.post("/stock-solutions/equipment-profile/validate", json=settings["profile"])
    assert descriptor.status_code == 200, descriptor.text
    settings["profile_fingerprint"] = descriptor.json()["fingerprint"]
    proportional = _preview(api_client, payload)
    assert proportional["stop_required"]
    assert proportional["targets"] is None
    assert "no_common_calibrated_flow_range" in proportional["diagnostic_targets"]["findings"]
    settings["mode_settings"] = {"mode": "fixed_session"}
    residual = _preview(api_client, payload)
    assert not residual["stop_required"], residual
    assert residual["targets"]["status"] == "review_required"
    assert residual["mode_review"]["effective_flow_targets_l_per_h"] == pytest.approx({"A": 5, "B": 15})
    settings["profile"]["simultaneous_max_flow_l_per_h"] = None
    descriptor = api_client.post("/stock-solutions/equipment-profile/validate", json=settings["profile"])
    assert descriptor.status_code == 200, descriptor.text
    settings["profile_fingerprint"] = descriptor.json()["fingerprint"]
    missing = _preview(api_client, payload)
    assert missing["stop_required"]
    assert missing["targets"] is None
    assert "simultaneous_capacity_not_declared" in missing["diagnostic_targets"]["findings"]


def test_c12_twelve_independent_channels_track_actual_carrier_flow(api_client):
    payload = _payload(api_client)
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
    channels = "ABCDEFGHIJKL"
    factors = {channel: 100 + 10 * index for index, channel in enumerate(channels)}
    payload["recipe"]["fertilizers"] = [{"name": name, "grams": 0.1} for name in names]
    payload["settings"] = {
        "mode": "multi",
        "tanks": {channel: {"liters": 1000, "factor": factor} for channel, factor in factors.items()},
        "assignments": dict(zip(names, channels, strict=True)),
    }
    settings = payload["session_preview"]
    profile = settings["profile"]
    point = profile["pumps"]["A"]
    meter = profile["flowmeters"]["main"]
    profile["pumps"] = {channel: dict(point) for channel in channels}
    profile["flowmeters"] = {channel: dict(meter) for channel in ("main", *channels)}
    profile["simultaneous_max_flow_l_per_h"] = 200
    settings["pumps"] = {
        channel: {**point, "operating_pressure_bar": 2, "available_liters": 50} for channel in channels
    }
    descriptor = api_client.post("/stock-solutions/equipment-profile/validate", json=profile)
    assert descriptor.status_code == 200, descriptor.text
    settings["profile_fingerprint"] = descriptor.json()["fingerprint"]
    carrier_fraction = 1 - sum(1 / factor for factor in factors.values())
    settings["counter_baselines"] = {}
    settings["previous_counters"] = {}
    nominal = {"main": carrier_fraction, **{channel: 1 / factor for channel, factor in factors.items()}}
    for scale in (1, 2):
        settings["samples"] = {
            channel: {"sampled_at_s": 100, "quality": "good", "raw_unit": "register", "raw": value * scale}
            for channel, value in nominal.items()
        }
        report = _preview(api_client, payload)
        assert not report["stop_required"], report
        assert report["targets"]["final_flow_l_per_h"] == pytest.approx(1000 * scale)
        expected = {channel: 1000 * scale / factor for channel, factor in factors.items()}
        assert report["mode_review"]["effective_flow_targets_l_per_h"] == pytest.approx(expected)
        contract = report["proportional_contract"]["channels"]
        assert set(contract) == set(channels)
        for channel, factor in factors.items():
            assert contract[channel]["target_l_per_m3_main"] == pytest.approx(1000 / factor / carrier_fraction)
        assert all(row["status"] == "within_tolerance" for row in report["comparisons"])
    settings["samples"]["main"]["raw"] = 0
    stopped = _preview(api_client, payload)
    assert "insufficient_main_flow" in stopped["stop_reasons"]
    assert stopped["proportional_contract"] is None
    assert not stopped["mode_review"]["pump_setpoints"]


def test_c12_direct_transfer_fixed_budget_and_counter_agreement(api_client):
    payload = _payload(api_client)
    payload["settings"] = {"mode": "direct"}
    settings = payload["session_preview"]
    settings["main_flow_basis"] = "final"
    point = {"min_flow_l_per_h": 0, "max_flow_l_per_h": 1000, "calibrated_pressure_bar": 2}
    settings["profile"]["pumps"] = {"direct": point}
    settings["profile"]["flowmeters"] = {
        "main": settings["profile"]["flowmeters"]["main"],
        "direct": settings["profile"]["flowmeters"]["A"],
    }
    settings["pumps"] = {"direct": {**point, "operating_pressure_bar": 2, "available_liters": 1000}}
    for field in ("samples", "counter_baselines", "previous_counters"):
        settings[field] = {"main": settings[field]["main"], "direct": deepcopy(settings[field]["main"])}
    settings["samples"]["main"]["raw"] = 0.5
    settings["samples"]["direct"]["raw"] = 0.5
    descriptor = api_client.post("/stock-solutions/equipment-profile/validate", json=settings["profile"])
    assert descriptor.status_code == 200, descriptor.text
    settings["profile_fingerprint"] = descriptor.json()["fingerprint"]
    settings["profile"]["simultaneous_max_flow_l_per_h"] = None
    descriptor = api_client.post("/stock-solutions/equipment-profile/validate", json=settings["profile"])
    assert descriptor.status_code == 200, descriptor.text
    settings["profile_fingerprint"] = descriptor.json()["fingerprint"]
    proportional = _preview(api_client, payload)
    assert not proportional["stop_required"], proportional
    assert proportional["targets"]["final_flow_l_per_h"] == pytest.approx(500)
    assert proportional["proportional_contract"]["channels"]["direct"]["target_l_per_m3_main"] == 1000
    settings["mode_settings"] = {"mode": "fixed_session"}
    fixed = _preview(api_client, payload)
    assert not fixed["stop_required"], fixed
    assert fixed["mode_review"]["fixed_session_budget"]["water_remaining_liters"] == pytest.approx(900)
    assert fixed["mode_review"]["effective_flow_targets_l_per_h"] == pytest.approx({"direct": 500})
    settings["samples"]["direct"]["counter"]["count"] = 11000
    mismatch = _preview(api_client, payload)
    assert mismatch["stop_required"]
    assert "direct_session_counter_mismatch" in mismatch["stop_reasons"]
    assert mismatch["mode_review"]["fixed_session_budget"]["delivery_status"] == "direct_counter_mismatch"
    settings["samples"]["main"]["counter"]["count"] = 11000
    completed = _preview(api_client, payload)
    assert completed["stop_required"]
    assert completed["mode_review"]["fixed_session_budget"]["delivery_status"] == "fertilizer_delivery_complete"
    settings["main_flow_basis"] = "carrier"
    assert "wrong_main_flow_basis" in _preview(api_client, payload)["stop_reasons"]


def test_c13_channel_coherence_and_feedback_duration(api_client):
    payload = _trace_payload(api_client)
    trace = payload["session_trace"]
    initial = trace["initial"]
    initial["max_channel_skew_s"] = 0.2
    trace["steps"] = [_trace_step(initial, 102), _trace_step(initial, 103)]
    result = _trace_result(api_client, payload)
    feedback = result["history"][-1]["report"]["feedback"]
    assert feedback["consecutive_within_tolerance_samples"] == 3
    assert feedback["observed_within_tolerance_duration_s"] == pytest.approx(2)
    trace["steps"][1]["samples"]["A"]["sampled_at_s"] = 102.5
    result = _trace_result(api_client, payload)
    report = result["history"][-1]["report"]
    assert "channel_sample_skew_exceeds_declared_limit" in report["stop_reasons"]
    assert report["feedback"]["consecutive_within_tolerance_samples"] == 0


def test_c14_temperature_limit_and_latched_stop(api_client):
    payload = _trace_payload(api_client)
    trace = payload["session_trace"]
    initial = trace["initial"]
    initial["mode_settings"] = {
        "temperature_limit": {"minimum": 5, "maximum": 35},
        "temperature_reading": {"sampled_at_s": 100, "quality": "good", "value": 25, "unit": "°C"},
    }
    bad = _trace_step(initial, 102)
    bad["mode_readings"] = deepcopy(initial["mode_settings"])
    bad["mode_readings"]["temperature_reading"].update(sampled_at_s=102, value=40)
    recovered = _trace_step(initial, 103)
    recovered["mode_readings"] = deepcopy(initial["mode_settings"])
    recovered["mode_readings"]["temperature_reading"]["sampled_at_s"] = 103
    trace["steps"] = [bad, recovered]
    result = _trace_result(api_client, payload)
    first, second = (row["report"] for row in result["history"][1:])
    assert "temperature:invalid_or_outside_limits" in first["stop_reasons"]
    assert "previous_stop_latched" in second["stop_reasons"]
    assert first["safety_review"]["host_observation_stop_required"]
    assert not first["safety_review"]["hardware_stop_verified"]
    assert not second["mode_review"]["pump_setpoints"]
    assert not result["automatic_restart_allowed"]


@pytest.mark.parametrize("acknowledge", [False, True])
def test_c12_trace_ack_deadline_is_exclusive(api_client, acknowledge):
    payload = _trace_payload(api_client, curves=True)
    trace = payload["session_trace"]
    proposal = _trace_result(api_client, payload)["pending_proposal"]
    step = _trace_step(trace["initial"], 103)
    if acknowledge:
        step["acknowledgement"] = {
            "sequence": proposal["sequence"],
            "fingerprint": proposal["fingerprint"],
            "status": "accepted",
            "acknowledged_at_s": 102.9,
        }
    trace["steps"] = [step]
    result = _trace_result(api_client, payload)
    assert result["stop_latched"]
    assert result["pending_proposal"] is None
    expected = "acknowledgement_mismatch_or_expired" if acknowledge else "acknowledgement_timeout"
    assert expected in result["history"][1]["report"]["stop_reasons"]


def test_trace_ack_received_after_deadline_with_earlier_plc_timestamp(api_client):
    payload = _trace_payload(api_client, curves=True)
    trace = payload["session_trace"]
    proposal = _trace_result(api_client, payload)["pending_proposal"]
    step = _trace_step(trace["initial"], 104)
    step["acknowledgement"] = {
        "sequence": proposal["sequence"],
        "fingerprint": proposal["fingerprint"],
        "status": "accepted",
        "acknowledged_at_s": 102,
    }
    trace["steps"] = [step]
    report = _trace_result(api_client, payload)
    assert report["stop_latched"]
    assert report["pending_proposal"] is None
    assert "acknowledgement_mismatch_or_expired" in report["history"][1]["report"]["stop_reasons"]


def test_trace_session_watchdog_precedes_trace_gap(api_client):
    payload = _trace_payload(api_client)
    trace = payload["session_trace"]
    initial = trace["initial"]
    initial["max_observation_gap_s"] = 1
    trace["steps"] = [_trace_step(initial, 103), _trace_step(initial, 104)]
    history = _trace_result(api_client, payload)["history"]
    assert "trace_watchdog_or_time_order" in history[1]["report"]["stop_reasons"]
    assert "previous_stop_latched" in history[2]["report"]["stop_reasons"]
    for entry in history[1:]:
        report = entry["report"]
        for channel, meter in report["meters"].items():
            assert meter["counter_status"] == "trace_observation_context_invalid"
            assert meter["counter_volume_m3"] is None and meter["session_volume_m3"] is None
            assert report["feedback"]["session_volumes"][channel]["volume_m3"] is None


@pytest.mark.parametrize("deviation", [False, True])
def test_c13_feedback_duration_does_not_count_processing_delay(api_client, deviation):
    payload = _trace_payload(api_client)
    trace = payload["session_trace"]
    initial = trace["initial"]
    if deviation:
        initial["samples"]["A"]["raw"] = 0.005
    step = _trace_step(initial, 103)
    for sample in step["samples"].values():
        sample["sampled_at_s"] = 101.5
    trace["steps"] = [step]
    report = _trace_result(api_client, payload)["history"][1]["report"]
    assert not report["stop_required"], report
    feedback = report["feedback"]
    if deviation:
        assert feedback["channels"]["A"]["consecutive_deviation_samples"] == 2
        assert feedback["channels"]["A"]["observed_deviation_duration_s"] == pytest.approx(1.5)
    else:
        assert feedback["consecutive_within_tolerance_samples"] == 2
        assert feedback["observed_within_tolerance_duration_s"] == pytest.approx(1.5)


def test_c13_feedback_recovery_does_not_label_valid_sample_as_deviation(api_client):
    payload = _trace_payload(api_client)
    trace = payload["session_trace"]
    initial = trace["initial"]
    initial["samples"]["A"]["raw"] = 0.005
    recovered = _trace_step(initial, 102)
    recovered["samples"]["A"]["raw"] = 0.01
    trace["steps"] = [recovered, _trace_step(initial, 103)]
    trace["steps"][1]["samples"]["A"]["raw"] = 0.01
    history = _trace_result(api_client, payload)["history"]
    first = history[1]["report"]["feedback"]
    assert first["status"] == "within_tolerance"
    assert first["stability"] == "not_established_from_single_sample"
    assert first["consecutive_within_tolerance_samples"] == 1
    assert first["observed_within_tolerance_duration_s"] == 0
    second = history[2]["report"]["feedback"]
    assert second["stability"] == "two_consecutive_samples_within_tolerance"
    assert second["consecutive_within_tolerance_samples"] == 2
    assert second["observed_within_tolerance_duration_s"] == pytest.approx(1)


def test_feedback_history_restarts_after_gap_in_measurements(api_client):
    payload = _trace_payload(api_client)
    trace = payload["session_trace"]
    initial = trace["initial"]
    trace["max_step_gap_s"] = 1
    trace["steps"] = [_trace_step(initial, 102)]
    report = _trace_result(api_client, payload)["history"][1]["report"]
    assert not report["stop_required"]
    assert report["feedback"]["consecutive_within_tolerance_samples"] == 1
    assert report["feedback"]["observed_within_tolerance_duration_s"] == 0


def test_fixed_session_completed_channel_leaves_other_channel_active(api_client):
    payload = _payload(api_client)
    settings = payload["session_preview"]
    settings["mode_settings"] = {"mode": "fixed_session"}
    for channel, count in (("A", 1100), ("B", 1050)):
        settings["samples"][channel]["counter"]["count"] = count
        settings["previous_counters"][channel]["count"] = 1025
    settings["samples"]["A"]["raw"] = 0
    report = _preview(api_client, payload)
    assert not report["stop_required"], report
    mode = report["mode_review"]
    assert mode["fixed_session_budget"]["delivery_status"] == "in_progress"
    assert mode["fixed_session_budget"]["completed_channels"] == ["A"]
    assert mode["effective_flow_targets_l_per_h"] == pytest.approx({"A": 0, "B": 5 * 980 / 880})
    assert "A" not in mode["pump_setpoints"]
    settings["samples"]["A"]["raw"] = 0.001
    assert "A:flow_after_fixed_target" in _preview(api_client, payload)["stop_reasons"]


def test_unplanned_channel_must_be_verified_idle(api_client):
    payload = _payload(api_client)
    settings = payload["session_preview"]
    settings["profile"]["flowmeters"]["C"] = deepcopy(settings["profile"]["flowmeters"]["A"])
    descriptor = api_client.post("/stock-solutions/equipment-profile/validate", json=settings["profile"])
    assert descriptor.status_code == 200, descriptor.text
    settings["profile_fingerprint"] = descriptor.json()["fingerprint"]
    missing = _preview(api_client, payload)
    assert "C:unplanned_channel_flow_unverified_or_nonzero" in missing["stop_reasons"]
    assert missing["targets"] is None
    settings["samples"]["C"] = deepcopy(settings["samples"]["A"])
    result = _preview(api_client, payload)
    assert "C:unplanned_channel_flow_unverified_or_nonzero" in result["stop_reasons"]
    settings["samples"]["C"]["raw"] = 0
    # This original flow-only scenario does not declare a counter baseline for C.
    del settings["samples"]["C"]["counter"]
    assert not _preview(api_client, payload)["stop_required"]
    settings["max_channel_skew_s"] = 0.2
    settings["samples"]["C"]["sampled_at_s"] = 99.5
    incoherent = _preview(api_client, payload)
    assert "channel_sample_skew_exceeds_declared_limit" in incoherent["stop_reasons"]
    assert incoherent["targets"] is None
    settings["samples"]["C"]["sampled_at_s"] = 100
    assert not _preview(api_client, payload)["stop_required"]
    settings["samples"]["C"]["sampled_at_s"] = 98
    stale = _preview(api_client, payload)
    assert "C:unplanned_channel_flow_unverified_or_nonzero" in stale["stop_reasons"]
    assert stale["targets"] is None


def test_fixed_session_distinguishes_completed_doses_from_water_exhaustion(api_client):
    payload = _payload(api_client)
    settings = payload["session_preview"]
    settings["mode_settings"] = {"mode": "fixed_session"}
    for channel in ("A", "B"):
        settings["samples"][channel].update(raw=0, counter={"epoch": "run-1", "count": 1100})
        settings["previous_counters"][channel]["count"] = 1000
    report = _preview(api_client, payload)
    assert report["stop_required"]
    assert report["mode_review"]["fixed_session_budget"]["delivery_status"] == "fertilizer_delivery_complete"
    settings["samples"]["B"]["counter"]["count"] = 1050
    settings["samples"]["main"]["counter"]["count"] = 10800
    report = _preview(api_client, payload)
    assert report["stop_required"]
    assert (
        report["mode_review"]["fixed_session_budget"]["delivery_status"] == "water_finished_with_unmet_channel_target"
    )


def test_channel_deviation_history_and_remaining_inventory(api_client):
    payload = _trace_payload(api_client)
    trace = payload["session_trace"]
    initial = trace["initial"]
    for channel in ("A", "B"):
        initial["pumps"][channel]["available_liters"] = 200
    initial["samples"]["A"]["raw"] = 0.005
    trace["steps"] = [_trace_step(initial, 102), _trace_step(initial, 103)]
    trace["steps"][-1]["samples"]["A"]["raw"] = 0.02
    history = _trace_result(api_client, payload)["history"]
    first, second, third = (row["report"]["feedback"] for row in history)
    assert first["channels"]["A"]["consecutive_deviation_samples"] == 1
    assert second["channels"]["A"]["consecutive_deviation_samples"] == 2
    assert second["channels"]["A"]["observed_deviation_duration_s"] == pytest.approx(2)
    assert third["channels"]["A"]["consecutive_deviation_samples"] == 1
    assert third["channels"]["A"]["observed_deviation_duration_s"] == 0
    assert third["channels"]["B"]["consecutive_deviation_samples"] == 0
    assert second["session_volumes"]["A"]["remaining_inventory_liters"] == pytest.approx(90)
    assert third["session_volumes"]["A"]["remaining_inventory_liters"] == pytest.approx(80)


def test_trace_latches_changed_pressure_at_same_sample_time(api_client):
    payload = _trace_payload(api_client)
    trace = payload["session_trace"]
    initial = trace["initial"]
    initial["mode_settings"] = {"pressure_reading": {"sampled_at_s": 101, "quality": "good", "unit": "bar", "value": 2}}
    step = _trace_step(initial, 102)
    step["mode_readings"] = deepcopy(initial["mode_settings"])
    step["mode_readings"]["pressure_reading"]["value"] = 2.1
    trace["steps"] = [step, _trace_step(initial, 103)]
    history = _trace_result(api_client, payload)["history"]
    assert "pressure:trace_sample_changed_at_same_time" in history[1]["report"]["stop_reasons"]
    assert "previous_stop_latched" in history[2]["report"]["stop_reasons"]
    assert history[2]["proposal"] is None


def test_c13_1_flow_response_tracks_carrier_not_previous_target(api_client):
    payload = _payload(api_client)
    settings = payload["session_preview"]
    baseline = _preview(api_client, payload)
    settings["samples"]["main"]["raw"] = 0.49
    settings["samples"]["A"]["raw"] = 0.005
    settings["samples"]["B"]["raw"] = 0.005
    changed = _preview(api_client, payload)
    assert changed["feedback"]["status"] == "within_tolerance"
    assert changed["proportional_contract"]["control_location"] == "local_plc_required"
    assert changed["mode_review"]["effective_flow_targets_l_per_h"] == pytest.approx({"A": 5, "B": 5})
    assert changed["feedback"]["preparation_fingerprint"] == baseline["feedback"]["preparation_fingerprint"]
    settings["samples"]["main"]["raw"] = 0
    stopped = _preview(api_client, payload)
    assert stopped["proportional_contract"] is None
    assert stopped["feedback"]["status"] == "unavailable"


def test_c13_2_deviation_and_independent_sample_recovery(api_client):
    payload = _trace_payload(api_client)
    trace = payload["session_trace"]
    initial = trace["initial"]
    initial["samples"]["A"]["raw"] = 0.008
    initial["samples"]["B"]["raw"] = 0.012
    recovered = _trace_step(initial, 102)
    recovered["samples"]["A"]["raw"] = 0.01
    recovered["samples"]["B"]["raw"] = 0.01
    trace["steps"] = [recovered, _trace_step(initial, 103)]
    trace["steps"][1]["samples"]["A"]["raw"] = 0.01
    trace["steps"][1]["samples"]["B"]["raw"] = 0.01
    feedback = [row["report"]["feedback"] for row in _trace_result(api_client, payload)["history"]]
    assert feedback[0]["channels"]["A"]["status"] == "under_injection"
    assert feedback[0]["channels"]["B"]["status"] == "over_injection"
    assert feedback[1]["consecutive_within_tolerance_samples"] == 1
    assert feedback[2]["consecutive_within_tolerance_samples"] == 2


def test_c13_3_invalid_context_never_labels_volume_as_verified(api_client):
    payload = _payload(api_client)
    payload["session_preview"]["communication_ok"] = False
    report = _preview(api_client, payload)
    for row in report["feedback"]["session_volumes"].values():
        assert row["volume_m3"] is None
        assert row["counter_status"] == "observation_context_invalid"
    payload = _trace_payload(api_client)
    trace = payload["session_trace"]
    step = _trace_step(trace["initial"], 102)
    step["samples"]["A"]["sampled_at_s"] = 100
    trace["steps"] = [step, _trace_step(trace["initial"], 103)]
    history = _trace_result(api_client, payload)["history"]
    for index in (1, 2):
        report = history[index]["report"]
        assert report["stop_required"]
        assert report["feedback"]["session_volumes"]["A"]["volume_m3"] is None
        assert report["feedback"]["session_volumes"]["A"]["counter_status"] == "trace_observation_context_invalid"
        assert report["session_material_amounts"]["A"]["materials"] == []
        assert report["meters"]["A"]["counter_status"] == "trace_observation_context_invalid"
        assert report["meters"]["A"]["session_volume_m3"] is None
        assert report["meters"]["A"]["counter_volume_m3"] is None
        assert report["feedback"]["session_volumes"]["B"]["volume_m3"] == pytest.approx(0.1 + index * 0.01)
        assert report["meters"]["B"]["session_volume_m3"] == pytest.approx(0.1 + index * 0.01)


@pytest.mark.parametrize("initial_loss", [False, True])
def test_c13_c14_communication_loss_invalidates_trace_volume_until_new_session(api_client, initial_loss):
    payload = _trace_payload(api_client)
    trace = payload["session_trace"]
    initial = trace["initial"]
    initial["communication_ok"] = not initial_loss
    failed = _trace_step(initial, 102)
    failed["communication_ok"] = False
    trace["steps"] = [failed, _trace_step(initial, 103)]
    result = _trace_result(api_client, payload)
    assert result["stop_latched"]
    assert result["pending_proposal"] is None
    assert not result["automatic_restart_allowed"]
    for entry in result["history"][0 if initial_loss else 1 :]:
        report = entry["report"]
        assert report["stop_required"]
        assert report["targets"] is None
        for channel, volume in report["feedback"]["session_volumes"].items():
            assert volume["volume_m3"] is None
            assert volume["counter_status"] == "trace_observation_context_invalid"
            assert report["meters"][channel]["session_volume_m3"] is None
            assert report["meters"][channel]["counter_volume_m3"] is None
        for material in report["session_material_amounts"].values():
            assert not material["materials"]


def test_c13_4_independent_recipe_ratios_preserved(api_client):
    payload = _payload(api_client)
    payload["settings"]["tanks"]["B"]["factor"] = 200
    settings = payload["session_preview"]
    settings["samples"]["main"]["raw"] = 0.985
    settings["samples"]["A"]["raw"] = 0.01
    settings["samples"]["B"]["raw"] = 0.005
    first = _preview(api_client, payload)
    assert not first["stop_required"], first
    assert first["feedback"]["channels"]["A"]["target_l_per_h"] == pytest.approx(10)
    assert first["feedback"]["channels"]["B"]["target_l_per_h"] == pytest.approx(5)
    for sample in settings["samples"].values():
        sample["raw"] *= 2
    second = _preview(api_client, payload)
    assert second["feedback"]["channels"]["A"]["target_l_per_h"] == pytest.approx(20)
    assert second["feedback"]["channels"]["B"]["target_l_per_h"] == pytest.approx(10)
    assert second["feedback"]["preparation_fingerprint"] == first["feedback"]["preparation_fingerprint"]


def _c13_ec_payload(api_client):
    payload = _trace_payload(api_client, curves=True)
    settings = payload.pop("session_trace")["initial"]
    payload["session_preview"] = settings
    payload["recipe"].update(osmosis_percent=100, water_mg_l={})
    _ec_counter_fixture(settings)
    settings["mode_settings"] = {
        "mode": "target_ec",
        "ec_target_mS_cm": 2,
        "ec_tolerance_mS_cm": 0.1,
        "ec_reading": {
            "sampled_at_s": 100,
            "quality": "good",
            "value": 1,
            "unit": "mS/cm",
            "temperature_basis_c": 25,
        },
        "ec_adjustment": {
            "sensitivity_mS_cm_per_multiplier": 1,
            "minimum_multiplier": 0.9,
            "maximum_multiplier": 1.1,
            "maximum_step": 0.05,
            "mixing_delay_s": 5,
            "previous_multiplier": 1,
            "last_change_at_s": 90,
        },
    }
    return payload


def test_c13_5_ec_compares_recipe_estimate_and_rejects_unknown_water_for_correction(api_client):
    payload = _c13_ec_payload(api_client)
    response = api_client.post("/stock-solutions/plan", json=payload)
    assert response.status_code == 200, response.text
    result = response.json()
    ec = result["session_preview"]["mode_review"]["ec"]
    assert ec["expected_estimate_mS_cm"] == result["final_solution"]["ec"]["ec_mS_per_cm"]["25.0"]
    assert ec["comparable"] and ec["estimate_not_measurement"]
    assert not ec["water_calculation_provisional"]
    payload["recipe"]["osmosis_percent"] = 0
    blocked = _preview(api_client, payload)
    assert "ec_water_evidence_requires_review" in blocked["stop_reasons"]
    assert blocked["mode_review"]["ec"]["review_required"]
    assert blocked["mode_review"]["ec_adjustment"] is None


def test_c13_6_mixing_delay_and_faulty_ec_cannot_produce_new_correction(api_client):
    payload = _c13_ec_payload(api_client)
    mode = payload["session_preview"]["mode_settings"]
    mode["ec_adjustment"]["last_change_at_s"] = 99
    hold = _preview(api_client, payload)
    assert not hold["stop_required"], hold["stop_reasons"]
    assert hold["mode_review"]["ec_adjustment"]["decision"] == "hold_for_mixing"
    assert not hold["mode_review"]["automatic_correction_allowed"]
    mode["ec_reading"]["quality"] = "fault"
    invalid = _preview(api_client, payload)
    assert "ec_evidence_not_comparable" in invalid["stop_reasons"]
    assert not invalid["mode_review"]["pump_setpoints"]
    assert invalid["mode_review"]["ec_adjustment"] is None


def test_c13_7_projected_total_dose_and_each_channel_inventory(api_client):
    payload = _c13_ec_payload(api_client)
    settings = payload["session_preview"]
    report = _preview(api_client, payload)
    assert not report["stop_required"], report["stop_reasons"]
    valid = report["mode_review"]["ec_adjustment"]
    assert valid["session_budget"]["A"]["projected_total_liters"] == pytest.approx(10.5)
    assert valid["session_budget"]["A"]["maximum_total_liters"] == pytest.approx(11)
    assert valid["fertilizer_ratios_preserved"]
    settings["samples"]["A"]["counter"]["count"] = 1100
    invalid = _preview(api_client, payload)
    assert "ec_adjustment_outside_approved_limits" in invalid["stop_reasons"]
    assert invalid["mode_review"]["ec_adjustment"] is None
    assert "total session dose" in invalid["mode_review"]["ec"]["correction_detail"]
    settings["samples"]["A"]["counter"]["count"] = 1000
    del settings["samples"]["B"]["counter"]
    del settings["counter_baselines"]["B"]
    del settings["previous_counters"]["B"]
    missing = _preview(api_client, payload)
    assert missing["stop_required"]
    assert missing["mode_review"]["ec_adjustment"] is None


def test_c13_integrated_feedback_preserves_recipe_and_stops_on_lost_evidence(api_client):
    payload = _c13_ec_payload(api_client)
    settings = payload["session_preview"]
    response = api_client.post("/stock-solutions/plan", json=payload)
    assert response.status_code == 200, response.text
    original = response.json()
    first = original["session_preview"]
    assert not first["stop_required"], first
    correction = first["mode_review"]["ec_adjustment"]
    assert correction["corrected_flow_l_per_h"] == pytest.approx({"A": 10.5, "B": 10.5})
    assert correction["session_budget"]["B"]["delivered_liters"] == 0
    settings["samples"]["main"]["raw"] = 1.96
    settings["samples"]["A"]["raw"] = 0.02
    settings["samples"]["B"]["raw"] = 0.02
    changed = _preview(api_client, payload)
    assert changed["mode_review"]["ec_adjustment"]["corrected_flow_l_per_h"] == pytest.approx({"A": 21, "B": 21})
    assert changed["feedback"]["preparation_fingerprint"] == first["feedback"]["preparation_fingerprint"]
    settings["samples"]["main"]["raw"] = 0
    stopped = api_client.post("/stock-solutions/plan", json=payload)
    assert stopped.status_code == 200, stopped.text
    result = stopped.json()
    assert result["final_solution"] == original["final_solution"]
    assert result["session_preview"]["stop_required"]
    assert not result["session_preview"]["mode_review"]["pump_setpoints"]
    assert not result["session_preview"]["hardware_command"]


def test_c14_1_no_carrier_flow_cancels_proposal_and_latches(api_client):
    payload = _trace_payload(api_client, curves=True)
    trace = payload["session_trace"]
    initial = trace["initial"]
    trace["steps"] = [_trace_step(initial, 102, 0), _trace_step(initial, 103)]
    result = _trace_result(api_client, payload)
    assert result["history"][0]["proposal"] is not None
    stopped, recovered = (row["report"] for row in result["history"][1:])
    assert "insufficient_main_flow" in stopped["stop_reasons"]
    assert stopped["proportional_contract"] is None
    assert stopped["mode_review"]["pump_setpoints"] == {}
    assert "previous_stop_latched" in recovered["stop_reasons"]
    assert result["pending_proposal"] is None
    assert result["stop_latched"]
    assert not stopped["safety_review"]["hardware_stop_verified"]
    assert not stopped["safety_review"]["independent_plc_safety_verified"]


@pytest.mark.parametrize(
    "failure,reason",
    [
        ("fault", "A:invalid_sample_quality_or_unit"),
        ("missing", "A:missing_meter_or_sample"),
        ("communication", "communication_lost"),
        ("watchdog", "trace_watchdog_or_time_order"),
        ("emergency", "simulated_emergency_stop"),
    ],
)
def test_c14_2_faults_cancel_proposals_and_prevent_restart(api_client, failure, reason):
    payload = _trace_payload(api_client, curves=True)
    trace = payload["session_trace"]
    initial = trace["initial"]
    stamp = 106 if failure == "watchdog" else 102
    failed = _trace_step(initial, stamp)
    if failure == "fault":
        failed["samples"]["A"]["quality"] = "fault"
    elif failure == "missing":
        del failed["samples"]["A"]
    elif failure == "communication":
        failed["communication_ok"] = False
    elif failure == "emergency":
        failed["emergency_stop"] = True
    trace["steps"] = [failed, _trace_step(initial, stamp + 1)]
    result = _trace_result(api_client, payload)
    stopped, recovered = (row["report"] for row in result["history"][1:])
    assert reason in stopped["stop_reasons"]
    assert stopped["safety_review"]["host_observation_stop_required"]
    assert not stopped["mode_review"]["pump_setpoints"]
    assert "previous_stop_latched" in recovered["stop_reasons"]
    assert recovered["targets"] is None
    assert result["pending_proposal"] is None
    assert not result["automatic_restart_allowed"]


@pytest.mark.parametrize(
    "name,unit,minimum,maximum,value",
    [("pressure", "bar", 1, 3, 2), ("level", "L", 5, 50, 20), ("ph", "pH", 5, 7, 6), ("temperature", "°C", 5, 35, 25)],
)
def test_c14_3_declared_interlock_requires_coherent_valid_evidence(api_client, name, unit, minimum, maximum, value):
    payload = _payload(api_client)
    settings = payload["session_preview"]
    settings["max_channel_skew_s"] = 0.2
    reading = {"sampled_at_s": 100, "quality": "good", "value": value, "unit": unit}
    settings["mode_settings"] = {
        name + "_limit": {"minimum": minimum, "maximum": maximum},
        name + "_reading": reading,
    }
    valid = _preview(api_client, payload)
    assert not valid["stop_required"], valid["stop_reasons"]
    reading["sampled_at_s"] = 99.5
    incoherent = _preview(api_client, payload)
    assert f"{name}:sample_skew_exceeds_declared_limit" in incoherent["stop_reasons"]
    assert incoherent["targets"] is None
    reading.update(sampled_at_s=100, value=maximum + 1)
    outside = _preview(api_client, payload)
    assert f"{name}:invalid_or_outside_limits" in outside["stop_reasons"]
    del settings["mode_settings"][name + "_reading"]
    missing = _preview(api_client, payload)
    assert f"{name}:invalid_or_outside_limits" in missing["stop_reasons"]


def test_c14_integrated_stop_does_not_change_recipe_or_rearm(api_client):
    payload = _trace_payload(api_client, curves=True)
    trace = payload["session_trace"]
    initial = trace["initial"]
    initial["mode_settings"] = {
        "level_limit": {"minimum": 5, "maximum": 50},
        "level_reading": {"sampled_at_s": 100, "quality": "good", "unit": "L", "value": 20},
    }
    first = api_client.post("/stock-solutions/plan", json=payload)
    assert first.status_code == 200, first.text
    baseline = first.json()
    failed = _trace_step(initial, 102, 0)
    failed["mode_readings"] = deepcopy(initial["mode_settings"])
    failed["mode_readings"]["level_reading"].update(sampled_at_s=102, value=0)
    recovered = _trace_step(initial, 103)
    recovered["mode_readings"] = deepcopy(initial["mode_settings"])
    recovered["mode_readings"]["level_reading"]["sampled_at_s"] = 103
    trace["steps"] = [failed, recovered]
    response = api_client.post("/stock-solutions/plan", json=payload)
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["final_solution"] == baseline["final_solution"]
    history = result["session_trace"]["history"]
    assert {"insufficient_main_flow", "level:invalid_or_outside_limits"} <= set(history[1]["report"]["stop_reasons"])
    assert history[2]["report"]["stop_latched_preview"]
    assert all(row["proposal"] is None for row in history[1:])
    assert not result["session_trace"]["hardware_command"]


@pytest.mark.parametrize("mode", ["proportional", "hybrid", "target_ec"])
def test_c14_inventory_exhaustion_removes_active_targets(api_client, mode):
    payload = _payload(api_client)
    settings = payload["session_preview"]
    settings["pumps"]["A"]["available_liters"] = 100
    settings["mode_settings"] = {"mode": mode}
    report = _preview(api_client, payload)
    assert "A:session_inventory_exhausted" in report["stop_reasons"]
    assert report["stop_required"]
    assert report["targets"] is None
    assert report["diagnostic_targets"] is not None
    assert report["comparisons"] == []
    assert report["mode_review"]["pump_setpoints"] == {}
    assert report["mode_review"]["ec_adjustment"] is None
    assert report["feedback"]["session_volumes"]["A"]["remaining_inventory_liters"] == 0


def test_c14_idle_channel_counter_must_not_show_delivery(api_client):
    payload = _payload(api_client)
    settings = payload["session_preview"]
    settings["profile"]["flowmeters"]["C"] = deepcopy(settings["profile"]["flowmeters"]["A"])
    descriptor = api_client.post("/stock-solutions/equipment-profile/validate", json=settings["profile"])
    assert descriptor.status_code == 200, descriptor.text
    settings["profile_fingerprint"] = descriptor.json()["fingerprint"]
    settings["samples"]["C"] = deepcopy(settings["samples"]["A"])
    settings["samples"]["C"].update(raw=0, counter={"epoch": "run-1", "count": 1000})
    settings["counter_baselines"]["C"] = {"epoch": "run-1", "count": 1000}
    settings["previous_counters"]["C"] = {"epoch": "run-1", "count": 1000}
    assert not _preview(api_client, payload)["stop_required"]
    settings["samples"]["C"]["counter"]["count"] = 1001
    assert "C:unplanned_channel_delivery_detected" in _preview(api_client, payload)["stop_reasons"]
    settings["samples"]["C"]["counter"]["epoch"] = "reset"
    assert "C:unplanned_channel_counter_invalid" in _preview(api_client, payload)["stop_reasons"]


def test_c14_counter_time_coherence_is_separate_from_flow_time(api_client):
    payload = _payload(api_client)
    settings = payload["session_preview"]
    settings["max_channel_skew_s"] = 0.2
    settings["samples"]["A"]["counter"].update(sampled_at_s=100, quality="good", sequence=2, event="normal")
    assert not _preview(api_client, payload)["stop_required"]
    settings["samples"]["A"]["counter"]["sampled_at_s"] = 99.5
    report = _preview(api_client, payload)
    assert "counter_sample_skew_exceeds_declared_limit" in report["stop_reasons"]
    assert report["targets"] is None
    assert report["meters"]["A"]["counter_status"] == "calculated_from_counter"


@pytest.mark.parametrize("mode", ["proportional", "fixed_session", "target_ec", "hybrid"])
def test_c16_dual_ec_is_required_in_every_industrial_mode(api_client, mode):
    payload = _payload(api_client)
    settings = payload["session_preview"]
    settings["max_channel_skew_s"] = 0.2
    inlet = {
        "sampled_at_s": 100,
        "quality": "good",
        "value": 0.5,
        "unit": "mS/cm",
        "temperature_basis_c": 25,
    }
    settings["mode_settings"] = {
        "mode": mode,
        "require_dual_ec": True,
        "ec_target_mS_cm": 2,
        "ec_tolerance_mS_cm": 10,
        "ec_inlet_limit": {"minimum": 0, "maximum": 2},
        "ec_outlet_limit": {"minimum": 0, "maximum": 5},
        "ec_reading": {**inlet, "value": 2},
        "ec_inlet_reading": inlet,
    }
    valid = _preview(api_client, payload)
    assert valid["mode_review"]["dual_ec"]["difference_mS_cm"] == pytest.approx(1.5)
    assert not any(reason.startswith("ec_inlet:") for reason in valid["stop_reasons"])
    for defect, expected in (
        ({"quality": "fault"}, "ec_inlet:invalid_or_missing_sample"),
        ({"temperature_basis_c": 20}, "ec_inlet:invalid_or_missing_sample"),
        ({"sampled_at_s": 98}, "ec_inlet:invalid_or_missing_sample"),
        ({"value": 3}, "ec_inlet:outside_declared_limits"),
        ({"sampled_at_s": 99.5}, "ec_inlet:sample_skew_exceeds_declared_limit"),
    ):
        settings["mode_settings"]["ec_inlet_reading"] = {**inlet, **defect}
        invalid = _preview(api_client, payload)
        assert invalid["stop_required"]
        assert invalid["targets"] is None
        assert expected in invalid["stop_reasons"]
    settings["mode_settings"].pop("ec_inlet_reading")
    missing = _preview(api_client, payload)
    assert "ec_inlet:invalid_or_missing_sample" in missing["stop_reasons"]
    assert missing["targets"] is None
    settings["mode_settings"]["ec_inlet_reading"] = inlet
    settings["mode_settings"].pop("ec_reading")
    missing = _preview(api_client, payload)
    assert "ec_outlet:invalid_or_missing_sample" in missing["stop_reasons"]
    assert missing["targets"] is None


@pytest.mark.parametrize("mode", ["proportional", "fixed_session", "target_ec", "hybrid"])
def test_c16_industrial_review_cannot_bypass_dual_ec(api_client, mode):
    payload = _payload(api_client)
    original = api_client.post(
        "/stock-solutions/plan", json={k: v for k, v in payload.items() if k != "session_preview"}
    )
    assert original.status_code == 200 and original.json()["exportable"]
    settings = payload["session_preview"]
    settings["mode_settings"] = {"mode": mode, "industrial_review": True, "require_dual_ec": False}
    report = _preview(api_client, payload)
    assert report["stop_required"]
    assert report["targets"] is None
    assert "industrial_equipment_profile_required" in report["stop_reasons"]
    assert "ec_inlet:invalid_or_missing_sample" in report["stop_reasons"]
    assert "ec_outlet:invalid_or_missing_sample" in report["stop_reasons"]
    assert "ph_inlet:invalid_or_missing_sample" in report["stop_reasons"]
    assert "ph_outlet:invalid_or_missing_sample" in report["stop_reasons"]
    assert report["mode_review"]["industrial_readiness"]["status"] == "blocked"
    assert not report["mode_review"]["industrial_readiness"]["execution_authorized"]


def test_c16_contract_changes_with_recipe_mode_and_profile(api_client):
    payload = _payload(api_client)
    settings = payload["session_preview"]
    settings["mode_settings"] = {"industrial_review": True}
    first = _preview(api_client, payload)
    contract = first["mode_review"]["industrial_readiness"]["contract"]
    assert "industrial_contract_requires_confirmation" in first["stop_reasons"]
    settings["industrial_contract_fingerprint"] = contract["fingerprint"]
    confirmed = _preview(api_client, payload)
    assert confirmed["mode_review"]["industrial_readiness"]["contract_confirmed"]
    assert confirmed["stop_required"]
    settings["mode_settings"]["mode"] = "fixed_session"
    changed = _preview(api_client, payload)
    assert "industrial_contract_requires_confirmation" in changed["stop_reasons"]
    assert changed["targets"] is None
    settings["mode_settings"]["mode"] = "proportional"
    payload["recipe"]["fertilizers"][0]["grams"] += 1
    changed = _preview(api_client, payload)
    assert "industrial_contract_requires_confirmation" in changed["stop_reasons"]
    assert changed["targets"] is None


@pytest.mark.parametrize("mode", ["proportional", "fixed_session", "target_ec", "hybrid"])
def test_c16_industrial_review_reports_no_ph_command(api_client, mode):
    payload = _payload(api_client)
    settings = payload["session_preview"]
    settings["mode_settings"] = {
        "mode": mode,
        "industrial_review": True,
        "ec_reading": {"value": 2, "unit": "mS/cm", "quality": "good", "sampled_at_s": 100, "temperature_basis_c": 25},
        "ec_inlet_reading": {
            "value": 0.7,
            "unit": "mS/cm",
            "quality": "good",
            "sampled_at_s": 100,
            "temperature_basis_c": 25,
        },
        "ph_reading": {"value": 6, "unit": "pH", "quality": "good", "sampled_at_s": 100},
        "ph_inlet_reading": {"value": 7.4, "unit": "pH", "quality": "good", "sampled_at_s": 100},
    }
    result = _preview(api_client, payload)
    review = result["mode_review"]
    assert review["dual_ph"]["inlet"] == 7.4
    assert review["dual_ph"]["outlet"] == 6
    assert not review["dual_ph"]["hardware_command"]
    assert not review["industrial_readiness"]["ph_reagent_execution_authorized"]
    assert not review["industrial_readiness"]["physical_module_verified"]


def test_c16_target_ec_requires_adjustment_policy_and_monitor_modes_keep_recipe_basis(api_client):
    payload = _payload(api_client)
    settings = payload["session_preview"]
    settings["mode_settings"] = {"mode": "target_ec", "industrial_review": True}
    result = _preview(api_client, payload)
    assert "industrial_target_ec_adjustment_policy_required" in result["stop_reasons"]
    assert result["targets"] is None
    for mode, basis in (
        ("proportional", "recipe_derived_ratio_per_carrier_volume"),
        ("fixed_session", "recipe_derived_total_channel_volume"),
        ("hybrid", "recipe_delivery_with_optional_bounded_ec_correction"),
    ):
        settings["mode_settings"]["mode"] = mode
        result = _preview(api_client, payload)
        assert "industrial_target_ec_adjustment_policy_required" not in result["stop_reasons"]
        assert result["mode_review"]["industrial_readiness"]["control_basis"] == basis
        assert not result["mode_review"]["industrial_readiness"]["execution_authorized"]


@pytest.mark.parametrize(
    "mode,targets,carrier",
    [
        ("fixed_session", {"A": 5, "B": 15}, 980),
        ("proportional", {"A": 4, "B": 12}, 1000 / 1.016),
    ],
)
def test_operator_volume_targets_preserve_preparation(api_client, mode, targets, carrier):
    payload = _payload(api_client)
    payload["session_preview"]["mode_settings"] = {"mode": mode, "channel_targets": targets}
    report = _preview(api_client, payload)
    review = report["mode_review"]["operator_targets"]
    assert review["carrier_liters"] == pytest.approx(carrier)
    assert sum(review["stock_liters"].values()) + carrier == pytest.approx(1000)
    assert any(abs(value) > 0.001 for value in review["difference_from_recipe_mg_per_l"].values())
    assert [row["recipe_amount"] for row in review["materials"]] == [10, 10]


@pytest.mark.parametrize("mode", ["proportional", "fixed_session", "target_ec", "hybrid"])
def test_c16_unreconciled_acid_is_returned_to_upstream_recipe(api_client, mode):
    payload = _payload(api_client)
    payload["settings"]["carrier_temperature"] = {
        "chemistry_evidence": {"measured_ph": 7.5, "alkalinity_mg_l_as_caco3": 120}
    }
    payload["settings"]["irrigation_acid"] = {
        "chemical": "HNO3",
        "target_ph": 5.8,
        "concentration_wt_percent": 38,
        "density_g_ml": 1.2335,
    }
    payload["session_preview"]["mode_settings"] = {"mode": mode, "industrial_review": True}
    report = _preview(api_client, payload)
    handoff = report["mode_review"]["industrial_readiness"]["acid_handoff"]
    assert handoff["status"] == "requires_upstream_review"
    assert not handoff["additional_acid_dose_authorized"]
    assert "industrial_acid_requires_upstream_recipe_reconciliation" in report["stop_reasons"]
    assert report["targets"] is None


def test_c16_temperature_specific_ec_uses_shared_inventory_model(api_client):
    from horticalc.ec import compute_ec

    payload = _payload(api_client)
    mode = {"industrial_review": True}
    payload["session_preview"]["mode_settings"] = mode
    mode["temperature_reading"] = {"sampled_at_s": 100, "quality": "good", "value": 30, "unit": "°C"}
    response = api_client.post("/stock-solutions/plan", json=payload)
    assert response.status_code == 200, response.text
    plan = response.json()
    temperature = plan["session_preview"]["mode_review"]["water_temperature"]
    expected = compute_ec(plan["final_solution"]["ions_mmol_per_l"], temps_c=(30,))["ec_mS_per_cm"]["30.0"]
    assert temperature["status"] == "estimated"
    assert temperature["estimated_ec_mS_cm"] == pytest.approx(expected)
    assert temperature["measured_c"] == 30
    assert temperature["control_reference_c"] == 25
    mode["temperature_reading"]["value"] = 50
    assert _preview(api_client, payload)["mode_review"]["water_temperature"]["status"] == "outside_model_range"
    mode["temperature_reading"]["sampled_at_s"] = 90
    assert _preview(api_client, payload)["mode_review"]["water_temperature"]["status"] == "invalid_or_stale"
    del mode["temperature_reading"]
    assert _preview(api_client, payload)["mode_review"]["water_temperature"]["status"] == "not_measured"


def test_c16_accepts_reconciled_upstream_acid_inventory_without_second_dose(api_client):
    payload = _payload(api_client)
    declared = {"chemical": "HNO3", "concentration_wt_percent": 37.1, "density_g_ml": 1.22}
    settings = {
        "mode": "direct",
        "carrier_temperature": {
            "chemistry_evidence": {"measured_ph": 7.5, "alkalinity_mg_l_as_caco3": 120},
        },
        "irrigation_acid": {**declared, "target_ph": 5.8},
    }
    water = {"NO3": 0, "NH4": 0, "K": 0, "CaCO3": 120}
    added = api_client.post("/fertilizers/acid-products", json={"products": [declared]})
    assert added.status_code == 200, added.text
    name = added.json()["names"][0]
    initial = api_client.post(
        "/stock-solutions/plan",
        json={"recipe": {"liters": 1000, "fertilizers": [], "water_mg_l": water}, "settings": settings},
    )
    assert initial.status_code == 200, initial.text
    dose = initial.json()["delivery"]["irrigation_acid"]["delivered_product_ml"]
    solved = api_client.post(
        "/solve",
        json={
            "liters": 1000,
            "targets": {"N_total": 100, "K": 200},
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
    payload["recipe"] = {
        "liters": 1000,
        "fertilizers": result["fertilizers"],
        "ph_adjuster_names": [name],
        "water_mg_l": water,
    }
    payload["settings"] = plan["settings"]
    payload["session_preview"]["main_flow_basis"] = "final"
    payload["session_preview"]["mode_settings"] = {"industrial_review": True}
    report = _preview(api_client, payload)
    handoff = report["mode_review"]["industrial_readiness"]["acid_handoff"]
    assert handoff["status"] == "upstream_inventory_reconciled"
    assert handoff["adjusters"][name]["dose"] == pytest.approx(dose)
    expected = plan["final_solution"]["contribution_balance"]["elements"]["N_total"]
    assert handoff["nutrient_contribution_mg_per_l"]["N_total"] == pytest.approx(
        expected["ph_adjuster_contribution_mg_per_l"]
    )
    assert not handoff["additional_acid_dose_authorized"]
    assert "industrial_acid_requires_upstream_recipe_reconciliation" not in report["stop_reasons"]
    assert report["mode_review"]["industrial_readiness"]["contract"]["acid_handoff"] == handoff


def test_c16_distinct_inlet_and_outlet_temperature_observations(api_client):
    payload = _payload(api_client)
    payload["session_preview"]["mode_settings"] = {
        "temperature_inlet_reading": {"sampled_at_s": 100, "quality": "good", "value": 21, "unit": "°C"},
        "temperature_reading": {"sampled_at_s": 100, "quality": "good", "value": 24, "unit": "°C"},
    }
    report = _preview(api_client, payload)
    observations = report["mode_review"]["process_observations"]
    assert observations["temperature_inlet"]["value"] == 21
    assert observations["temperature"]["value"] == 24


def test_c16_acid_review_does_not_authorize_unreconciled_product(api_client):
    payload = _payload(api_client)
    payload["session_preview"]["mode_settings"] = {"acid_review": True}
    report = _preview(api_client, payload)
    acid = report["mode_review"]["acid_pump_review"]
    assert acid["status"] == "blocked"
    assert acid["planned_liters"] is None
    assert not acid["execution_authorized"]
    assert not acid["hardware_command"]
    assert "acid_requires_upstream_recipe_reconciliation" in acid["reasons"]


def test_c16_acid_capacity_no_receipt_is_non_executable(api_client):
    payload = _payload(api_client)
    payload["session_preview"]["mode_settings"] = {"acid_review": True}
    report = _preview(api_client, payload)
    capacity = report["mode_review"]["acid_pump_review"]["capacity_review"]
    assert capacity["status"] == "blocked"
    assert "acid_receipt_unavailable" in capacity["reasons"]
    assert capacity["nominal_flow_l_per_h"] is None
    assert capacity["proposal"] is None
    assert not capacity["execution_authorized"]


def test_c16_acid_capacity_uses_received_dose_and_carrier_observation(api_client):
    payload = _payload(api_client)
    session = payload.pop("session_preview")
    product = {"chemical": "HNO3", "concentration_wt_percent": 38, "density_g_ml": 1.2335}
    registered = api_client.post("/fertilizers/acid-products", json={"products": [product]})
    assert registered.status_code == 200, registered.text
    name = registered.json()["names"][0]
    payload["settings"]["carrier_temperature"] = {
        "chemistry_evidence": {"measured_ph": 7.5, "alkalinity_mg_l_as_caco3": 120}
    }
    payload["settings"]["irrigation_acid"] = {**product, "target_ph": 5.8}
    first = api_client.post("/stock-solutions/plan", json=payload)
    assert first.status_code == 200, first.text
    dose = first.json()["delivery"]["irrigation_acid"]["delivered_product_ml"]
    payload["recipe"]["fertilizers"].append({"name": name, "grams": dose})
    payload["recipe"]["ph_adjuster_names"] = [name]
    payload["settings"]["assignments"][name] = "separate"
    planned = api_client.post("/stock-solutions/plan", json=payload)
    assert planned.status_code == 200, planned.text
    receipt = planned.json()["delivery"]["acid_receipt"]
    assert receipt["status"] == "received", receipt
    profile = session["profile"]
    profile["pumps"]["C"] = dict(profile["pumps"]["A"])
    profile["flowmeters"]["main"]["meter_id"] = "carrier"
    profile["flowmeters"]["C"] = {**profile["flowmeters"]["main"], "meter_id": "acid"}
    # The fixture shares the original meter dictionary; restore independent meter identities.
    for channel in ("A", "B"):
        profile["flowmeters"][channel] = {**profile["flowmeters"][channel], "meter_id": channel}
    profile["pump_curves"] = {
        "C": {
            "unit": "Hz",
            "pressure_bar": 2,
            "points": [{"flow_l_per_h": 0, "setpoint": 0}, {"flow_l_per_h": 100, "setpoint": 50}],
        }
    }
    profile["pump_nameplates"] = {
        "C": {"model": "sim-pump", "motor_model": "sim-motor", "drive_type": "variable_frequency"}
    }
    profile["ph_reagent_channels"] = {"acid": "C"}
    profile["ph_reagents"] = {
        "acid": {
            "chemical": "HNO3",
            "concentration_wt_percent": 38,
            "density_kg_l": 1.2335,
            "density_temperature_c": 25,
            "available_liters": 20,
        }
    }
    validated = api_client.post("/stock-solutions/equipment-profile/validate", json=profile)
    assert validated.status_code == 200, validated.text
    session["profile_fingerprint"] = validated.json()["fingerprint"]
    session["acid_receipt_fingerprint"] = receipt["fingerprint"]
    session["max_channel_skew_s"] = 1
    session["mode_settings"] = {
        "acid_review": True,
        "pressure_reading": {"sampled_at_s": 100, "quality": "good", "value": 2, "unit": "bar"},
    }
    session["samples"]["C"] = {**session["samples"]["A"], "raw": 0, "counter": {"epoch": "run-1", "count": 1000}}
    session["counter_baselines"]["C"] = {"epoch": "run-1", "count": 1000}
    session["previous_counters"]["C"] = {"epoch": "run-1", "count": 1000}
    payload["session_preview"] = session
    capacity = _preview(api_client, payload)["mode_review"]["acid_pump_review"]["capacity_review"]
    assert capacity["status"] == "diagnostic_candidate", capacity
    expected = receipt["independent_dose_liters"] / receipt["carrier_liters"] * 980
    assert capacity["nominal_flow_l_per_h"] == pytest.approx(expected)
    assert capacity["proposal"]["setpoint_review"]["value"] == pytest.approx(expected / 2)
    assert capacity["remaining_liters"] == receipt["independent_dose_liters"]
    session["acid_capacity_fingerprint"] = capacity["proposal"]["fingerprint"]
    confirmed = _preview(api_client, payload)["mode_review"]["acid_pump_review"]["capacity_review"]
    assert confirmed["diagnostic_confirmed"]
    assert not confirmed["plc_acknowledged"]
    assert not confirmed["execution_authorized"]
    trace_payload = {key: value for key, value in payload.items() if key != "session_preview"}
    trace = {
        "initial": session,
        "acid_capacity_only": True,
        "max_step_gap_s": 3,
        "acknowledgement_timeout_s": 2,
    }
    trace_payload["session_trace"] = trace
    response = api_client.post("/stock-solutions/plan", json=trace_payload)
    assert response.status_code == 200, response.text
    simulated = response.json()["session_trace"]
    issued = simulated["pending_proposal"]
    assert issued["kind"] == "acid_capacity_simulation"
    assert set(issued["setpoint_estimates"]) == {"C"}
    assert not issued["hardware_command"]
    step = {
        "evaluated_at_s": 102,
        "communication_ok": True,
        "samples": session["samples"],
        "acknowledgement": {
            "sequence": issued["sequence"],
            "fingerprint": issued["fingerprint"],
            "status": "accepted",
            "acknowledged_at_s": 102,
        },
    }
    trace["steps"] = [step]
    response = api_client.post("/stock-solutions/plan", json=trace_payload)
    assert response.status_code == 200, response.text
    simulated = response.json()["session_trace"]
    assert not simulated["stop_latched"], simulated
    assert simulated["history"][1]["acknowledgement"] == "acknowledged"
    assert not simulated["hardware_command"]
    acknowledged_capacity = simulated["history"][1]["report"]["mode_review"]["acid_pump_review"]["capacity_review"]
    assert not acknowledged_capacity["plc_acknowledged"]
    assert acknowledged_capacity["simulated_acknowledgement"] == "acknowledged"
    step["acknowledgement"]["fingerprint"] = "0" * 64
    response = api_client.post("/stock-solutions/plan", json=trace_payload)
    assert response.status_code == 200, response.text
    rejected = response.json()["session_trace"]
    assert rejected["stop_latched"]
    assert rejected["pending_proposal"] is None
    assert "acknowledgement_mismatch_or_expired" in rejected["history"][1]["report"]["stop_reasons"]
    step.pop("acknowledgement")
    step["evaluated_at_s"] = 103
    response = api_client.post("/stock-solutions/plan", json=trace_payload)
    assert response.status_code == 200, response.text
    expired = response.json()["session_trace"]
    assert expired["stop_latched"]
    assert expired["pending_proposal"] is None
    assert "acknowledgement_timeout" in expired["history"][1]["report"]["stop_reasons"]
    session["mode_settings"]["pressure_reading"]["value"] = 3
    blocked = _preview(api_client, payload)["mode_review"]["acid_pump_review"]["capacity_review"]
    assert blocked["status"] == "blocked"
    assert "acid_pressure_or_curve_outside_calibration" in blocked["reasons"]
    assert blocked["proposal"] is None

    # Exercise the C16.4 API and shared trace with independent sensor evidence.
    session["mode_settings"]["pressure_reading"]["value"] = 2
    names = ("ph", "ph_inlet", "temperature", "temperature_inlet")
    profile["chemistry_module"] = {
        "module_id": "simulation",
        "model": "software-test",
        "acid_sensor_max_skew_s": 1,
        "sensors": {
            name: {
                "sensor_id": name,
                "input_id": name,
                "interface": "RS485",
                "calibration_reference": "software-test",
                "minimum": 0,
                "maximum": 14 if name.startswith("ph") else 45,
            }
            for name in (*names, "ec", "ec_inlet")
        },
    }
    validated = api_client.post("/stock-solutions/equipment-profile/validate", json=profile)
    assert validated.status_code == 200, validated.text
    session["profile_fingerprint"] = validated.json()["fingerprint"]
    session["max_sample_age_s"] = 3
    for name in names:
        ph = name.startswith("ph")
        session["mode_settings"][name + "_reading"] = {
            "sampled_at_s": 100,
            "quality": "good",
            "value": 7 if ph else 25,
            "unit": "pH" if ph else "°C",
        }
        session["mode_settings"][name + "_limit"] = {"minimum": 4 if ph else 5, "maximum": 9 if ph else 45}
    session["mode_settings"]["pressure_limit"] = {"minimum": 1, "maximum": 3}
    session["mode_settings"]["level_limit"] = {"minimum": 0.1, "maximum": 25}
    session["mode_settings"]["acid_level_channel"] = "C"
    session["mode_settings"]["level_reading"] = {"sampled_at_s": 100, "quality": "good", "value": 20, "unit": "L"}
    capacity = _preview(api_client, payload)["mode_review"]["acid_pump_review"]["capacity_review"]
    session["acid_capacity_fingerprint"] = capacity["proposal"]["fingerprint"]
    trace["acid_feedback"] = {
        "tolerance_ph": 0.1,
        "mixing_delay_s": 1,
        "observation_window_s": 1,
        "maximum_fraction": 0.5,
        "maximum_step_fraction": 0.2,
        "outlet_minimum_ph": 4,
        "outlet_maximum_ph": 9,
    }
    trace["steps"] = []
    response = api_client.post("/stock-solutions/plan", json=trace_payload)
    assert response.status_code == 200, response.text
    feedback_trace = response.json()["session_trace"]
    issued = feedback_trace["pending_proposal"]
    assert issued["kind"] == "acid_feedback_simulation", feedback_trace
    assert issued["acid_feedback"]["fraction"] == pytest.approx(0.2)
    first_step = {
        "evaluated_at_s": 102,
        "communication_ok": True,
        "samples": session["samples"],
        "acknowledgement": {
            "sequence": issued["sequence"],
            "fingerprint": issued["fingerprint"],
            "status": "accepted",
            "acknowledged_at_s": 102,
        },
    }
    trace["steps"] = [first_step]
    response = api_client.post("/stock-solutions/plan", json=trace_payload)
    assert response.status_code == 200, response.text
    waiting = response.json()["session_trace"]
    assert not waiting["stop_latched"], waiting
    assert waiting["pending_proposal"] is None
    assert waiting["history"][1]["report"]["mode_review"]["acid_feedback"]["status"] == "waiting_for_fresh_mixed_sample"
    next_mode = deepcopy(session["mode_settings"])
    for name in (*names, "pressure", "level"):
        next_mode[name + "_reading"]["sampled_at_s"] = 105
    next_samples = {name: {**sample, "sampled_at_s": 105} for name, sample in session["samples"].items()}
    trace["steps"].append(
        {"evaluated_at_s": 105, "communication_ok": True, "samples": next_samples, "mode_readings": next_mode}
    )
    response = api_client.post("/stock-solutions/plan", json=trace_payload)
    assert response.status_code == 200, response.text
    fresh = response.json()["session_trace"]
    assert not fresh["stop_latched"], fresh
    assert fresh["pending_proposal"]["acid_feedback"]["fraction"] == pytest.approx(0.4)
    assert fresh["acid_feedback_checkpoint"]["reserved_liters"] == pytest.approx(
        issued["acid_feedback"]["estimated_interval_liters"]
    )
    acid_report = fresh["acid_report"]
    assert acid_report["source"] == "bounded_software_simulation"
    assert acid_report["receipt_fingerprint"] == receipt["fingerprint"]
    assert len(acid_report["rows"]) == 3
    row = acid_report["rows"][-1]
    assert row["planned_liters"] == pytest.approx(receipt["independent_dose_liters"])
    assert row["observed_liters"] == 0
    assert row["difference_liters"] == pytest.approx(-receipt["independent_dose_liters"])
    assert row["ph"] == 7 and row["temperature_inlet"] == 25
    assert row["ph_sampled_at_s"] == 105
    assert acid_report["reserved_simulation_liters"] > 0
    assert not acid_report["upstream_review"]["automatic_recalculation"]
    assert not acid_report["live_measurement"]
    assert row["ph_quality"] == "good"
    assert acid_report["upstream_review"]["observation_scope"] == "supplied_simulation_evidence_only"
    next_mode["ph_reading"]["value"] = 5.8
    response = api_client.post("/stock-solutions/plan", json=trace_payload)
    assert response.status_code == 200, response.text
    hold = response.json()["session_trace"]
    assert hold["pending_proposal"] is None
    assert hold["history"][-1]["report"]["mode_review"]["acid_feedback"]["status"] == "hold_ph_at_or_below_target"

    # Changed water flow invalidates the previously issued proposal even when the new capacity is higher.
    trace["steps"] = [deepcopy(first_step)]
    trace["steps"][0]["samples"] = deepcopy(session["samples"])
    for sample in trace["steps"][0]["samples"].values():
        sample["sampled_at_s"] = 102
    trace["steps"][0]["samples"]["main"]["raw"] *= 1.1
    trace["steps"][0]["mode_readings"] = deepcopy(session["mode_settings"])
    for name in (*names, "pressure", "level"):
        trace["steps"][0]["mode_readings"][name + "_reading"]["sampled_at_s"] = 102
    response = api_client.post("/stock-solutions/plan", json=trace_payload)
    assert response.status_code == 200, response.text
    changed = response.json()["session_trace"]
    assert changed["stop_latched"]
    assert changed["pending_proposal"] is None
    assert changed["acid_feedback_checkpoint"]["reserved_liters"] == 0
    assert "acid_feedback_pending_proposal_no_longer_valid" in changed["history"][-1]["report"]["stop_reasons"]

    # C16.5: protection precedes every proposal and remains latched within the trace.
    for fault, reason in (
        ("emergency", "simulated_emergency_stop"),
        ("communication", "acid_protection_disconnected_or_latched"),
        ("water", "insufficient_main_flow"),
        ("level", "level:invalid_or_outside_limits"),
        ("pressure", "pressure:invalid_or_outside_limits"),
        ("temperature", "temperature:invalid_or_outside_limits"),
        ("sensor_fault", "ph:invalid_or_outside_limits"),
        ("dose_exhausted", "acid_protection_dose_or_inventory_exhausted"),
        ("acid_flow", "acid_protection_flow_without_active_simulated_interval"),
        ("acid_counter", "acid_protection_unreserved_delivery"),
        ("watchdog", "trace_watchdog_or_time_order"),
    ):
        fault_step = deepcopy(first_step)
        fault_step.pop("acknowledgement")
        fault_step["samples"] = deepcopy(session["samples"])
        fault_step["mode_readings"] = deepcopy(session["mode_settings"])
        for sample in fault_step["samples"].values():
            sample["sampled_at_s"] = 102
        for name in (*names, "pressure", "level"):
            fault_step["mode_readings"][name + "_reading"]["sampled_at_s"] = 102
        if fault == "emergency":
            fault_step["emergency_stop"] = True
        elif fault == "communication":
            fault_step["communication_ok"] = False
        elif fault == "water":
            fault_step["samples"]["main"]["raw"] = 0
        elif fault in ("level", "pressure", "temperature"):
            fault_step["mode_readings"][fault + "_reading"]["value"] = 0
        elif fault == "sensor_fault":
            fault_step["mode_readings"]["ph_reading"]["quality"] = "fault"
        elif fault == "dose_exhausted":
            fault_step["samples"]["C"]["counter"]["count"] += math.ceil(receipt["independent_dose_liters"] * 10)
        elif fault == "acid_flow":
            fault_step["samples"]["C"]["raw"] = 0.001
        elif fault == "acid_counter":
            fault_step["samples"]["C"]["counter"]["count"] += 1
        elif fault == "watchdog":
            fault_step["evaluated_at_s"] = 110
        trace["steps"] = [fault_step]
        response = api_client.post("/stock-solutions/plan", json=trace_payload)
        assert response.status_code == 200, response.text
        stopped = response.json()["session_trace"]
        assert stopped["stop_latched"], (fault, stopped)
        assert stopped["pending_proposal"] is None
        assert not stopped["automatic_restart_allowed"]
        protection = stopped["history"][-1]["report"]["mode_review"]["acid_protection"]
        assert protection["status"] == "stop_required"
        assert reason in stopped["history"][-1]["report"]["stop_reasons"], (fault, protection)
        assert not protection["hardware_stop_verified"]
        assert stopped["acid_feedback_checkpoint"]["accepted_flow_l_per_h"] is None
        exported = stopped["acid_report"]
        assert exported["stop_latched"]
        assert reason in exported["rows"][-1]["warnings"]
        assert not exported["hardware_command"]
        if fault == "sensor_fault":
            assert exported["rows"][-1]["ph"] is None
        if fault in ("watchdog", "communication"):
            assert exported["rows"][-1]["observed_liters"] is None
            assert exported["rows"][-1]["difference_liters"] is None

    late = deepcopy(first_step)
    late.pop("acknowledgement")
    late["evaluated_at_s"] = 105
    late["samples"] = deepcopy(session["samples"])
    late["mode_readings"] = deepcopy(session["mode_settings"])
    for sample in late["samples"].values():
        sample["sampled_at_s"] = 105
    for name in (*names, "pressure", "level"):
        late["mode_readings"][name + "_reading"]["sampled_at_s"] = 105
    late["samples"]["C"]["raw"] = 0.001
    trace["steps"] = [first_step, late]
    response = api_client.post("/stock-solutions/plan", json=trace_payload)
    assert response.status_code == 200, response.text
    expired_flow = response.json()["session_trace"]
    assert expired_flow["stop_latched"]
    assert (
        "acid_protection_flow_without_active_simulated_interval"
        in expired_flow["history"][-1]["report"]["stop_reasons"]
    )
    assert expired_flow["pending_proposal"] is None

    recovery = deepcopy(first_step)
    recovery.pop("acknowledgement")
    recovery["evaluated_at_s"] = 103
    trace["steps"] = [{"evaluated_at_s": 102, "communication_ok": False, "samples": session["samples"]}, recovery]
    response = api_client.post("/stock-solutions/plan", json=trace_payload)
    assert response.status_code == 200, response.text
    recovered = response.json()["session_trace"]
    assert recovered["stop_latched"]
    assert recovered["pending_proposal"] is None
    assert recovered["history"][-1]["report"]["mode_review"]["acid_protection"]["status"] == "stop_required"
    assert recovered["acid_report"]["rows"][-1]["observed_liters"] is None
    assert recovered["acid_report"]["upstream_review"]["status"] == "insufficient_evidence"
    assert "acid_trace_observation_context_invalid" in recovered["acid_report"]["rows"][-1]["warnings"]
    disconnected = deepcopy(session)
    disconnected["communication_ok"] = False
    trace["initial"] = disconnected
    trace["steps"] = [recovery]
    response = api_client.post("/stock-solutions/plan", json=trace_payload)
    assert response.status_code == 200, response.text
    disconnected_report = response.json()["session_trace"]
    assert disconnected_report["stop_latched"]
    assert all(row["observed_liters"] is None for row in disconnected_report["acid_report"]["rows"])


def test_c16_sensor_evidence_requires_calibration_and_coherence(api_client):
    from horticalc.injection_equipment import EquipmentProfile
    from horticalc.injection_session import acid_sensor_evidence

    equipment = _payload(api_client)["session_preview"]["profile"]
    equipment["ph_reagent_channels"] = {"acid": "B"}
    equipment["flowmeters"] = {key: {**meter, "meter_id": key} for key, meter in equipment["flowmeters"].items()}
    equipment["pump_curves"] = {
        "B": {
            "unit": "Hz",
            "pressure_bar": 2,
            "points": [{"flow_l_per_h": 0, "setpoint": 0}, {"flow_l_per_h": 100, "setpoint": 50}],
        }
    }
    names = ("ph_inlet", "ph", "temperature_inlet", "temperature")
    equipment["chemistry_module"] = {
        "module_id": "test",
        "model": "software-test",
        "acid_sensor_max_skew_s": 1,
        "sensors": {
            name: {
                "sensor_id": name,
                "input_id": name,
                "interface": "RS485",
                "calibration_reference": "software-test",
                "minimum": 0,
                "maximum": 14 if name.startswith("ph") else 45,
            }
            for name in (*names, "ec", "ec_inlet")
        },
    }
    profile = EquipmentProfile.model_validate(equipment)
    sensors = {
        name: {
            "status": "valid",
            "quality": "good",
            "unit": "pH" if name.startswith("ph") else "°C",
            "value": 6 if name.startswith("ph") else 25,
            "sampled_at_s": 100,
            "sample_time_source": "plc",
        }
        for name in names
    }
    meters = {
        name: {
            "status": "valid",
            "counter_status": "calculated_from_counter",
            "sampled_at_s": 100,
            "sample_time_source": "plc",
            "counter": {"sampled_at_s": 100, "quality": "good", "event": "normal", "sequence": 1},
        }
        for name in ("main", "B")
    }
    for source in ("local_plc_read", "signed_gateway_read", "supplied_observations_only"):
        report = acid_sensor_evidence(profile, sensors, meters, 101, 3, source)
        assert report["status"] == "evidence_complete", report
        assert not report["execution_authorized"]
    sensors["temperature_inlet"]["value"] = 46
    rejected = acid_sensor_evidence(profile, sensors, meters, 101, 3, "local_plc_read")
    assert rejected["status"] == "blocked"
    assert "temperature_inlet:outside_declared_calibration" in rejected["reasons"]
    sensors["temperature_inlet"].update(value=25, sampled_at_s=98.5)
    skew = acid_sensor_evidence(profile, sensors, meters, 101, 3, "signed_gateway_read")
    assert "acid_sensor_and_meter_skew_exceeded" in skew["reasons"]
    meters["B"]["counter"].pop("sampled_at_s")
    missing = acid_sensor_evidence(profile, sensors, meters, 101, 3, "signed_gateway_read")
    assert "B:timestamped_counter_evidence_required" in missing["reasons"]


def test_c16_feedback_uses_existing_dose_and_waits_for_mixing():
    from types import SimpleNamespace

    from horticalc.injection_control import AcidFeedbackPolicy, review_acid_feedback

    policy = AcidFeedbackPolicy(
        tolerance_ph=0.1,
        mixing_delay_s=5,
        observation_window_s=2,
        maximum_fraction=0.5,
        maximum_step_fraction=0.2,
        outlet_minimum_ph=5,
        outlet_maximum_ph=8,
    )
    profile = SimpleNamespace(
        pumps={"C": SimpleNamespace(min_flow_l_per_h=0)},
        pump_curves={"C": SimpleNamespace(unit="Hz", interpolate=lambda flow, pressure: flow / 2)},
    )
    sensor_rows = {
        name: {"observation": {"value": value, "sampled_at_s": 100}}
        for name, value in (("ph", 7), ("ph_inlet", 7.5), ("temperature", 25), ("temperature_inlet", 24))
    }
    capacity = {
        "status": "diagnostic_confirmed",
        "proposal": {"pressure": {"value": 2, "sampled_at_s": 100}},
        "channel": "C",
        "nominal_flow_l_per_h": 10,
        "remaining_liters": 0.1,
        "remaining_carrier_duration_s": 100,
    }
    acid = {
        "status": "inventory_reviewed_no_command",
        "target_ph": 6,
        "capacity_review": capacity,
        "sensor_evidence": {
            "status": "evidence_complete",
            "sensors": sensor_rows,
            "meters": {"main": {"sampled_at_s": 100}, "C": {"sampled_at_s": 100}},
        },
    }
    report = {"mode_review": {"acid_pump_review": acid}}
    checkpoint = {"fraction": 0.0, "reserved_liters": 0.0, "next_sample_after_s": None}
    candidate = review_acid_feedback(report, policy, profile, checkpoint)
    assert candidate["status"] == "simulation_candidate"
    assert candidate["fraction"] == pytest.approx(0.2)
    assert candidate["estimated_interval_liters"] == pytest.approx(2 / 3600 * 2)
    assert not candidate["hardware_command"]
    assert not candidate["recipe_changed"]
    checkpoint.update(fraction=0.2, reserved_liters=candidate["estimated_interval_liters"], next_sample_after_s=107)
    waiting = review_acid_feedback(report, policy, profile, checkpoint)
    assert waiting["status"] == "waiting_for_fresh_mixed_sample"
    assert waiting["setpoint_review"] is None
    for row in sensor_rows.values():
        row["observation"]["sampled_at_s"] = 108
    for meter in acid["sensor_evidence"]["meters"].values():
        meter["sampled_at_s"] = 108
    assert review_acid_feedback(report, policy, profile, checkpoint)["status"] == "waiting_for_fresh_mixed_sample"
    capacity["proposal"]["pressure"]["sampled_at_s"] = 108
    report["mode_review"]["acid_protection"] = {"level_sampled_at_s": 106}
    assert review_acid_feedback(report, policy, profile, checkpoint)["status"] == "waiting_for_fresh_mixed_sample"
    report["mode_review"]["acid_protection"]["level_sampled_at_s"] = 108
    sensor_rows["ph"]["observation"]["value"] = 6.05
    hold = review_acid_feedback(report, policy, profile, checkpoint)
    assert hold["status"] == "hold_ph_at_or_below_target"
    assert hold["estimated_interval_liters"] == 0
    sensor_rows["ph"]["observation"]["value"] = 4.9
    blocked = review_acid_feedback(report, policy, profile, checkpoint)
    assert blocked["status"] == "blocked"
    assert "acid_outlet_ph_outside_approved_limits" in blocked["reasons"]
    sensor_rows["ph"]["observation"]["value"] = 7
    checkpoint["reserved_liters"] = capacity["remaining_liters"]
    exhausted = review_acid_feedback(report, policy, profile, checkpoint)
    assert exhausted["status"] == "hold_budget_exhausted"
    checkpoint["reserved_liters"] = 0
    capacity["remaining_carrier_duration_s"] = 0.25
    short = review_acid_feedback(report, policy, profile, checkpoint)
    assert short["status"] == "simulation_candidate"
    assert short["interval_s"] == 0.25
    assert short["estimated_interval_liters"] == pytest.approx(short["proposed_flow_l_per_h"] / 3600 * 0.25)


def test_c16_signed_four_sensor_monitor_rejects_calibration_fault_and_replay(api_client, monkeypatch):
    from types import SimpleNamespace

    clock = SimpleNamespace(now=101.0)
    monkeypatch.setattr("horticalc.injection_session.time", SimpleNamespace(time=lambda: clock.now))
    payload, key = _signed_gateway_payload(api_client)
    settings = payload["session_preview"]
    profile = settings["profile"]
    names = ("ph", "ph_inlet", "temperature", "temperature_inlet")
    profile["ph_reagent_channels"] = {"acid": "B"}
    profile["flowmeters"] = {name: {**meter, "meter_id": name} for name, meter in profile["flowmeters"].items()}
    profile["pump_curves"] = {
        "B": {
            "unit": "Hz",
            "pressure_bar": 2,
            "points": [{"flow_l_per_h": 0, "setpoint": 0}, {"flow_l_per_h": 100, "setpoint": 50}],
        }
    }
    profile["chemistry_module"] = {
        "module_id": "sim",
        "model": "software-test",
        "acid_sensor_max_skew_s": 0.5,
        "sensors": {
            name: {
                "sensor_id": name,
                "input_id": name,
                "interface": "RS485",
                "calibration_reference": "software-test",
                "minimum": 0,
                "maximum": 14 if name.startswith("ph") else 45,
            }
            for name in (*names, "ec", "ec_inlet")
        },
    }
    profile["ble_binding"]["process_sensors"] = list(names)
    descriptor = api_client.post("/stock-solutions/equipment-profile/validate", json=profile)
    assert descriptor.status_code == 200, descriptor.text
    frame = settings["gateway_frame"]
    frame["profile_fingerprint"] = descriptor.json()["fingerprint"]
    frame["process"] = {
        name: {
            "sampled_at_s": 100,
            "quality": "good",
            "value": 7 if name.startswith("ph") else 25,
            "unit": "pH" if name.startswith("ph") else "°C",
        }
        for name in names
    }
    route = "/stock-solutions/gateway/accept"

    def accept():
        response = api_client.post(
            route,
            json={
                "profile": profile,
                "frame": frame,
                "proof": _sign_gateway_frame(key, frame),
                "monitor_diagnostic": True,
            },
        )
        assert response.status_code == 200, response.text
        return response.json()

    def advance(stamp, sequence):
        clock.now = stamp + 0.2
        frame["sequence"] = sequence
        for sample in frame["samples"].values():
            sample["sampled_at_s"] = stamp
            sample["counter"].update(
                sampled_at_s=stamp, quality="good", event="normal", sequence=sequence, count=2000 + sequence
            )
        for reading in frame["process"].values():
            reading["sampled_at_s"] = stamp

    advance(100, 2)
    first = accept()
    assert first["accepted"]
    assert first["monitor"]["acid_sensor_evidence"]["status"] == "blocked"
    advance(101, 3)
    second = accept()
    assert second["accepted"]
    evidence = second["monitor"]["acid_sensor_evidence"]
    assert evidence["status"] == "evidence_complete", evidence
    assert not evidence["execution_authorized"]
    replay = accept()
    assert not replay["accepted"]
    assert "gateway_sequence_not_increasing" in replay["reasons"]
    advance(102, 4)
    frame["process"]["temperature_inlet"]["value"] = 46
    rejected = accept()
    assert not rejected["accepted"]
    assert "temperature_inlet:invalid_gateway_process_sample" in rejected["reasons"]
    fault = rejected["diagnostic_monitor"]["acid_sensor_evidence"]
    assert fault["status"] == "blocked"
    assert fault["sensors"]["temperature_inlet"]["observation"]["value"] is None
    assert fault["sensors"]["ph"]["accepted"]

    # Sensor calibration limits are mandatory independently of acid skew policy.
    profile["chemistry_module"]["acid_sensor_max_skew_s"] = None
    profile["chemistry_module"]["sensors"]["temperature_inlet"]["maximum"] = 30
    descriptor = api_client.post("/stock-solutions/equipment-profile/validate", json=profile)
    assert descriptor.status_code == 200, descriptor.text
    frame["profile_fingerprint"] = descriptor.json()["fingerprint"]
    advance(103, 5)
    frame["process"]["temperature_inlet"]["value"] = 35
    unskewed = accept()
    assert not unskewed["accepted"]
    assert "temperature_inlet:invalid_gateway_process_sample" in unskewed["reasons"]
    unskewed_sensor = unskewed["diagnostic_monitor"]["process_observations"]["temperature_inlet"]
    assert unskewed_sensor["status"] == "outside_declared_calibration"
    assert unskewed_sensor["value"] is None


def test_shared_plc_profile_accepts_both_paths_without_authorizing_hardware(api_client):
    payload, private_key = _signed_gateway_payload(api_client)
    settings = payload["session_preview"]
    profile = settings["profile"]
    profile["transport"] = "modbus_tcp"
    profile["plc_id"] = "plc-shared"
    profile["modbus_read"] = {
        "unit_id": 7,
        "meters": {
            name: {"address": index, "function": 3, "encoding": "uint16", "scale": 1}
            for index, name in enumerate(profile["flowmeters"])
        },
    }
    route = "/stock-solutions/equipment-profile/validate"
    response = api_client.post(route, json=profile)
    assert response.status_code == 200, response.text
    fingerprint = response.json()["fingerprint"]
    assert response.json()["profile"]["plc_id"] == "plc-shared"
    assert not response.json()["hardware_command"]
    settings["profile_fingerprint"] = fingerprint
    settings["gateway_frame"].update(plc_id="plc-shared", profile_fingerprint=fingerprint)
    settings["gateway_previous"]["profile_fingerprint"] = fingerprint
    settings["gateway_proof"] = _sign_gateway_frame(private_key, settings["gateway_frame"])
    review = api_client.post("/stock-solutions/gateway/review", json=_signed_review_payload(settings)).json()
    assert review["accepted"] and review["device_authentication_verified"]
    assert not review["hardware_command"]
    assert not _preview(api_client, payload)["stop_required"]
    wired = deepcopy(payload)
    wired_settings = wired["session_preview"]
    wired_settings["samples"] = wired_settings.pop("gateway_frame")["samples"]
    del wired_settings["gateway_previous"]
    del wired_settings["gateway_proof"]
    assert not _preview(api_client, wired)["stop_required"]
    settings["gateway_frame"]["plc_id"] = "another-plc"
    settings["gateway_proof"] = _sign_gateway_frame(private_key, settings["gateway_frame"])
    review = api_client.post("/stock-solutions/gateway/review", json=_signed_review_payload(settings)).json()
    assert not review["accepted"]
    assert "gateway_plc_identity_unverified" in review["reasons"]
    assert _preview(api_client, payload)["stop_required"]
    missing = deepcopy(profile)
    del missing["plc_id"]
    assert api_client.post(route, json=missing).status_code == 422
    unsigned = deepcopy(profile)
    del unsigned["ble_binding"]["public_key_hex"]
    del unsigned["ble_binding"]["frame_characteristic_uuids"]
    assert api_client.post(route, json=unsigned).status_code == 422


@pytest.mark.parametrize("side,reading_key", [("inlet", "ec_inlet_reading"), ("outlet", "ec_reading")])
@pytest.mark.parametrize("mode", ["proportional", "fixed_session", "target_ec", "hybrid"])
def test_declared_ec_limits_cannot_be_bypassed_without_dual_monitor(api_client, side, reading_key, mode):
    payload = _payload(api_client)
    settings = payload["session_preview"]
    settings["mode_settings"] = {
        "mode": mode,
        "ec_target_mS_cm": 2,
        "ec_tolerance_mS_cm": 0.1,
        f"ec_{side}_limit": {"minimum": 0, "maximum": 1.5},
        reading_key: {
            "sampled_at_s": 100,
            "quality": "good",
            "value": 2,
            "unit": "mS/cm",
            "temperature_basis_c": 25,
        },
    }
    result = _preview(api_client, payload)
    assert f"ec_{side}:outside_declared_limits" in result["stop_reasons"]
    assert result["stop_required"]
    assert result["targets"] is None
    assert not result["mode_review"]["pump_setpoints"]
    del settings["mode_settings"][reading_key]
    result = _preview(api_client, payload)
    assert f"ec_{side}:invalid_or_missing_sample" in result["stop_reasons"]


def test_single_declared_ec_limit_accepts_valid_observation_without_requiring_second_sensor(api_client):
    payload = _payload(api_client)
    payload["session_preview"]["mode_settings"] = {
        "ec_outlet_limit": {"minimum": 0, "maximum": 1.5},
        "ec_reading": {
            "sampled_at_s": 100,
            "quality": "good",
            "value": 1,
            "unit": "mS/cm",
            "temperature_basis_c": 25,
        },
    }
    result = _preview(api_client, payload)
    assert not result["stop_required"], result
    assert result["targets"] is not None


def test_target_ec_cannot_request_value_outside_declared_outlet_limit(api_client):
    payload = _payload(api_client)
    payload["session_preview"]["mode_settings"] = {
        "mode": "target_ec",
        "ec_target_mS_cm": 2,
        "ec_tolerance_mS_cm": 2,
        "ec_outlet_limit": {"minimum": 0, "maximum": 1.5},
        "ec_reading": {
            "sampled_at_s": 100,
            "quality": "good",
            "value": 1,
            "unit": "mS/cm",
            "temperature_basis_c": 25,
        },
    }
    result = _preview(api_client, payload)
    assert "ec_target_outside_outlet_limits" in result["stop_reasons"]
    assert result["targets"] is None
    assert not result["mode_review"]["pump_setpoints"]


def test_c16_industrial_pressure_and_level_interlocks_fail_closed(api_client):
    payload = _payload(api_client)
    settings = payload["session_preview"]
    settings["mode_settings"] = {
        "industrial_review": True,
        "pressure_reading": {"value": 2, "unit": "bar", "quality": "good", "sampled_at_s": 100},
        "level_reading": {"value": 50, "unit": "L", "quality": "good", "sampled_at_s": 100},
    }
    missing = _preview(api_client, payload)
    assert "pressure:industrial_limit_required" in missing["stop_reasons"]
    assert "level:industrial_limit_required" in missing["stop_reasons"]
    assert missing["targets"] is None
    assert not missing["mode_review"]["industrial_readiness"]["execution_authorized"]
    settings["mode_settings"]["pressure_limit"] = {"minimum": 1, "maximum": 3}
    settings["mode_settings"]["level_limit"] = {"minimum": 1, "maximum": 60}
    protected = _preview(api_client, payload)
    assert "pressure:industrial_limit_required" not in protected["stop_reasons"]
    assert "level:industrial_limit_required" not in protected["stop_reasons"]
    settings["mode_settings"]["level_reading"]["value"] = 0
    tripped = _preview(api_client, payload)
    assert "level:invalid_or_outside_limits" in tripped["stop_reasons"]
    assert tripped["targets"] is None
    assert not tripped["automatic_restart_allowed"]
