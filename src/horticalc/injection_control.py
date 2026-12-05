"""Non-executable mode and sensor review for the existing volumetric plan."""

import math
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, FiniteFloat, model_validator

from .ec import compute_ec
from .industrial_control import ECAdjustmentPolicy, bounded_ec_targets
from .solution_temperature import temperature_supported


class ProcessReading(BaseModel):
    model_config = ConfigDict(extra="forbid")
    sampled_at_s: FiniteFloat = Field(ge=0)
    quality: Literal["good", "fault", "unknown"]
    value: FiniteFloat
    unit: Literal["mS/cm", "pH", "bar", "L", "°C"]
    temperature_basis_c: FiniteFloat | None = None
    sample_time_source: Literal["plc", "host_read"] | None = Field(default=None, exclude_if=lambda value: value is None)

    def fresh(self, settings, unit):
        return (
            self.quality == "good"
            and self.unit == unit
            and 0 <= settings.evaluated_at_s - self.sampled_at_s <= settings.max_sample_age_s
        )


class ProcessLimit(BaseModel):
    model_config = ConfigDict(extra="forbid")
    minimum: FiniteFloat
    maximum: FiniteFloat

    def contains(self, value):
        return self.minimum <= value <= self.maximum


class AcidFeedbackPolicy(BaseModel):
    """Explicit limits for bounded software simulation, not physical commissioning."""

    model_config = ConfigDict(extra="forbid")
    tolerance_ph: FiniteFloat = Field(gt=0, le=14)
    mixing_delay_s: FiniteFloat = Field(gt=0)
    observation_window_s: FiniteFloat = Field(gt=0)
    maximum_fraction: FiniteFloat = Field(gt=0, le=1)
    maximum_step_fraction: FiniteFloat = Field(gt=0, le=1)
    outlet_minimum_ph: FiniteFloat = Field(ge=0, lt=14)
    outlet_maximum_ph: FiniteFloat = Field(gt=0, le=14)

    @model_validator(mode="after")
    def check_limits(self):
        if self.outlet_minimum_ph >= self.outlet_maximum_ph:
            raise ValueError("Invalid outlet pH limits")
        if not math.isfinite(self.mixing_delay_s + self.observation_window_s):
            raise ValueError("Acid feedback timing exceeds numeric range")
        return self


def review_acid_protection(report, settings, checkpoint):
    """C16.5: fail-closed review of the acid-only simulation, using shared observations."""
    acid = report["mode_review"].get("acid_pump_review") or {}
    capacity = acid.get("capacity_review") or {}
    evidence = acid.get("sensor_evidence") or {}
    mode = settings.mode_settings
    reasons = list(capacity.get("reasons", []))
    reasons.extend(acid.get("reasons", []))
    reasons.extend(evidence.get("reasons", []))
    if capacity.get("status") not in {"diagnostic_candidate", "diagnostic_confirmed"}:
        reasons.append("acid_protection_capacity_unavailable")
    if evidence.get("status") != "evidence_complete":
        reasons.append("acid_protection_sensor_evidence_required")
    if not settings.communication_ok or settings.previous_stop_latched:
        reasons.append("acid_protection_disconnected_or_latched")
    if settings.gateway_frame is not None:
        gateway = report.get("gateway_review") or {}
        if gateway.get("accepted") and gateway.get("device_authentication_verified"):
            mode = mode.model_copy(
                update={name + "_reading": reading for name, reading in settings.gateway_frame.process.items()}
            )
        else:
            reasons.append("acid_protection_signed_gateway_evidence_invalid")
    meters = evidence.get("meters", {})
    reasons.extend(process_guard(settings, mode, meters))
    for name in ("pressure", "level", "ph", "ph_inlet", "temperature", "temperature_inlet"):
        if getattr(mode, name + "_limit") is None:
            reasons.append(f"{name}:acid_protection_limit_required")
    # A level sensor must describe the acid tank, not the carrier or another stock.
    level = mode.level_reading
    if mode.acid_level_channel is None or mode.acid_level_channel != capacity.get("channel"):
        reasons.append("acid_protection_level_channel_not_declared")
    remaining = capacity.get("remaining_liters")
    if (
        level is not None
        and level.fresh(settings, "L")
        and remaining is not None
        and (level.value <= 0 or level.value < remaining)
    ):
        reasons.append("acid_protection_level_below_remaining_dose")
    measured = capacity.get("measured_liters")
    planned = capacity.get("planned_liters")
    inventory = capacity.get("opening_inventory_liters")
    if measured is None or planned is None or inventory is None:
        reasons.append("acid_protection_volume_evidence_missing")
    elif measured >= min(planned, inventory):
        reasons.append("acid_protection_dose_or_inventory_exhausted")
    meter = meters.get(capacity.get("channel"), {})
    flow = meter.get("flow_m3_h")
    if flow is None:
        reasons.append("acid_protection_flow_missing")
    elif flow > 0:
        stamp = meter.get("sampled_at_s")
        start = checkpoint.get("interval_started_at_s")
        end = checkpoint.get("interval_expires_at_s")
        maximum = checkpoint.get("accepted_flow_l_per_h")
        if start is None or end is None or stamp is None or not start <= stamp < end or settings.evaluated_at_s >= end:
            reasons.append("acid_protection_flow_without_active_simulated_interval")
        elif maximum is None or flow * 1000 > maximum:
            reasons.append("acid_protection_flow_above_accepted_interval")
    if measured is not None and checkpoint.get("opening_measured_liters") is not None:
        allowance = checkpoint["opening_measured_liters"] + checkpoint["reserved_liters"]
        if measured > allowance:
            reasons.append("acid_protection_unreserved_delivery")
    if settings.gateway_frame is not None:
        binding = settings.profile.ble_binding
        if binding is None or not {"pressure", "level"} <= set(binding.process_sensors):
            reasons.append("acid_protection_signed_pressure_and_level_required")
    return {
        "status": "stop_required" if reasons else "simulation_checks_satisfied",
        "reasons": list(dict.fromkeys(reasons)),
        "simulated_interval_expires_at_s": checkpoint.get("interval_expires_at_s"),
        "level_sampled_at_s": level.sampled_at_s if level is not None and level.fresh(settings, "L") else None,
        "automatic_restart_allowed": False,
        "independent_plc_safety_verified": False,
        "hardware_stop_verified": False,
        "hardware_command": False,
        "execution_authorized": False,
    }


def review_acid_feedback(report, policy, profile, checkpoint):
    """Read the confirmed upstream dose; never calculate acid chemistry or change fertilizer targets."""
    acid = report["mode_review"].get("acid_pump_review") or {}
    capacity = acid.get("capacity_review") or {}
    evidence = acid.get("sensor_evidence") or {}
    snapshot = capacity.get("proposal")
    result = {
        "status": "blocked",
        "reasons": [],
        "target_ph": acid.get("target_ph"),
        "outlet_ph": None,
        "fraction": None,
        "estimated_interval_liters": None,
        "reserved_simulation_liters": checkpoint["reserved_liters"],
        "setpoint_review": None,
        "hardware_command": False,
        "execution_authorized": False,
        "recipe_changed": False,
    }
    reasons = result["reasons"]
    target = result["target_ph"]
    if target is None or not policy.outlet_minimum_ph <= target <= policy.outlet_maximum_ph:
        reasons.append("acid_target_outside_approved_limits")
    if capacity.get("status") not in {"diagnostic_candidate", "diagnostic_confirmed"} or snapshot is None:
        reasons.append("acid_capacity_unavailable")
    if evidence.get("status") != "evidence_complete" or acid.get("status") != "inventory_reviewed_no_command":
        reasons.append("acid_four_sensor_evidence_and_limits_required")
    if reasons:
        return result
    readings = {name: row["observation"] for name, row in evidence["sensors"].items()}
    outlet = readings["ph"]["value"]
    result["outlet_ph"] = outlet
    if not policy.outlet_minimum_ph <= outlet <= policy.outlet_maximum_ph:
        reasons.append("acid_outlet_ph_outside_approved_limits")
        return result
    stamps = [row["sampled_at_s"] for row in readings.values()]
    stamps.extend(row["sampled_at_s"] for row in evidence["meters"].values())
    stamps.append(snapshot["pressure"]["sampled_at_s"])
    protection = report["mode_review"].get("acid_protection")
    if protection is not None and protection.get("level_sampled_at_s") is not None:
        stamps.append(protection["level_sampled_at_s"])
    stamps.extend(
        row["counter"]["sampled_at_s"]
        for row in evidence["meters"].values()
        if row.get("counter") and row["counter"].get("sampled_at_s") is not None
    )
    if checkpoint["next_sample_after_s"] is not None and min(stamps) <= checkpoint["next_sample_after_s"]:
        result["status"] = "waiting_for_fresh_mixed_sample"
        return result
    # A finite interval estimate, not continuous operation. Reserve accepted
    # simulation intervals in addition to observed consumption conservatively.
    remaining = max(0.0, capacity["remaining_liters"] - checkpoint["reserved_liters"])
    result["conservative_remaining_liters"] = remaining
    if remaining <= 0:
        result.update(status="hold_budget_exhausted", fraction=0.0, estimated_interval_liters=0.0)
        return result
    if outlet <= target + policy.tolerance_ph:
        result.update(status="hold_ph_at_or_below_target", fraction=0.0, estimated_interval_liters=0.0)
        return result
    remaining_duration = capacity.get("remaining_carrier_duration_s")
    if remaining_duration is None or not math.isfinite(remaining_duration) or remaining_duration <= 0:
        reasons.append("acid_remaining_carrier_duration_unverified")
        return result
    interval = min(policy.observation_window_s, remaining_duration)
    nominal = capacity["nominal_flow_l_per_h"]
    if not math.isfinite(nominal) or nominal <= 0:
        reasons.append("acid_nominal_flow_invalid")
        return result
    fraction = min(
        policy.maximum_fraction,
        checkpoint["fraction"] + policy.maximum_step_fraction,
        remaining / nominal * 3600 / interval,
    )
    flow = fraction * nominal
    pump = profile.pumps[capacity["channel"]]
    curve = profile.pump_curves[capacity["channel"]]
    if not math.isfinite(flow) or flow <= 0 or flow < pump.min_flow_l_per_h:
        result.update(status="hold_below_calibrated_minimum", fraction=0.0, estimated_interval_liters=0.0)
        return result
    try:
        setpoint = curve.interpolate(flow, snapshot["pressure"]["value"])
    except (ValueError, OverflowError):
        reasons.append("acid_feedback_setpoint_outside_calibration")
        return result
    volume = flow / 3600 * interval
    if not math.isfinite(volume) or volume <= 0 or volume > remaining:
        reasons.append("acid_feedback_interval_budget_exceeded")
        return result
    result.update(
        status="simulation_candidate",
        fraction=fraction,
        estimated_interval_liters=volume,
        interval_s=interval,
        nominal_flow_l_per_h=nominal,
        pressure_bar=snapshot["pressure"]["value"],
        proposed_flow_l_per_h=flow,
        setpoint_review={"value": setpoint, "unit": curve.unit},
    )
    return result


class ModeSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    mode: Literal["proportional", "fixed_session", "target_ec", "hybrid"] = "proportional"
    channel_targets: dict[str, Annotated[FiniteFloat, Field(gt=0)]] | None = Field(
        default=None, min_length=1, max_length=12, exclude_if=lambda value: value is None
    )
    ec_target_mS_cm: FiniteFloat | None = Field(default=None, gt=0)
    ec_tolerance_mS_cm: FiniteFloat = Field(default=0, ge=0)
    ec_reading: ProcessReading | None = None
    ec_inlet_reading: ProcessReading | None = Field(default=None, exclude_if=lambda value: value is None)
    require_dual_ec: bool = Field(default=False, exclude_if=lambda value: not value)
    industrial_review: bool = Field(default=False, exclude_if=lambda value: not value)
    acid_review: bool = Field(default=False, exclude_if=lambda value: not value)
    ec_inlet_limit: ProcessLimit | None = Field(default=None, exclude_if=lambda value: value is None)
    ec_outlet_limit: ProcessLimit | None = Field(default=None, exclude_if=lambda value: value is None)
    ec_inlet_reference_mS_cm: FiniteFloat | None = Field(default=None, ge=0, exclude_if=lambda value: value is None)
    ec_inlet_max_deviation_mS_cm: FiniteFloat | None = Field(default=None, gt=0, exclude_if=lambda value: value is None)
    ec_adjustment: ECAdjustmentPolicy | None = None
    ph_reading: ProcessReading | None = None
    ph_inlet_reading: ProcessReading | None = Field(default=None, exclude_if=lambda value: value is None)
    ph_inlet_limit: ProcessLimit | None = Field(default=None, exclude_if=lambda value: value is None)
    pressure_reading: ProcessReading | None = None
    pressure_limit: ProcessLimit | None = None
    level_reading: ProcessReading | None = None
    temperature_reading: ProcessReading | None = None
    temperature_inlet_reading: ProcessReading | None = Field(default=None, exclude_if=lambda value: value is None)
    level_limit: ProcessLimit | None = None
    acid_level_channel: str | None = Field(
        default=None, min_length=1, max_length=12, exclude_if=lambda value: value is None
    )
    ph_limit: ProcessLimit | None = Field(default=None, exclude_if=lambda value: value is None)
    temperature_limit: ProcessLimit | None = Field(default=None, exclude_if=lambda value: value is None)
    temperature_inlet_limit: ProcessLimit | None = Field(default=None, exclude_if=lambda value: value is None)


def process_guard(settings, mode, meters=None):
    reasons = []
    for name, unit, lower, upper in (
        ("pressure", "bar", 0, None),
        ("level", "L", 0, None),
        ("ph", "pH", 0, 14),
        ("ph_inlet", "pH", 0, 14),
        ("temperature", "°C", -273.15, None),
        ("temperature_inlet", "°C", -273.15, None),
    ):
        limit = getattr(mode, name + "_limit")
        reading = getattr(mode, name + "_reading")
        if limit is None:
            continue
        if limit.minimum > limit.maximum or limit.minimum < lower or (upper is not None and limit.maximum > upper):
            reasons.append(f"{name}:invalid_limits")
        elif reading is None or not reading.fresh(settings, unit) or not limit.contains(reading.value):
            reasons.append(f"{name}:invalid_or_outside_limits")
        elif meters is not None and not _process_sample_coherent(settings, meters, reading):
            reasons.append(f"{name}:sample_skew_exceeds_declared_limit")
    dual_required = mode.require_dual_ec or mode.industrial_review
    if dual_required or mode.ec_inlet_limit is not None or mode.ec_outlet_limit is not None:
        if dual_required and settings.max_channel_skew_s is None:
            reasons.append("dual_ec_requires_declared_sample_skew")
        for name, reading, limit in (
            ("ec_inlet", mode.ec_inlet_reading, mode.ec_inlet_limit),
            ("ec_outlet", mode.ec_reading, mode.ec_outlet_limit),
        ):
            if not dual_required and limit is None:
                continue
            if limit is None or limit.minimum < 0 or limit.minimum > limit.maximum:
                reasons.append(f"{name}:missing_or_invalid_limits")
            if not _valid_ec_reading(settings, reading):
                reasons.append(f"{name}:invalid_or_missing_sample")
            elif limit is not None and not limit.contains(reading.value):
                reasons.append(f"{name}:outside_declared_limits")
            elif meters is not None and not _process_sample_coherent(settings, meters, reading):
                reasons.append(f"{name}:sample_skew_exceeds_declared_limit")
        if (
            _valid_ec_reading(settings, mode.ec_reading)
            and _valid_ec_reading(settings, mode.ec_inlet_reading)
            and settings.max_channel_skew_s is not None
            and abs(mode.ec_reading.sampled_at_s - mode.ec_inlet_reading.sampled_at_s) > settings.max_channel_skew_s
        ):
            reasons.append("dual_ec_sample_skew_exceeds_declared_limit")
        if dual_required and settings.gateway_frame is not None:
            binding = settings.profile.ble_binding
            if binding is None or not {"ec", "ec_inlet"} <= set(binding.process_sensors):
                reasons.append("dual_ec_requires_both_signed_gateway_sensors")
    if (
        not mode.industrial_review
        and mode.mode == "target_ec"
        and mode.ec_target_mS_cm is not None
        and mode.ec_outlet_limit is not None
        and not mode.ec_outlet_limit.contains(mode.ec_target_mS_cm)
    ):
        reasons.append("ec_target_outside_outlet_limits")
    if mode.industrial_review:
        # A supplied good reading without a configured interlock is not
        # protective evidence. Never mark industrial readiness without both.
        for name in ("pressure", "level"):
            if getattr(mode, name + "_limit") is None:
                reasons.append(f"{name}:industrial_limit_required")
        module = settings.profile.chemistry_module
        if module is not None:
            for name, sensor in module.sensors.items():
                reading = getattr(mode, name + "_reading")
                if reading is not None and not sensor.minimum <= reading.value <= sensor.maximum:
                    reasons.append(f"{name}:outside_sensor_calibration")
        if mode.mode == "target_ec" and mode.ec_adjustment is None:
            reasons.append("industrial_target_ec_adjustment_policy_required")
        if mode.mode in ("target_ec", "hybrid"):
            if mode.ec_target_mS_cm is None or mode.ec_tolerance_mS_cm <= 0:
                reasons.append("industrial_explicit_ec_target_and_tolerance_required")
            if mode.ec_target_mS_cm is not None and (
                mode.ec_outlet_limit is None or not mode.ec_outlet_limit.contains(mode.ec_target_mS_cm)
            ):
                reasons.append("industrial_ec_target_outside_outlet_limits")
            if mode.ec_adjustment is not None:
                if mode.ec_adjustment.maximum_rate_per_s is None:
                    reasons.append("industrial_ec_slew_rate_required")
                if mode.ec_inlet_reference_mS_cm is None or mode.ec_inlet_max_deviation_mS_cm is None:
                    reasons.append("industrial_inlet_reference_and_deviation_required")
                elif _valid_ec_reading(settings, mode.ec_inlet_reading) and (
                    abs(mode.ec_inlet_reading.value - mode.ec_inlet_reference_mS_cm) > mode.ec_inlet_max_deviation_mS_cm
                ):
                    reasons.append("industrial_inlet_ec_changed_revalidate_recipe")
        for name, reading in (("ph_inlet", mode.ph_inlet_reading), ("ph_outlet", mode.ph_reading)):
            if not _valid_ph_reading(settings, reading):
                reasons.append(f"{name}:invalid_or_missing_sample")
            elif meters is not None and not _process_sample_coherent(settings, meters, reading):
                reasons.append(f"{name}:sample_skew_exceeds_declared_limit")
        readings = [mode.ec_inlet_reading, mode.ec_reading, mode.ph_inlet_reading, mode.ph_reading]
        if all(reading is not None for reading in readings) and settings.max_channel_skew_s is not None:
            times = [reading.sampled_at_s for reading in readings]
            if max(times) - min(times) > settings.max_channel_skew_s:
                reasons.append("four_sensor_sample_skew_exceeds_declared_limit")
    return reasons


def _valid_ph_reading(settings, reading):
    return reading is not None and reading.fresh(settings, "pH") and 0 <= reading.value <= 14


def _valid_ec_reading(settings, reading):
    return (
        reading is not None
        and reading.fresh(settings, "mS/cm")
        and reading.temperature_basis_c == 25
        and reading.value >= 0
    )


def process_observations(settings):
    """Report declared process readings independently of the selected control mode."""
    specifications = (
        ("pressure", "bar", 0, None),
        ("level", "L", 0, None),
        ("ec", "mS/cm", 0, None),
        ("ec_inlet", "mS/cm", 0, None),
        ("ph", "pH", 0, 14),
        ("ph_inlet", "pH", 0, 14),
        ("temperature", "°C", -273.15, None),
        ("temperature_inlet", "°C", -273.15, None),
    )
    result = {}
    for name, unit, minimum, maximum in specifications:
        reading = getattr(settings.mode_settings, name + "_reading")
        if reading is None:
            continue
        valid = (
            reading.fresh(settings, unit)
            and reading.value >= minimum
            and (maximum is None or reading.value <= maximum)
            and (name not in {"ec", "ec_inlet"} or reading.temperature_basis_c == 25)
        )
        result[name] = {
            "status": "valid" if valid else "invalid_or_stale",
            "value": reading.value if valid else None,
            "unit": unit,
            "quality": reading.quality,
            "sampled_at_s": reading.sampled_at_s,
            "sample_time_source": reading.sample_time_source,
            "age_s": settings.evaluated_at_s - reading.sampled_at_s,
        }
    return result


def _ec_flow_feedback_ready(settings, meters, targets, policy):
    """Do not attribute a delivery error to EC chemistry or change nutrient ratios."""
    for row in targets["channels"]:
        meter = meters.get(row["channel_id"], {})
        flow = meter.get("flow_m3_h")
        if meter.get("status") != "valid" or flow is None:
            return False
        actual = flow * 1000
        expected = row["required_flow_l_per_h"] * policy.previous_multiplier
        if not math.isfinite(actual) or not math.isfinite(expected):
            return False
        tolerance = expected * settings.tolerance_percent / 100
        if abs(actual - expected) > tolerance and not math.isclose(
            abs(actual - expected), tolerance, rel_tol=1e-12, abs_tol=1e-12
        ):
            return False
    return bool(targets["channels"])


def _process_sample_coherent(settings, meters, reading):
    """Apply the declared observation skew to process evidence used in control review."""
    limit = settings.max_channel_skew_s
    if limit is None:
        return True
    times = [reading.sampled_at_s, *(meter["sampled_at_s"] for meter in meters.values())]
    return all(stamp is not None for stamp in times) and max(times) - min(times) <= limit


def _fixed_remaining_flows(settings, meters, targets, remaining, water_remaining):
    """Residual volume budget using the measured main flow and existing calibrated limits."""
    duration = water_remaining / (meters["main"]["flow_m3_h"] * 1000)
    if not math.isfinite(duration) or duration <= 0:
        raise ValueError("Invalid remaining irrigation duration")
    flows = {}
    for row in targets["channels"]:
        channel = row["channel_id"]
        budget = remaining[channel]
        amount = budget["remaining_liters"]
        point = settings.pumps.get(channel)
        inventory = row["available_liters"]
        if amount == 0:
            flows[channel] = 0.0
            continue
        flow = amount / duration
        if (
            point is None
            or inventory is None
            or inventory - budget["measured_liters"] < amount
            or not math.isfinite(flow)
            or not point.min_flow_l_per_h <= flow <= point.max_flow_l_per_h
        ):
            raise ValueError("Remaining target exceeds declared pump or stock capacity")
        flows[channel] = flow
    shared = targets["simultaneous_capacity"]["declared_max_flow_l_per_h"]
    if shared is not None and math.fsum(flows.values()) > shared:
        raise ValueError("Remaining target exceeds declared shared capacity")
    return flows, duration


def _ec_session_budget(plan, meters, targets, correction, policy):
    """Bound the projected total dose using measured cumulative carrier and stock volume."""
    main = meters["main"]["session_volume_m3"]
    water_target = plan["delivery"]["carrier_water_liters"]
    if main is None or main * 1000 >= water_target:
        raise ValueError("EC correction requires remaining carrier-water evidence")
    remaining_fraction = (water_target - main * 1000) / water_target
    budget = {}
    for row in targets["channels"]:
        channel = row["channel_id"]
        observed = meters[channel]["session_volume_m3"]
        opening = row["available_liters"]
        if observed is None or opening is None:
            raise ValueError("EC correction requires measured channel inventory consumption")
        delivered = observed * 1000
        projected = delivered + row["required_liters"] * remaining_fraction * correction["multiplier"]
        allowed = min(opening, row["required_liters"] * policy.maximum_multiplier)
        if not math.isfinite(projected) or (
            projected > allowed and not math.isclose(projected, allowed, rel_tol=1e-9, abs_tol=1e-9)
        ):
            raise ValueError("EC correction exceeds total session dose or stock inventory")
        budget[channel] = {
            "delivered_liters": delivered,
            "projected_total_liters": projected,
            "maximum_total_liters": allowed,
        }
    return budget


def _corrected_solution(final, correction):
    """Reuse the core's separate water and fertilizer mass balances at fixed carrier flow."""
    dilution = correction["nominal_final_flow_l_per_h"] / correction["corrected_final_flow_l_per_h"]
    multiplier = correction["multiplier"]

    def rebalance(quantity):
        water = final["water_" + quantity]
        fertilizer = final["fertilizer_" + quantity]
        result = {}
        for key in water.keys() | fertilizer.keys() | final[quantity].keys():
            carrier = water.get(key, 0.0)
            stock = fertilizer.get(key, 0.0)
            if not math.isclose(carrier + stock, final[quantity].get(key, 0.0), rel_tol=1e-9, abs_tol=1e-9):
                raise ValueError("Original water and fertilizer balance is inconsistent")
            value = (carrier + multiplier * stock) * dilution
            if not math.isfinite(value):
                raise ValueError("Corrected concentration is not finite")
            result[key] = value
        return result

    elements = rebalance("elements_mg_per_l")
    ions = rebalance("ions_mmol_per_l")
    return {
        "elements_mg_per_l": elements,
        "difference_from_recipe_mg_per_l": {
            key: value - final["elements_mg_per_l"].get(key, 0.0) for key, value in elements.items()
        },
        "ions_mmol_per_l": ions,
        "ec": compute_ec(ions),
        "water_calculation_provisional": final["water_calculation_provisional"],
    }


def _industrial_temperature_review(plan, settings, meters):
    """Use the shared EC inventory model at a coherent observed water temperature."""
    reading = settings.mode_settings.temperature_reading
    report = {
        "status": "not_measured",
        "measured_c": None,
        "estimated_ec_mS_cm": None,
        "control_reference_c": 25,
        "estimate_not_measurement": True,
    }
    if reading is None:
        return report
    if not reading.fresh(settings, "°C") or not _process_sample_coherent(settings, meters, reading):
        return {**report, "status": "invalid_or_stale"}
    report["measured_c"] = reading.value
    if not temperature_supported(reading.value):
        return {**report, "status": "outside_model_range"}
    final = plan.get("final_solution")
    if final is None:
        return {**report, "status": "recipe_inventory_unavailable"}
    try:
        estimate = compute_ec(final["ions_mmol_per_l"], temps_c=(reading.value,))
        ec = next(iter(estimate["ec_mS_per_cm"].values()))
        if not math.isfinite(ec) or ec < 0:
            raise ValueError("Invalid temperature-specific estimate")
    except (ValueError, OverflowError):
        return {**report, "status": "estimate_unavailable"}
    return {
        **report,
        "status": "estimated",
        "estimated_ec_mS_cm": ec,
        "coverage": estimate["coverage"],
        "water_calculation_provisional": final["water_calculation_provisional"],
    }


def review_mode(plan, settings, meters, targets):
    mode = settings.mode_settings
    report = {
        "mode": mode.mode,
        "process_observations": process_observations(settings),
        "fixed_session": None,
        "fixed_session_budget": None,
        "effective_flow_targets_l_per_h": {},
        "setpoint_review": None,
        "ec": None,
        "ph": None,
        "pump_setpoints": {},
        "automatic_correction_allowed": False,
        "ec_adjustment": None,
        "hardware_command": False,
    }
    reasons = []
    if mode.industrial_review:
        report["water_temperature"] = _industrial_temperature_review(plan, settings, meters)
    if mode.require_dual_ec or mode.industrial_review or mode.ec_inlet_reading is not None:
        inlet, outlet = mode.ec_inlet_reading, mode.ec_reading
        inlet_valid = _valid_ec_reading(settings, inlet)
        outlet_valid = _valid_ec_reading(settings, outlet)
        coherent = (
            inlet_valid
            and outlet_valid
            and settings.max_channel_skew_s is not None
            and abs(inlet.sampled_at_s - outlet.sampled_at_s) <= settings.max_channel_skew_s
            and _process_sample_coherent(settings, meters, inlet)
            and _process_sample_coherent(settings, meters, outlet)
        )
        report["dual_ec"] = {
            "inlet_mS_cm": inlet.value if inlet_valid else None,
            "outlet_mS_cm": outlet.value if outlet_valid else None,
            "temperature_basis_c": 25,
            "difference_mS_cm": outlet.value - inlet.value if coherent else None,
            "coherent": coherent,
            "difference_is_diagnostic_only": True,
        }
    if mode.mode == "fixed_session" and targets is not None:
        remaining = {}
        for target in targets["channels"]:
            channel = target["channel_id"]
            measured = meters[channel]["session_volume_m3"]
            if measured is None:
                reasons.append(f"{channel}:session_volume_unavailable")
                continue
            delivered = measured * 1000
            remaining[channel] = {
                "target_liters": target["required_liters"],
                "measured_liters": delivered,
                "remaining_liters": max(0.0, target["required_liters"] - delivered),
            }
        report["fixed_session"] = remaining
        completed = [channel for channel, row in remaining.items() if row["remaining_liters"] == 0]
        if remaining and len(completed) == len(targets["channels"]):
            reasons.append("session_channel_target_reached_review_all_channels")
        for channel in completed:
            budget = remaining[channel]
            if budget["measured_liters"] > budget["target_liters"]:
                reasons.append(f"{channel}:fixed_target_exceeded")
            elif meters[channel]["flow_m3_h"] != 0:
                reasons.append(f"{channel}:flow_after_fixed_target")
        main_volume = meters["main"]["session_volume_m3"]
        water_target = plan["liters"] if plan["mode"] == "direct" else plan["delivery"]["carrier_water_liters"]
        if main_volume is None:
            reasons.append("main:session_volume_unavailable")
        elif main_volume * 1000 >= water_target:
            reasons.append("session_water_target_reached")
        water_remaining = None if main_volume is None else max(0.0, water_target - main_volume * 1000)
        reached = bool(completed) and len(completed) == len(targets["channels"])
        direct_mismatch = (
            plan["mode"] == "direct"
            and main_volume is not None
            and "direct" in remaining
            and not math.isclose(remaining["direct"]["measured_liters"], main_volume * 1000, rel_tol=1e-9, abs_tol=1e-9)
        )
        if direct_mismatch:
            reasons.append("direct_session_counter_mismatch")
        if any(row["measured_liters"] > row["target_liters"] for row in remaining.values()):
            delivery_status = "channel_overdelivery"
        elif main_volume is not None and main_volume * 1000 > water_target:
            delivery_status = "water_overdelivery"
        elif len(remaining) != len(targets["channels"]) or main_volume is None:
            delivery_status = "missing_counter"
        elif direct_mismatch:
            delivery_status = "direct_counter_mismatch"
        elif reached:
            delivery_status = "fertilizer_delivery_complete"
        elif water_remaining == 0:
            delivery_status = "water_finished_with_unmet_channel_target"
        else:
            delivery_status = "in_progress"
        report["fixed_session_budget"] = {
            "delivery_status": delivery_status,
            "nominal_flow_review_only": targets["status"] != "calculated_draft",
            "main_flow_basis": settings.main_flow_basis,
            "completed_channels": completed,
            "water_target_liters": water_target,
            "water_measured_liters": None if main_volume is None else main_volume * 1000,
            "water_remaining_liters": water_remaining,
            "all_channels_reached": reached,
            "local_counter_stop_required": True,
            "automatic_restart_allowed": False,
        }
        if water_remaining is not None and water_remaining > 0:
            report["fixed_session_budget"]["remaining_ratios_l_per_m3"] = {
                name: row["remaining_liters"] / (water_remaining / 1000) for name, row in remaining.items()
            }
            if not reasons:
                try:
                    flows, duration = _fixed_remaining_flows(settings, meters, targets, remaining, water_remaining)
                    if plan["mode"] == "direct" and not math.isclose(
                        flows["direct"], meters["main"]["flow_m3_h"] * 1000, rel_tol=1e-9, abs_tol=1e-9
                    ):
                        raise ValueError("Direct-transfer counters disagree")
                    report["effective_flow_targets_l_per_h"] = flows
                    report["fixed_session_budget"]["remaining_duration_h"] = duration
                except (ValueError, OverflowError):
                    reasons.append("fixed_remaining_budget_outside_declared_capacity")
    if mode.mode in ("target_ec", "hybrid") or mode.ec_reading is not None:
        ec = mode.ec_reading
        final = plan["final_solution"]
        expected = None
        coverage = None
        if final is not None:
            estimated = final["ec"]
            expected = estimated["ec_mS_per_cm"]["25.0"]
            coverage = estimated["coverage"]
        measured_valid = _valid_ec_reading(settings, ec)
        comparable = measured_valid and expected is not None and math.isfinite(expected) and expected >= 0
        target = (
            mode.ec_target_mS_cm
            if mode.mode == "target_ec" or (mode.industrial_review and mode.ec_target_mS_cm is not None)
            else expected
        )
        deviation = ec.value - target if measured_valid and target is not None else None
        if mode.mode in ("target_ec", "hybrid"):
            if target is None or not comparable:
                reasons.append("ec_evidence_not_comparable")
            elif mode.ec_adjustment is None and abs(deviation) > mode.ec_tolerance_mS_cm:
                reasons.append("ec_deviation_requires_review")
        provisional = final is None or final["water_calculation_provisional"]
        coverage_review = coverage is None or bool(coverage.get("ignored_ions"))
        report["ec"] = {
            "expected_estimate_mS_cm": expected,
            "coverage": coverage,
            "coverage_review_required": coverage_review,
            "water_calculation_provisional": provisional,
            "measured_mS_cm": ec.value if measured_valid else None,
            "target_mS_cm": target,
            "temperature_basis_c": 25,
            "comparable": comparable,
            "difference_mS_cm": deviation,
            "difference_from_recipe_mS_cm": ec.value - expected if comparable else None,
            "estimate_not_measurement": True,
            "review_required": (
                provisional or coverage_review or deviation is None or abs(deviation) > mode.ec_tolerance_mS_cm
            ),
            "correction": "not_authorized_recipe_ratios_preserved",
        }
    if mode.industrial_review or mode.ph_inlet_reading is not None:
        report["dual_ph"] = {
            "inlet": mode.ph_inlet_reading.value if _valid_ph_reading(settings, mode.ph_inlet_reading) else None,
            "outlet": mode.ph_reading.value if _valid_ph_reading(settings, mode.ph_reading) else None,
            "correction": "requires_stage_8",
            "hardware_command": False,
        }
    if mode.ph_reading is not None:
        ph = mode.ph_reading
        valid = ph.fresh(settings, "pH") and 0 <= ph.value <= 14
        report["ph"] = {"measured": ph.value if valid else None, "correction": "requires_stage_8"}
        if not valid:
            reasons.append("ph_evidence_invalid")
    if mode.mode == "hybrid" and report["ph"] is None:
        report["ph"] = {"measured": None, "correction": "requires_stage_8"}
    pressure = mode.pressure_reading
    if targets is not None and pressure is not None:
        for row in targets["channels"]:
            channel = row["channel_id"]
            curve = settings.profile.pump_curves.get(channel)
            if curve is not None and (
                not pressure.fresh(settings, "bar")
                or not _process_sample_coherent(settings, meters, pressure)
                or not math.isclose(pressure.value, curve.pressure_bar, rel_tol=1e-9, abs_tol=1e-9)
            ):
                reasons.append(f"{channel}:measured_pressure_outside_pump_calibration")
    if mode.ec_adjustment is not None:
        if mode.mode not in ("target_ec", "hybrid") or targets is None or reasons:
            reasons.append("ec_adjustment_requires_valid_mode_and_evidence")
        elif (
            ec.sampled_at_s < mode.ec_adjustment.last_change_at_s
            and settings.evaluated_at_s - mode.ec_adjustment.last_change_at_s >= mode.ec_adjustment.mixing_delay_s
        ):
            reasons.append("ec_reading_predates_last_change")
            report["ec"]["review_required"] = True
        elif not _process_sample_coherent(settings, meters, ec):
            reasons.append("ec_flow_sample_skew_exceeds_declared_limit")
            report["ec"]["review_required"] = True
        elif report["ec"]["coverage_review_required"]:
            reasons.append("ec_model_coverage_requires_review")
            report["ec"]["review_required"] = True
        elif report["ec"]["water_calculation_provisional"]:
            reasons.append("ec_water_evidence_requires_review")
            report["ec"]["review_required"] = True
        elif not _ec_flow_feedback_ready(settings, meters, targets, mode.ec_adjustment):
            reasons.extend(["ec_actual_flow_requires_review", "ec_adjustment_outside_approved_limits"])
            report["ec"]["review_required"] = True
            report["ec"]["correction"] = "not_authorized_actual_flow_deviation"
        else:
            try:
                correction = bounded_ec_targets(plan, settings, targets, ec.value, target, mode.ec_adjustment)
                corrected = _corrected_solution(plan["final_solution"], correction)
                correction["session_budget"] = _ec_session_budget(plan, meters, targets, correction, mode.ec_adjustment)
                violations = []
                for key, bounds in mode.ec_adjustment.nutrient_bounds_mg_per_l.items():
                    value = corrected["elements_mg_per_l"].get(key, 0.0)
                    known = plan["final_solution"]["water_data_status"].get(key) in {"reported", "assumed_zero_ro"}
                    if not known or not bounds.get("minimum", 0.0) <= value <= bounds.get("maximum", math.inf):
                        violations.append(key)
                if violations:
                    report["ec"]["review_required"] = True
                    report["ec"]["blocked_nutrients"] = sorted(violations)
                    report["ec"]["correction"] = "nutrient_bounds_unverified_or_exceeded"
                    return report, ["ec_nutrient_bounds_require_review"]
                correction["estimated_solution"] = corrected
                report["ec_adjustment"] = correction
                report["pump_setpoints"] = correction["pump_setpoints"]
                report["effective_flow_targets_l_per_h"] = correction["corrected_flow_l_per_h"]
                report["automatic_correction_allowed"] = correction["decision"] == "bounded_candidate"
                report["ec"]["correction"] = "bounded_ratio_preserving_candidate"
                report["ec"]["candidate_requires_operator_review"] = True
            except (ValueError, OverflowError) as exc:
                reasons.append("ec_adjustment_outside_approved_limits")
                report["ec"]["review_required"] = True
                report["ec"]["correction"] = "not_authorized_limits_or_evidence"
                report["ec"]["correction_detail"] = str(exc)
        return report, reasons
    if targets is not None and not reasons:
        if mode.mode != "fixed_session":
            report["effective_flow_targets_l_per_h"] = {
                row["channel_id"]: row["required_flow_l_per_h"] for row in targets["channels"]
            }
        for target in targets["channels"]:
            channel = target["channel_id"]
            if mode.mode == "fixed_session" and report["fixed_session"][channel]["remaining_liters"] == 0:
                continue
            curve = settings.profile.pump_curves.get(channel)
            if curve is None:
                continue
            point = settings.pumps.get(channel)
            try:
                if point is None:
                    raise ValueError("Missing operating pressure")
                value = curve.interpolate(
                    report["effective_flow_targets_l_per_h"][channel], point.operating_pressure_bar
                )
                report["pump_setpoints"][channel] = {"value": value, "unit": curve.unit}
            except ValueError:
                reasons.append(f"{channel}:pump_curve_outside_calibration")
        if reasons:
            report["pump_setpoints"] = {}
    return report, reasons
