"""C16.6 read-only reporting of the existing bounded acid simulation."""

import math

from .solver_history import snapshot_fingerprint


def _number(value):
    return value if isinstance(value, (int, float)) and math.isfinite(value) else None


def _meter_value(meter, key, factor=1):
    if meter.get("status") != "valid":
        return None
    if key == "session_volume_m3" and meter.get("counter_status") != "calculated_from_counter":
        return None
    value = _number(meter.get(key))
    return _number(value * factor) if value is not None else None


def _report_row(entry, channel, planned):
    report = entry["report"]
    mode = report["mode_review"]
    acid = mode.get("acid_pump_review") or {}
    capacity = acid.get("capacity_review") or {}
    evidence = acid.get("sensor_evidence") or {}
    protection = mode.get("acid_protection") or {}
    feedback = mode.get("acid_feedback") or {}
    main = report["meters"].get("main") or {}
    meter = capacity.get("acid_meter_observation") or {}
    gateway = report.get("gateway_review") or {}
    gateway_valid = report["source"] != "supplied_gateway_frame" or (
        gateway.get("accepted")
        and gateway.get("device_authentication_verified")
        and "mixed_gateway_process_observations" not in report["stop_reasons"]
    )
    observed = _number(capacity.get("measured_liters"))
    if not gateway_valid or _meter_value(meter, "session_volume_m3", 1000) is None:
        observed = None
    row = {
        "index": entry["index"],
        "evaluated_at_s": report["evaluated_at_s"],
        "observation_source": report["source"],
        "acid_channel": channel,
        "planned_liters": planned,
        "observed_liters": observed,
        "difference_liters": _number(observed - planned) if observed is not None and planned is not None else None,
        "carrier_volume_liters": _meter_value(main, "session_volume_m3", 1000) if gateway_valid else None,
        "carrier_flow_m3_h": _meter_value(main, "flow_m3_h") if gateway_valid else None,
        "acid_flow_l_per_h": _meter_value(meter, "flow_m3_h", 1000) if gateway_valid else None,
        "planned_flow_l_per_h": _number(capacity.get("nominal_flow_l_per_h")),
        "carrier_sampled_at_s": main.get("sampled_at_s"),
        "acid_sampled_at_s": meter.get("sampled_at_s"),
        "carrier_counter_status": main.get("counter_status"),
        "acid_counter_status": meter.get("counter_status"),
        "carrier_counter_sampled_at_s": (main.get("counter") or {}).get("sampled_at_s"),
        "acid_counter_sampled_at_s": (meter.get("counter") or {}).get("sampled_at_s"),
        "sensor_evidence_status": evidence.get("status"),
        "feedback_status": feedback.get("status"),
        "protection_status": protection.get("status"),
        "acknowledgement": capacity.get("simulated_acknowledgement", entry["acknowledgement"]),
        "stop_required": report["stop_required"],
        "warnings": list(
            dict.fromkeys(
                [
                    *report["stop_reasons"],
                    *acid.get("reasons", []),
                    *capacity.get("reasons", []),
                    *evidence.get("reasons", []),
                    *feedback.get("reasons", []),
                    *protection.get("reasons", []),
                ]
            )
        ),
    }
    for name in ("ph_inlet", "ph", "temperature_inlet", "temperature"):
        sensor = evidence.get("sensors", {}).get(name) or {}
        observation = sensor.get("observation") or {}
        accepted = gateway_valid and sensor.get("accepted")
        row[name] = _number(observation.get("value")) if accepted else None
        row[name + "_sampled_at_s"] = observation.get("sampled_at_s")
        row[name + "_status"] = observation.get("status") if gateway_valid else "unverified_gateway"
        row[name + "_quality"] = observation.get("quality")
    return row


def build_acid_simulation_report(plan, settings, history, checkpoint, latched):
    """Report supplied evidence, not live delivery or a new chemical calculation."""
    receipt = plan["delivery"].get("acid_receipt") or {}
    fingerprint = receipt.get("fingerprint")
    confirmed = (
        receipt.get("status") == "received"
        and fingerprint is not None
        and fingerprint == settings.initial.acid_receipt_fingerprint
    )
    planned = _number(receipt.get("independent_dose_liters")) if confirmed else None
    channel = settings.initial.profile.ph_reagent_channels.get("acid")
    rows = [_report_row(entry, channel, planned) for entry in history]
    last = rows[-1]
    difference = last["difference_liters"]
    body = {
        "schema": "agrinest.acid-simulation-report",
        "schema_version": 1,
        "session_id": settings.initial.session_id,
        "source": "bounded_software_simulation",
        "receipt_fingerprint": receipt.get("fingerprint") if confirmed else None,
        "equipment_profile_fingerprint": settings.initial.profile_fingerprint,
        "target_ph": receipt.get("target_ph") if confirmed else None,
        "reserved_simulation_liters": checkpoint["reserved_liters"],
        "stop_latched": latched,
        "rows": rows,
        "upstream_review": {
            "status": "review_required" if difference is not None else "insufficient_evidence",
            "observation_scope": "supplied_simulation_evidence_only",
            "session_stopped": latched,
            "difference_basis": "observed_minus_full_planned_independent_dose",
            "planned_liters": planned,
            "observed_liters": last["observed_liters"],
            "difference_liters": difference,
            "product_name": receipt.get("product_name") if confirmed else None,
            "preparation_fingerprint": receipt.get("preparation_fingerprint") if confirmed else None,
            "recipe_changed": False,
            "automatic_recalculation": False,
        },
        "live_measurement": False,
        "hardware_command": False,
        "execution_authorized": False,
    }
    return {**body, "fingerprint": snapshot_fingerprint(body)}
