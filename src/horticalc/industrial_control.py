"""Bounded EC adjustment and local PLC mailbox dispatch, using the existing plan."""

import math
import time
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, FiniteFloat, field_validator, model_validator

from .industrial_modbus import ModbusError, read_budget, read_registers, write_registers
from .injection_equipment import Channel
from .nutrient_diagnostics import normalize_nutrient_bounds
from .solver_history import snapshot_fingerprint

Register = Annotated[int, Field(ge=0, le=65535)]


class ECAdjustmentPolicy(BaseModel):
    model_config = ConfigDict(extra="forbid")
    sensitivity_mS_cm_per_multiplier: FiniteFloat = Field(gt=0)
    minimum_multiplier: FiniteFloat = Field(gt=0, le=1)
    maximum_multiplier: FiniteFloat = Field(ge=1)
    maximum_step: FiniteFloat = Field(gt=0)
    maximum_rate_per_s: FiniteFloat | None = Field(default=None, gt=0, exclude_if=lambda value: value is None)
    mixing_delay_s: FiniteFloat = Field(gt=0)
    previous_multiplier: FiniteFloat = Field(gt=0)
    last_change_at_s: FiniteFloat = Field(ge=0)

    nutrient_bounds_mg_per_l: dict[str, dict[str, float]] = Field(
        default_factory=dict, exclude_if=lambda value: not value
    )

    @field_validator("nutrient_bounds_mg_per_l", mode="before")
    @classmethod
    def validate_bounds(cls, value):
        return normalize_nutrient_bounds(value)

    @model_validator(mode="after")
    def check_range(self):
        if not self.minimum_multiplier <= self.previous_multiplier <= self.maximum_multiplier:
            raise ValueError("Previous EC multiplier outside approved bounds")
        return self


def bounded_ec_targets(plan, settings, targets, ec, target, policy):
    """Scale all eligible fertilizer streams together; never infer ionic composition from EC."""
    if plan["mode"] == "direct" or targets["separate_materials"] or targets["direct_liquid_flow_l_per_h"]:
        raise ValueError("EC correction requires only independently metered concentrate channels")
    if any(tank.get("role", "fertilizer") not in ("fertilizer", "micronutrient") for tank in plan["tanks"]):
        raise ValueError("EC correction cannot scale acid, organic or other channels")
    if policy.last_change_at_s > settings.evaluated_at_s:
        raise ValueError("EC correction checkpoint is in the future")
    if not math.isfinite(target) or target <= 0:
        raise ValueError("Invalid EC target")
    previous = policy.previous_multiplier
    error = target - ec
    multiplier = previous
    reading = settings.mode_settings.ec_reading
    waiting = reading is None or reading.sampled_at_s - policy.last_change_at_s < policy.mixing_delay_s
    if not waiting and abs(error) > settings.mode_settings.ec_tolerance_mS_cm:
        change = error / policy.sensitivity_mS_cm_per_multiplier
        step_limit = policy.maximum_step
        if policy.maximum_rate_per_s is not None:
            step_limit = min(step_limit, policy.maximum_rate_per_s * (reading.sampled_at_s - policy.last_change_at_s))
        change = max(-step_limit, min(step_limit, change))
        multiplier = max(policy.minimum_multiplier, min(policy.maximum_multiplier, previous + change))
        if multiplier == previous:
            raise ValueError("EC target remains outside approved correction bounds")
    setpoints = {}
    corrected = {}
    for row in targets["channels"]:
        channel = row["channel_id"]
        point = settings.pumps.get(channel)
        curve = settings.profile.pump_curves.get(channel)
        flow = row["required_flow_l_per_h"] * multiplier
        amount = row["required_liters"] * multiplier
        inventory = row["available_liters"]
        if (
            point is None
            or curve is None
            or inventory is None
            or amount > inventory
            or not point.min_flow_l_per_h <= flow <= point.max_flow_l_per_h
            or not math.isfinite(amount)
        ):
            raise ValueError("EC correction exceeds calibrated capacity or available inventory")
        value = curve.interpolate(flow, point.operating_pressure_bar)
        setpoints[channel] = {"value": value, "unit": curve.unit}
        corrected[channel] = flow
    limit = targets["simultaneous_capacity"]["declared_max_flow_l_per_h"]
    if limit is not None and math.fsum(corrected.values()) > limit:
        raise ValueError("EC correction exceeds shared capacity")
    carrier_flow = targets["carrier_flow_l_per_h"]
    corrected_final_flow = carrier_flow + math.fsum(corrected.values())
    if not math.isfinite(corrected_final_flow) or corrected_final_flow <= 0:
        raise ValueError("Invalid corrected final flow balance")
    return {
        "carrier_flow_l_per_h": carrier_flow,
        "corrected_final_flow_l_per_h": corrected_final_flow,
        "nominal_final_flow_l_per_h": targets["final_flow_l_per_h"],
        "multiplier": multiplier,
        "previous_multiplier": previous,
        "waiting_for_mixing": waiting,
        "ec_sampled_at_s": reading.sampled_at_s if reading is not None else None,
        "decision": "hold_for_mixing" if waiting else "bounded_candidate" if multiplier != previous else "hold",
        "hardware_command": False,
        "corrected_flow_l_per_h": corrected,
        "pump_setpoints": setpoints,
        "last_change_at_s": settings.evaluated_at_s if multiplier != previous else policy.last_change_at_s,
        "fertilizer_ratios_preserved": True,
        "nutrient_targets_changed": False,
        "delivered_concentrations_may_differ": True,
    }


class SetpointEncoding(BaseModel):
    model_config = ConfigDict(extra="forbid")
    unit: Literal["Hz", "rpm", "percent", "mA"] | None = None
    units_per_register: FiniteFloat = Field(gt=0)
    minimum: FiniteFloat = Field(ge=0)
    maximum: FiniteFloat = Field(gt=0)
    maximum_rounding_error: FiniteFloat = Field(ge=0)

    @model_validator(mode="after")
    def check_limits(self):
        if self.minimum > self.maximum:
            raise ValueError("Reversed setpoint encoding limits")
        if self.unit == "percent" and self.maximum > 100:
            raise ValueError("Percentage encoding exceeds 100")
        return self

    def encode(self, value):
        if type(value) not in (int, float) or not math.isfinite(value):
            raise ValueError("Setpoint must be a finite numeric value")
        if not self.minimum <= value <= self.maximum or (self.unit == "percent" and value > 100):
            raise ValueError("Setpoint outside approved limits")
        raw = round(value / self.units_per_register)
        if not 0 <= raw <= 65535 or abs(raw * self.units_per_register - value) > self.maximum_rounding_error:
            raise ValueError("Setpoint cannot be represented within approved accuracy")
        rounded = raw * self.units_per_register
        if not self.minimum <= rounded <= self.maximum or (self.unit == "percent" and rounded > 100):
            raise ValueError("Rounded setpoint outside approved limits")
        return raw


class Mailbox(BaseModel):
    """Installation-specific PLC contract; no factory addresses or implicit start command."""

    model_config = ConfigDict(extra="forbid")
    status_address: Register
    command_address: Register
    acknowledgement_address: Register
    lease_ms: int = Field(gt=0, le=10000)
    acknowledgement_timeout_s: FiniteFloat = Field(gt=0, le=10)
    channel_order: list[Channel] = Field(min_length=1, max_length=13)
    encodings: dict[Channel, SetpointEncoding]

    @model_validator(mode="after")
    def check_layout(self):
        channels = set(self.channel_order)
        if len(channels) != len(self.channel_order) or channels != set(self.encodings):
            raise ValueError("Mailbox channels must be unique and fully encoded")
        size = len(channels) + 2
        ranges = [
            set(range(self.status_address, self.status_address + 3)),
            set(range(self.command_address, self.command_address + size)),
            set(range(self.acknowledgement_address, self.acknowledgement_address + size)),
        ]
        if max(set.union(*ranges)) > 65535 or any(
            left & right for index, left in enumerate(ranges) for right in ranges[index + 1 :]
        ):
            raise ValueError("Mailbox ranges overlap or exceed register space")
        if self.acknowledgement_timeout_s * 1000 >= self.lease_ms:
            raise ValueError("Acknowledgement timeout must be shorter than PLC lease")
        return self

    def validate_measurements(self, profile, instruments):
        """The command mailbox must never alias holding-register sensor evidence."""
        instruments.validate_profile(profile)
        size = len(self.channel_order) + 2
        mailbox = set(range(self.status_address, self.status_address + 3))
        mailbox.update(range(self.command_address, self.command_address + size))
        mailbox.update(range(self.acknowledgement_address, self.acknowledgement_address + size))
        mappings = [
            (instruments.flow_headers[channel], mapping) for channel, mapping in profile.modbus_read.meters.items()
        ] + [(instruments.process_headers[name], mapping) for name, mapping in instruments.process.items()]
        for address, mapping in mappings:
            if mapping.function == 3 and mailbox.intersection(range(address, mapping.address + mapping.quantity)):
                raise ValueError("PLC mailbox overlaps measurement registers")
        for address in instruments.counters.values():
            if mailbox.intersection(range(address, address + (9 if instruments.timestamped else 3))):
                raise ValueError("PLC mailbox overlaps counter registers")

    def encode_setpoints(self, setpoints, *, require_declared_units=False):
        if not isinstance(setpoints, dict) or set(setpoints) != set(self.channel_order):
            raise ValueError("Setpoints do not match approved mailbox channels")
        values = []
        for channel in self.channel_order:
            encoding = self.encodings[channel]
            point = setpoints[channel]
            if not isinstance(point, dict) or "value" not in point:
                raise ValueError("Setpoint requires a declared numeric value")
            if require_declared_units and encoding.unit is None:
                raise ValueError("Register encoding must declare a calibrated pump unit")
            if encoding.unit is not None and point.get("unit") != encoding.unit:
                raise ValueError("Setpoint unit differs from approved register encoding")
            values.append(encoding.encode(point["value"]))
        return values


class LocalDispatcher:
    """Single local owner. A failed transaction latches; no automatic retry or rearm."""

    def __init__(self, transport, mailbox: Mailbox):
        self.transport = transport
        self.mailbox = mailbox
        self.latched = False

    def send(self, setpoints, *, local_operator_approved: bool):
        if self.latched or local_operator_approved is not True:
            raise ValueError("Explicit local approval required; latched dispatcher cannot restart")
        mailbox = self.mailbox
        try:
            values = mailbox.encode_setpoints(setpoints, require_declared_units=True)
            permit, fault, last_sequence = read_registers(self.transport, 3, mailbox.status_address, 3)
            if permit != 1 or fault != 0 or last_sequence >= 65535:
                raise ModbusError("PLC local permit, fault or sequence prevents dispatch")
            sequence = last_sequence + 1
            deadline = time.monotonic() + mailbox.acknowledgement_timeout_s
            with read_budget(self.transport, mailbox.acknowledgement_timeout_s):
                write_registers(self.transport, mailbox.command_address, [sequence, mailbox.lease_ms, *values])
                while time.monotonic() < deadline:
                    ack = read_registers(self.transport, 3, mailbox.acknowledgement_address, len(values) + 2)
                    if ack[0] == sequence:
                        if ack[1] != 1 or list(ack[2:]) != values or time.monotonic() >= deadline:
                            raise ModbusError("PLC rejected, altered or expired command")
                        permit, fault, applied = read_registers(self.transport, 3, mailbox.status_address, 3)
                        if permit != 1 or fault != 0 or applied != sequence or time.monotonic() >= deadline:
                            raise ModbusError("PLC state changed before verification")
                        return {
                            "sequence": sequence,
                            "acknowledged": True,
                            "readback_registers": values,
                            "verified_at_s": time.time(),
                        }
                    if ack[0] != last_sequence:
                        raise ModbusError("Unexpected PLC acknowledgement sequence")
                    time.sleep(min(0.01, max(0, deadline - time.monotonic())))
                raise ModbusError("PLC acknowledgement timed out")
        except BaseException:
            # Even interruption or an unexpected transport failure leaves command state uncertain.
            self.latched = True
            raise


class PLCPanelIntent(BaseModel):
    """HMI request metadata; declared identity is not authentication."""

    model_config = ConfigDict(extra="forbid")
    route: Literal["wired", "ble", "local"]
    action: Literal["claim", "release", "apply_recipe", "stop"]
    operator_id: str = Field(min_length=1, max_length=80, pattern=r"^[a-zA-Z0-9_-]+$")
    request_id: str = Field(min_length=1, max_length=120, pattern=r"^[a-zA-Z0-9_-]+$")
    expected_revision: int = Field(strict=True, ge=0, le=2**53 - 1)


def prepare_plc_panel_request(report, settings):
    """Build a bounded request from the existing diagnostic result, not a PLC command."""
    intent = settings.panel_intent
    profile = settings.profile
    reasons = []
    if profile.plc_id is None or settings.profile_fingerprint != report["equipment_profile_fingerprint"]:
        reasons.append("plc_identity_or_profile_unconfirmed")
    if profile.transport == "manual":
        reasons.append("industrial_transport_required")
    if intent.route == "wired" and (profile.modbus_read is None or profile.wired_endpoint is None):
        reasons.append("wired_binding_missing")
    if intent.route == "ble" and (profile.ble_binding is None or profile.ble_binding.public_key_hex is None):
        reasons.append("authenticated_ble_binding_required")
    targets = report["targets"]
    setpoints = report["mode_review"]["pump_setpoints"]
    if intent.action == "apply_recipe" and (
        report["stop_required"]
        or targets is None
        or report["mode_review"]["setpoint_review"]["status"] != "calibrated_candidate"
        or not setpoints
    ):
        reasons.append("recipe_or_setpoint_review_blocked")
    result = {
        "status": "blocked" if reasons else "prepared_not_sent",
        "reasons": reasons,
        "request": None,
        "hardware_command": False,
        "execution_authorized": False,
        "operator_authenticated": False,
    }
    if reasons:
        return result
    body = {
        "schema_version": 1,
        "purpose": "diagnostic_request",
        "hardware_command": False,
        **intent.model_dump(mode="json"),
        "plc_id": profile.plc_id,
        "session_id": settings.session_id,
        "profile_fingerprint": report["equipment_profile_fingerprint"],
        "issued_at_s": report["evaluated_at_s"],
        "expires_at_s": report["evaluated_at_s"] + settings.max_sample_age_s,
        "draft_fingerprint": (
            targets["controller_draft"]["draft_fingerprint"] if intent.action == "apply_recipe" else None
        ),
        "setpoint_estimates": setpoints if intent.action == "apply_recipe" else {},
    }
    if intent.action == "apply_recipe" and report["mode_review"]["mode"] == "fixed_session":
        budgets = report["mode_review"]["fixed_session"] or {}
        active = {key for key, row in budgets.items() if row["remaining_liters"] > 0}
        if active != set(setpoints):
            return {**result, "status": "blocked", "reasons": ["fixed_session_channel_budget_mismatch"]}
        completed = {key: row["target_liters"] for key, row in budgets.items() if key not in active}
        if completed:
            body["completed_session_liters"] = completed
        # Absolute session totals survive retransmission. A remaining-volume allowance
        # would be spent twice if another panel submitted a fresh request.
        body["setpoint_estimates"] = {
            key: {**point, "session_limit_liters": budgets[key]["target_liters"]} for key, point in setpoints.items()
        }
    if not math.isfinite(body["expires_at_s"]) or body["expires_at_s"] <= body["issued_at_s"]:
        return {**result, "status": "blocked", "reasons": ["invalid_request_expiry"]}
    return {**result, "request": {**body, "fingerprint": snapshot_fingerprint(body)}}
