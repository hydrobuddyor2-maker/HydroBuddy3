"""Non-executable irrigation-session preview from explicit meter observations."""

import json
import math
import os
import tempfile
import threading
import time
from types import SimpleNamespace
from typing import Annotated, Literal

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature
from pydantic import BaseModel, ConfigDict, Field, FiniteFloat

from .industrial_control import PLCPanelIntent, prepare_plc_panel_request
from .injection_control import ModeSettings, ProcessReading, process_guard, process_observations, review_mode
from .injection_equipment import Channel, EquipmentProfile, MeterChannel, ProcessName, plc_sequence_advances
from .paths import user_dir
from .solver_history import snapshot_fingerprint
from .stock_solutions import (
    InjectionSettings,
    PumpOperatingPoint,
    plan_stock_injection,
    preparation_snapshot,
    verify_prepared_acid_receipt,
)

Fingerprint = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
CounterValue = Annotated[int, Field(strict=True, ge=0, le=2**53 - 1)]


class CounterCheckpoint(BaseModel):
    model_config = ConfigDict(extra="forbid")
    epoch: str = Field(min_length=1, max_length=80)
    count: CounterValue
    sampled_at_s: FiniteFloat | None = Field(default=None, ge=0, exclude_if=lambda value: value is None)
    quality: Literal["good", "fault", "unknown"] | None = Field(default=None, exclude_if=lambda value: value is None)
    sequence: CounterValue | None = Field(default=None, exclude_if=lambda value: value is None)
    event: Literal["normal", "reset", "overflow"] | None = Field(default=None, exclude_if=lambda value: value is None)


class MeterObservation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    sampled_at_s: FiniteFloat = Field(ge=0)
    quality: Literal["good", "fault", "unknown"]
    raw_unit: Literal["Hz", "mA", "V", "register"]
    raw: FiniteFloat | None = None
    counter: CounterCheckpoint | None = None
    sample_time_source: Literal["plc", "host_read"] | None = Field(default=None, exclude_if=lambda value: value is None)


class GatewayIdentity(BaseModel):
    model_config = ConfigDict(extra="forbid")
    boot_id: str = Field(min_length=1, max_length=120)
    sequence: CounterValue
    profile_fingerprint: Fingerprint


class GatewayCheckpoint(GatewayIdentity):
    sample_times: dict[MeterChannel, Annotated[FiniteFloat, Field(ge=0)]] = Field(default_factory=dict, max_length=14)
    process_times: dict[ProcessName, Annotated[FiniteFloat, Field(ge=0)]] = Field(
        default_factory=dict, max_length=8, exclude_if=lambda value: not value
    )


class PanelReceiptReference(PLCPanelIntent):
    """The complete prepared diagnostic request, not an operator authorization."""

    schema_version: Literal[1]
    purpose: Literal["diagnostic_request"]
    hardware_command: Literal[False]
    route: Literal["ble"]
    fingerprint: Fingerprint
    session_id: str = Field(min_length=1, max_length=120)
    plc_id: str = Field(min_length=1, max_length=80)
    profile_fingerprint: Fingerprint
    issued_at_s: FiniteFloat = Field(ge=0)
    expires_at_s: FiniteFloat = Field(gt=0)
    draft_fingerprint: Fingerprint | None
    setpoint_estimates: dict[Channel, dict] = Field(max_length=13)
    completed_session_liters: dict[Channel, Annotated[FiniteFloat, Field(gt=0)]] = Field(
        default_factory=dict, max_length=13, exclude_if=lambda value: not value
    )

    def fingerprint_valid(self):
        try:
            return self.fingerprint == snapshot_fingerprint(self.model_dump(mode="json", exclude={"fingerprint"}))
        except (ValueError, TypeError, RecursionError):
            return False


class GatewayPanelReceipt(BaseModel):
    model_config = ConfigDict(extra="forbid")
    request_id: str = Field(min_length=1, max_length=120, pattern=r"^[a-zA-Z0-9_-]+$")
    request_fingerprint: Fingerprint
    session_id: str = Field(min_length=1, max_length=120)
    plc_id: str = Field(min_length=1, max_length=80)
    revision: CounterValue
    received_at_s: FiniteFloat = Field(ge=0)
    status: Literal["received", "rejected"]


class GatewaySimulationRequestCapability(BaseModel):
    """Signed declaration of a non-physical PLC peer and its separate request mailbox."""

    model_config = ConfigDict(extra="forbid")
    protocol: Literal["agrinest-simulation-request-v1"]
    characteristic_uuid: Annotated[
        str, Field(pattern=r"^[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}$")
    ]


class GatewayFrame(GatewayIdentity):
    schema_version: Literal[1]
    device_id: str = Field(min_length=1, max_length=120)
    plc_id: str | None = Field(default=None, min_length=1, max_length=80, exclude_if=lambda value: value is None)
    samples: dict[MeterChannel, MeterObservation] = Field(max_length=14)
    panel_receipt: GatewayPanelReceipt | None = Field(default=None, exclude_if=lambda value: value is None)
    simulation_request_capability: GatewaySimulationRequestCapability | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    process: dict[ProcessName, ProcessReading] = Field(
        default_factory=dict, max_length=8, exclude_if=lambda value: not value
    )


class SimulationRequestTransfer(BaseModel):
    model_config = ConfigDict(extra="forbid")
    profile: EquipmentProfile
    reference: PanelReceiptReference


class WindowsBLEProbeRequest(SimulationRequestTransfer):
    simulation: bool = False


SIMULATION_REQUEST_MAX_BYTES = 16384
SIMULATION_REQUEST_PACKET_BYTES = 160
SIMULATION_REQUEST_HEADER_BYTES = 21


def simulation_request_transfer(settings: SimulationRequestTransfer, now: float | None = None) -> dict:
    """Serialize a full prepared request for an explicitly isolated PLC simulation mailbox."""
    profile, reference = settings.profile, settings.reference
    binding = profile.ble_binding
    now = time.time() if now is None else now
    if (
        binding is None
        or binding.public_key_hex is None
        or binding.simulation_request_uuid is None
        or profile.plc_id != reference.plc_id
        or profile.descriptor()["fingerprint"] != reference.profile_fingerprint
        or not reference.fingerprint_valid()
        or not reference.issued_at_s <= now < reference.expires_at_s
    ):
        raise ValueError("Signed simulation request binding and unexpired prepared reference required")
    # Keep the canonical request body used by the existing fingerprint function.
    # No caller-supplied serialized bytes, executable authorization or raw write endpoint.
    envelope = {
        "protocol": "agrinest-simulation-request-v1",
        "hardware_command": False,
        "execution_authorized": False,
        "request": reference.model_dump(mode="json"),
    }
    encoded = json.dumps(envelope, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()
    if not 1 <= len(encoded) <= SIMULATION_REQUEST_MAX_BYTES:
        raise ValueError("Simulation request exceeds maximum transfer size")
    return {
        "characteristic_uuid": binding.simulation_request_uuid,
        "envelope_hex": encoded.hex(),
        "hardware_command": False,
        "execution_authorized": False,
    }


def simulation_request_packets(envelope: bytes, fingerprint: str) -> list[bytes]:
    """Version byte, 16-byte request tag, uint16 index/count, then the payload slice."""
    if not 1 <= len(envelope) <= SIMULATION_REQUEST_MAX_BYTES:
        raise ValueError("Invalid simulation request transfer size")
    tag = bytes.fromhex(fingerprint)
    if len(tag) != 32:
        raise ValueError("Invalid simulation request fingerprint")
    capacity = SIMULATION_REQUEST_PACKET_BYTES - SIMULATION_REQUEST_HEADER_BYTES
    count = (len(envelope) + capacity - 1) // capacity
    return [
        b"\x01"
        + tag[:16]
        + index.to_bytes(2, "big")
        + count.to_bytes(2, "big")
        + envelope[index * capacity : (index + 1) * capacity]
        for index in range(count)
    ]


class GatewayProof(BaseModel):
    """Exact signed bytes, not a client assertion of authenticity."""

    model_config = ConfigDict(extra="forbid")
    payload_hex: str = Field(min_length=2, max_length=32768, pattern=r"^(?:[0-9a-f]{2})+$")
    signature_hex: str = Field(pattern=r"^[0-9a-f]{128}$")


def _unique_json_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate gateway JSON key")
        result[key] = value
    return result


def _verify_gateway_proof(public_key_hex: str, proof: GatewayProof, frame: GatewayFrame) -> bool:
    """Verify the original bytes with the declared P-256 key and bind them to the parsed frame."""
    try:
        payload = bytes.fromhex(proof.payload_hex)
        signature = bytes.fromhex(proof.signature_hex)
        key = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), bytes.fromhex(public_key_hex))
        der = encode_dss_signature(int.from_bytes(signature[:32], "big"), int.from_bytes(signature[32:], "big"))
        key.verify(der, payload, ec.ECDSA(hashes.SHA256()))
        signed_frame = GatewayFrame.model_validate(
            json.loads(payload.decode("utf-8"), object_pairs_hook=_unique_json_object)
        )
        return signed_frame == frame
    except (ValueError, InvalidSignature, RecursionError):
        return False


class GatewayReviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    profile: EquipmentProfile
    evaluated_at_s: FiniteFloat = Field(ge=0)
    frame: GatewayFrame
    previous: GatewayCheckpoint | None = None
    proof: GatewayProof | None = None
    panel_receipt_reference: PanelReceiptReference | None = None


def acid_sensor_evidence(profile, sensors, meters, now, max_age, source, max_skew=None):
    """Common C16.3 evidence review for the existing wired, gateway and preview paths."""
    module = profile.chemistry_module
    channel = profile.ph_reagent_channels.get("acid")
    names = ("ph_inlet", "ph", "temperature_inlet", "temperature")
    reasons = []
    times = []
    rows = {}
    limit = module.acid_sensor_max_skew_s if module is not None else None
    if limit is None:
        reasons.append("acid_sensor_policy_not_declared")
    elif max_skew is not None:
        limit = min(limit, max_skew)
    for name in names:
        declaration = module.sensors.get(name) if module is not None else None
        observation = sensors.get(name, {})
        value = observation.get("value")
        stamp = observation.get("sampled_at_s")
        unit = "°C" if name.startswith("temperature") else "pH"
        valid = (
            observation.get("status") == "valid"
            and observation.get("quality") == "good"
            and observation.get("unit") == unit
            and value is not None
            and stamp is not None
            and 0 <= now - stamp <= max_age
        )
        if source == "local_plc_read" and observation.get("sample_time_source") != "plc":
            valid = False
            reasons.append(f"{name}:plc_timestamp_required")
        if declaration is None:
            valid = False
            reasons.append(f"{name}:sensor_identity_or_calibration_missing")
        elif observation.get("status") == "outside_declared_calibration" or (
            valid and not declaration.minimum <= value <= declaration.maximum
        ):
            valid = False
            reasons.append(f"{name}:outside_declared_calibration")
        if not valid:
            reasons.append(f"{name}:acid_sensor_evidence_invalid")
        else:
            times.append(stamp)
        rows[name] = {
            "declaration": declaration.model_dump(mode="json") if declaration is not None else None,
            "observation": observation if valid else {**observation, "value": None, "status": "invalid_or_unverified"},
            "accepted": valid and declaration is not None,
        }
    meter_rows = {}
    for key in ("main", channel):
        calibration = profile.flowmeters.get(key)
        meter = meters.get(key, {})
        counter = meter.get("counter") or {}
        stamp = meter.get("sampled_at_s")
        counter_time = counter.get("sampled_at_s")
        if (
            calibration is None
            or calibration.meter_id is None
            or calibration.pulses_per_liter is None
            or meter.get("status") != "valid"
            or meter.get("counter_status") != "calculated_from_counter"
            or stamp is None
            or not 0 <= now - stamp <= max_age
        ):
            reasons.append(f"{key}:acid_meter_or_counter_invalid")
        else:
            times.append(stamp)
        if source == "local_plc_read" and meter.get("sample_time_source") != "plc":
            reasons.append(f"{key}:plc_timestamp_required")
        if source in ("local_plc_read", "signed_gateway_read", "supplied_gateway_frame"):
            if (
                counter_time is None
                or counter.get("quality") != "good"
                or counter.get("event") != "normal"
                or counter.get("sequence") is None
                or not 0 <= now - counter_time <= max_age
            ):
                reasons.append(f"{key}:timestamped_counter_evidence_required")
            else:
                times.append(counter_time)
        meter_rows[key or "acid"] = meter
    skew = max(times) - min(times) if times else None
    if limit is not None and skew is not None and skew > limit:
        reasons.append("acid_sensor_and_meter_skew_exceeded")
    return {
        "schema_version": 1,
        "status": "blocked" if reasons else "evidence_complete",
        "source": source,
        "profile_fingerprint": profile.descriptor()["fingerprint"],
        "module_id": module.module_id if module is not None else None,
        "sensors": rows,
        "meters": meter_rows,
        "sample_skew_s": skew,
        "maximum_skew_s": limit,
        "reasons": list(dict.fromkeys(reasons)),
        "hardware_command": False,
        "execution_authorized": False,
    }


def _gateway_process_review(settings):
    frame, binding = settings.frame, settings.profile.ble_binding
    expected = set(binding.process_sensors) if binding else set()
    reasons = []
    if set(frame.process) != expected:
        reasons.append("gateway_process_mapping_mismatch")
    if binding is None:
        return {}, reasons
    context = SimpleNamespace(
        mode_settings=ModeSettings(**{name + "_reading": value for name, value in frame.process.items()}),
        evaluated_at_s=settings.evaluated_at_s,
        max_sample_age_s=binding.max_sample_age_s,
    )
    sensors = process_observations(context)
    module = settings.profile.chemistry_module
    for name, sensor in sensors.items():
        declaration = module.sensors.get(name) if module is not None else None
        if sensor["status"] == "valid":
            value = sensor["value"]
            if name in {"ph", "ph_inlet"} and not 0 <= value <= 14 or name in {"ec", "ec_inlet"} and value < 0:
                sensor.update(status="outside_physical_range", value=None)
            elif declaration is not None and not declaration.minimum <= value <= declaration.maximum:
                sensor.update(status="outside_declared_calibration", value=None)
        if sensor["status"] != "valid":
            reasons.append(f"{name}:invalid_gateway_process_sample")
    if settings.previous is not None:
        reasons.extend(_gateway_process_continuity(settings.previous, frame))
    return sensors, reasons


def _gateway_process_continuity(checkpoint, frame):
    if set(checkpoint.process_times) != set(frame.process):
        return ["gateway_checkpoint_process_mapping_mismatch"]
    return [
        f"{name}:gateway_process_time_not_increasing"
        for name, sample in frame.process.items()
        if sample.sampled_at_s <= checkpoint.process_times[name]
    ]


def _panel_receipt_review(profile, frame, evaluated_at_s, reference, authenticated):
    receipt = frame.panel_receipt
    if receipt is None and reference is None:
        return None
    reasons = []
    binding = profile.ble_binding
    if receipt is None:
        reasons.append("panel_receipt_missing")
    elif not authenticated or binding is None:
        reasons.append("panel_receipt_signature_unverified")
    elif (
        profile.plc_id is None
        or receipt.plc_id != profile.plc_id
        or frame.plc_id != receipt.plc_id
        or not 0 <= evaluated_at_s - receipt.received_at_s <= binding.max_sample_age_s
    ):
        reasons.append("panel_receipt_identity_or_time_invalid")
    if reasons:
        return {
            "status": "blocked",
            "reasons": reasons,
            "receipt": None,
            "matched": False,
            "hardware_command": False,
        }
    if reference is None:
        status = "signed_unmatched"
    elif (
        not reference.fingerprint_valid()
        or reference.request_id != receipt.request_id
        or reference.fingerprint != receipt.request_fingerprint
        or reference.plc_id != receipt.plc_id
        or reference.session_id != receipt.session_id
        or reference.profile_fingerprint != frame.profile_fingerprint
        or not reference.issued_at_s <= receipt.received_at_s <= evaluated_at_s < reference.expires_at_s
    ):
        status = "blocked"
        reasons.append("panel_receipt_request_mismatch_or_expired")
    else:
        status = "matched_" + receipt.status
    return {
        "status": status,
        "reasons": reasons,
        "receipt": receipt.model_dump(mode="json") if not reasons else None,
        "matched": status.startswith("matched_"),
        "hardware_command": False,
    }


def review_gateway_frame(settings: GatewayReviewRequest) -> dict:
    """Check identity, exact signed bytes and continuity; never authorize hardware."""
    binding = settings.profile.ble_binding
    frame = settings.frame
    fingerprint = settings.profile.descriptor()["fingerprint"]
    reasons = []
    authenticated = False
    if binding is not None and binding.public_key_hex is not None:
        if settings.proof is None:
            reasons.append("gateway_signature_missing")
        elif not _verify_gateway_proof(binding.public_key_hex, settings.proof, frame):
            reasons.append("gateway_signature_invalid")
        else:
            authenticated = True
    elif settings.proof is not None:
        reasons.append("gateway_signing_key_missing")
    if binding is None:
        reasons.append("ble_binding_missing")
    elif frame.device_id != binding.device_id:
        reasons.append("gateway_device_mismatch")
    if settings.profile.plc_id is not None and (frame.plc_id != settings.profile.plc_id or not authenticated):
        reasons.append("gateway_plc_identity_unverified")
    if frame.profile_fingerprint != fingerprint:
        reasons.append("equipment_profile_changed")
    capability = frame.simulation_request_capability
    if capability is not None and (
        not authenticated or binding is None or capability.characteristic_uuid != binding.simulation_request_uuid
    ):
        reasons.append("simulation_request_capability_unverified")
    previous = settings.previous
    if previous is not None:
        if previous.profile_fingerprint != fingerprint:
            reasons.append("gateway_checkpoint_profile_changed")
        if previous.boot_id != frame.boot_id:
            reasons.append("gateway_boot_changed")
        elif frame.sequence <= previous.sequence:
            reasons.append("gateway_sequence_not_increasing")
        if previous.sample_times and set(previous.sample_times) != set(frame.samples):
            reasons.append("gateway_checkpoint_meter_mapping_mismatch")
    if "main" not in settings.profile.flowmeters or set(frame.samples) != set(settings.profile.flowmeters):
        reasons.append("gateway_meter_mapping_mismatch")
    if binding is not None:
        for channel, sample in frame.samples.items():
            calibration = settings.profile.flowmeters.get(channel)
            if calibration is None:
                continue
            age = settings.evaluated_at_s - sample.sampled_at_s
            if age < 0 or age > binding.max_sample_age_s:
                reasons.append(f"{channel}:invalid_sample_time")
            if (
                previous is not None
                and channel in previous.sample_times
                and sample.sampled_at_s <= previous.sample_times[channel]
            ):
                reasons.append(f"{channel}:gateway_sample_time_not_increasing")
            if sample.quality != "good" or sample.raw is None or sample.raw_unit != calibration.raw_unit:
                reasons.append(f"{channel}:invalid_sample_quality_or_unit")
                continue
            try:
                calibration.convert(sample.raw, sample.counter.count if sample.counter is not None else None)
            except (ValueError, OverflowError):
                reasons.append(f"{channel}:invalid_calibration_sample")
    sensors, process_reasons = _gateway_process_review(settings)
    reasons.extend(process_reasons)
    accepted = not reasons
    receipt_review = _panel_receipt_review(
        settings.profile, frame, settings.evaluated_at_s, settings.panel_receipt_reference, authenticated and accepted
    )
    return {
        "schema_version": 1,
        "accepted": accepted,
        **({"panel_receipt_review": receipt_review} if receipt_review is not None else {}),
        "reasons": reasons,
        "samples": frame.model_dump(mode="json")["samples"] if accepted else {},
        "process_observations": sensors if accepted else {},
        "checkpoint": {
            "boot_id": frame.boot_id,
            "sequence": frame.sequence,
            "profile_fingerprint": fingerprint,
            "sample_times": {channel: sample.sampled_at_s for channel, sample in frame.samples.items()},
            **(
                {"process_times": {name: sample.sampled_at_s for name, sample in frame.process.items()}}
                if frame.process
                else {}
            ),
        }
        if accepted
        else None,
        "device_authentication_verified": authenticated and accepted,
        "live_measurement": False,
        "hardware_command": False,
        "automatic_restart_allowed": False,
    }


class GatewayAcceptRequest(BaseModel):
    """Stateful, signed, read-only ingestion; the runtime owns time and continuity."""

    model_config = ConfigDict(extra="forbid")
    profile: EquipmentProfile
    frame: GatewayFrame
    proof: GatewayProof
    previous: GatewayCheckpoint | None = None
    recover_from_boot_id: str | None = Field(default=None, min_length=1, max_length=120)
    monitor_diagnostic: bool = False
    panel_receipt_reference: PanelReceiptReference | None = None


class GatewayHistoryEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")
    checkpoint: GatewayCheckpoint
    proof: GatewayProof
    accepted_at_s: FiniteFloat = Field(ge=0)


class GatewayHistory(BaseModel):
    model_config = ConfigDict(extra="forbid")
    schema_version: Literal[1] = 1
    retired_boots: list[Annotated[str, Field(min_length=1, max_length=120)]] = Field(
        default_factory=list, max_length=4096
    )
    recent: list[GatewayHistoryEntry] = Field(min_length=1, max_length=64)
    monitor_gap: bool = Field(default=False, exclude_if=lambda value: not value)


_gateway_history_lock = threading.RLock()


def _verify_history(history: GatewayHistory, profile: EquipmentProfile, fingerprint: str) -> None:
    """Never let structurally valid but damaged saved checkpoints weaken continuity."""
    retired = set(history.retired_boots)
    if len(retired) != len(history.retired_boots) or history.recent[-1].checkpoint.boot_id in retired:
        raise ValueError("Invalid stored gateway history; original data retained")
    previous = None
    last_accepted = None
    for entry in history.recent:
        frame = GatewayFrame.model_validate(
            json.loads(bytes.fromhex(entry.proof.payload_hex).decode("utf-8"), object_pairs_hook=_unique_json_object)
        )
        report = review_gateway_frame(
            GatewayReviewRequest(profile=profile, evaluated_at_s=entry.accepted_at_s, frame=frame, proof=entry.proof)
        )
        checkpoint = entry.checkpoint
        if (
            not report["device_authentication_verified"]
            or checkpoint.profile_fingerprint != fingerprint
            or report["checkpoint"] != checkpoint.model_dump(mode="json")
            or (last_accepted is not None and entry.accepted_at_s < last_accepted)
        ):
            raise ValueError("Invalid signed gateway history; original data retained")
        if previous is not None and (
            (previous.boot_id == checkpoint.boot_id and previous.sequence >= checkpoint.sequence)
            or (previous.boot_id != checkpoint.boot_id and previous.boot_id not in retired)
            or set(previous.process_times) != set(checkpoint.process_times)
            or any(value <= previous.process_times[key] for key, value in checkpoint.process_times.items())
            or set(previous.sample_times) != set(checkpoint.sample_times)
            or any(value <= previous.sample_times[key] for key, value in checkpoint.sample_times.items())
        ):
            raise ValueError("Invalid gateway history continuity; original data retained")
        previous, last_accepted = checkpoint, entry.accepted_at_s


def _gateway_counter_fresh_at_acceptance(counter, accepted_at, max_age):
    if counter is None or not _counter_has_evidence(counter):
        return True
    return _counter_evidence_complete(counter) and 0 <= accepted_at - counter.sampled_at_s <= max_age


def _gateway_monitor_report(settings, history, now, report):
    frame = settings.frame
    previous_frame = None
    if history:
        previous_frame = GatewayFrame.model_validate_json(bytes.fromhex(history.recent[-1].proof.payload_hex))
    same_boot = previous_frame is not None and previous_frame.boot_id == frame.boot_id
    contiguous = same_boot and frame.sequence == previous_frame.sequence + 1 and not history.monitor_gap
    max_age = settings.profile.ble_binding.max_sample_age_s
    previous = {
        name: sample.counter
        for name, sample in (previous_frame.samples.items() if previous_frame else ())
        if sample.counter is not None and contiguous
    }
    meters = review_meter_observations(
        settings.profile, frame.samples, now, settings.profile.ble_binding.max_sample_age_s, previous, previous
    )
    # The signed frame can be valid while its counter evidence is not.
    # Never bridge a failed or missing previous flow sample into a valid interval.
    for channel, meter in meters.items():
        before = previous_frame.samples.get(channel) if previous_frame is not None else None
        if before is not None and (
            before.quality != "good"
            or before.raw is None
            or before.raw_unit != settings.profile.flowmeters[channel].raw_unit
        ):
            meter.update(counter_volume_m3=None, session_volume_m3=None, counter_status="counter_evidence_invalid")
        if contiguous and not _gateway_counter_fresh_at_acceptance(
            before.counter, history.recent[-1].accepted_at_s, max_age
        ):
            meter.update(counter_volume_m3=None, session_volume_m3=None, counter_status="counter_evidence_invalid")
        meter["interval_volume_m3"] = meter.pop("session_volume_m3")
        meter["sample_time_source"] = "signed_gateway"
        if previous_frame is not None and not contiguous and meter["counter"] is not None:
            meter.update(counter_volume_m3=None, interval_volume_m3=None, counter_status="counter_discontinuity")
            meter["counter_discontinuity_kind"] = "gateway_sample_gap" if same_boot else "gateway_boot_changed"
    sensors = {
        name: {**sensor, "sample_time_source": "signed_gateway"}
        for name, sensor in report["process_observations"].items()
    }
    acid_evidence = None
    if settings.profile.ph_reagent_channels.get("acid"):
        acid_evidence = acid_sensor_evidence(settings.profile, sensors, meters, now, max_age, "signed_gateway_read")
    # The display deadline applies to usable measurements, not rejected counter evidence.
    times = [meter["sampled_at_s"] for meter in meters.values() if meter["status"] == "valid"]
    times.extend(sensor["sampled_at_s"] for sensor in sensors.values() if sensor["status"] == "valid")
    times.extend(
        sample.counter.sampled_at_s
        for name, sample in frame.samples.items()
        if meters[name]["counter_status"] == "calculated_from_counter"
        and sample.counter is not None
        and sample.counter.sampled_at_s is not None
    )
    partial = any(
        meter["status"] != "valid" or meter["counter_status"] not in ("not_declared", "calculated_from_counter")
        for meter in meters.values()
    ) or any(sensor["status"] != "valid" for sensor in sensors.values())
    partial = partial or (acid_evidence is not None and acid_evidence["status"] != "evidence_complete")
    return {
        "schema_version": 1,
        "source": "signed_gateway_read",
        "profile_fingerprint": frame.profile_fingerprint,
        "evaluated_at_s": now,
        "max_observation_age_s": max(now - value for value in times),
        "meters": meters,
        "process_observations": sensors,
        "observation_status": "partial_or_invalid" if partial else "read_complete",
        **({"acid_sensor_evidence": acid_evidence} if acid_evidence is not None else {}),
        "history_persisted": True,
        "hardware_command": False,
        "authorization": "not_authorized",
    }


def _save_gateway_history(path, history):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as stream:
            temporary = stream.name
            stream.write(history.model_dump_json())
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if temporary is not None and os.path.exists(temporary):
            os.unlink(temporary)


def _gateway_fault_diagnostic(settings, reasons, now):
    """Report only independently valid signed instantaneous evidence, without accepting the frame."""
    allowed = {
        f"{channel}:{reason}"
        for channel in settings.frame.samples
        for reason in ("invalid_sample_time", "invalid_sample_quality_or_unit", "invalid_calibration_sample")
    }
    allowed.update(f"{name}:invalid_gateway_process_sample" for name in settings.frame.process)
    binding = settings.profile.ble_binding
    if (
        not settings.monitor_diagnostic
        or not reasons
        or not set(reasons) <= allowed
        or binding is None
        or binding.public_key_hex is None
        or not _verify_gateway_proof(binding.public_key_hex, settings.proof, settings.frame)
    ):
        return None
    meters = review_meter_observations(settings.profile, settings.frame.samples, now, binding.max_sample_age_s, {}, {})
    for name, meter in meters.items():
        failures = [reason for reason in reasons if reason.startswith(name + ":")]
        if failures:
            meter.update(flow_m3_h=None, status=failures[0].split(":", 1)[1])
        meter.update(
            counter_volume_m3=None,
            session_volume_m3=None,
            interval_volume_m3=None,
            counter_status="not_available_from_rejected_frame",
            sample_time_source="signed_gateway",
        )
    sensors, _ = _gateway_process_review(
        GatewayReviewRequest(profile=settings.profile, evaluated_at_s=now, frame=settings.frame, proof=settings.proof)
    )
    for sensor in sensors.values():
        sensor["sample_time_source"] = "signed_gateway"
    valid_times = [meter["sampled_at_s"] for meter in meters.values() if meter["status"] == "valid"]
    valid_times.extend(sensor["sampled_at_s"] for sensor in sensors.values() if sensor["status"] == "valid")
    if not valid_times:
        return None
    acid_evidence = None
    if settings.profile.ph_reagent_channels.get("acid"):
        acid_evidence = acid_sensor_evidence(
            settings.profile, sensors, meters, now, binding.max_sample_age_s, "signed_gateway_fault_diagnostic"
        )
        acid_evidence["status"] = "blocked"
        acid_evidence["reasons"].append("signed_frame_rejected")
    return {
        "schema_version": 1,
        "source": "signed_gateway_fault_diagnostic",
        "profile_fingerprint": settings.frame.profile_fingerprint,
        "evaluated_at_s": now,
        "max_observation_age_s": max(now - value for value in valid_times),
        "meters": meters,
        "process_observations": sensors,
        "sensor_faults": {reason: reason for reason in dict.fromkeys(reasons)},
        **({"acid_sensor_evidence": acid_evidence} if acid_evidence is not None else {}),
        "history_persisted": False,
        "hardware_command": False,
        "authorization": "not_authorized",
    }


def accept_gateway_frame(settings: GatewayAcceptRequest) -> dict:
    """Persist signed continuity independently of the caller's diagnostic checkpoint."""
    fingerprint = settings.profile.descriptor()["fingerprint"]
    path = user_dir() / "gateway_history" / (fingerprint + ".json")
    frame = settings.frame
    with _gateway_history_lock:
        try:
            raw = path.read_text(encoding="utf-8")
        except FileNotFoundError:
            history = None
        else:
            history = GatewayHistory.model_validate(json.loads(raw, object_pairs_hook=_unique_json_object))
        previous = history.recent[-1].checkpoint if history else None
        retired = list(history.retired_boots) if history else []
        if history is not None:
            _verify_history(history, settings.profile, fingerprint)
        now = time.time()
        if history is not None and now < history.recent[-1].accepted_at_s:
            raise ValueError("Runtime clock moved backwards; gateway history retained")
        # The existing verifier remains the only signature and calibration engine.
        report = review_gateway_frame(
            GatewayReviewRequest(
                profile=settings.profile,
                evaluated_at_s=now,
                frame=frame,
                proof=settings.proof,
                panel_receipt_reference=settings.panel_receipt_reference,
            )
        )
        reasons = report["reasons"]
        if not report["device_authentication_verified"] and not reasons:
            reasons.append("gateway_signature_invalid")
        if frame.boot_id in retired:
            reasons.append("gateway_retired_boot")
        boot_changed = False
        recovery_candidates = set()
        for checkpoint in (previous, settings.previous):
            if checkpoint is None:
                continue
            if checkpoint.profile_fingerprint != fingerprint:
                reasons.append("gateway_checkpoint_profile_changed")
                continue
            if checkpoint.sample_times and set(checkpoint.sample_times) != set(frame.samples):
                reasons.append("gateway_checkpoint_meter_mapping_mismatch")
            for channel, sample in frame.samples.items():
                if channel in checkpoint.sample_times and sample.sampled_at_s <= checkpoint.sample_times[channel]:
                    reasons.append(f"{channel}:gateway_sample_time_not_increasing")
            reasons.extend(_gateway_process_continuity(checkpoint, frame))
            if checkpoint.boot_id == frame.boot_id:
                if frame.sequence <= checkpoint.sequence:
                    reasons.append("gateway_sequence_not_increasing")
            elif checkpoint.boot_id not in retired:
                boot_changed = True
                if checkpoint.sample_times:
                    recovery_candidates.add(checkpoint.boot_id)
                # A recovery needs the specific previous boot, full newer signed samples,
                # and an explicit operator request. Never reset history to recover.
                if settings.recover_from_boot_id != checkpoint.boot_id or not checkpoint.sample_times:
                    reasons.append("gateway_boot_changed")
                elif checkpoint.boot_id not in retired:
                    retired.append(checkpoint.boot_id)
        if settings.recover_from_boot_id is not None and not boot_changed:
            reasons.append("gateway_recovery_not_required")
        if len(retired) > 4096:
            reasons.append("gateway_history_capacity_exceeded")
        if reasons:
            diagnostic = _gateway_fault_diagnostic(settings, reasons, now)
            if diagnostic is not None and history is not None:
                # The last accepted checkpoint is untouched; the next interval cannot bridge this fault.
                _save_gateway_history(path, history.model_copy(update={"monitor_gap": True}))
            return {
                **report,
                "accepted": False,
                **({"diagnostic_monitor": diagnostic} if diagnostic is not None else {}),
                "reasons": list(dict.fromkeys(reasons)),
                "samples": {},
                "process_observations": {},
                "checkpoint": None,
                "device_authentication_verified": False,
                **(
                    {
                        "panel_receipt_review": _panel_receipt_review(
                            settings.profile, frame, now, settings.panel_receipt_reference, False
                        )
                    }
                    if frame.panel_receipt is not None or settings.panel_receipt_reference is not None
                    else {}
                ),
                "history_persisted": False,
                "boot_recovered": False,
                "recovery_from_boot_id": next(iter(recovery_candidates))
                if set(reasons) == {"gateway_boot_changed"} and len(recovery_candidates) == 1
                else None,
            }
        entry = GatewayHistoryEntry(
            checkpoint=GatewayCheckpoint.model_validate(report["checkpoint"]),
            proof=settings.proof,
            accepted_at_s=now,
        )
        updated = GatewayHistory(
            retired_boots=retired,
            recent=([*history.recent, entry] if history else [entry])[-64:],
        )
        _save_gateway_history(path, updated)
        receipt_review = report.get("panel_receipt_review")
        if settings.panel_receipt_reference is not None and (
            boot_changed
            or (
                receipt_review is not None
                and receipt_review["matched"]
                and history is not None
                and frame.panel_receipt.received_at_s <= history.recent[-1].accepted_at_s
            )
        ):
            report["panel_receipt_review"] = {
                "status": "blocked",
                "reasons": ["panel_receipt_boot_changed" if boot_changed else "panel_receipt_not_new_since_history"],
                "receipt": None,
                "matched": False,
                "hardware_command": False,
            }
        return {
            **report,
            "history_persisted": True,
            "monitor": _gateway_monitor_report(settings, history, now, report),
            "boot_recovered": boot_changed,
            "client_checkpoint_retired": settings.previous is not None
            and settings.previous.boot_id in retired
            and not boot_changed,
            "previous_checkpoint": previous.model_dump(mode="json") if previous else None,
        }


class SessionPreviewSettings(BaseModel):
    """Simulation/diagnostic input, not a PLC state or a trusted live measurement."""

    model_config = ConfigDict(extra="forbid")
    session_id: str = Field(min_length=1, max_length=120)
    evaluated_at_s: FiniteFloat = Field(ge=0)
    max_sample_age_s: FiniteFloat = Field(gt=0)
    max_channel_skew_s: FiniteFloat | None = Field(default=None, gt=0, exclude_if=lambda value: value is None)
    max_observation_gap_s: FiniteFloat | None = Field(default=None, gt=0, exclude_if=lambda value: value is None)
    minimum_main_flow_m3_h: FiniteFloat = Field(ge=0)
    tolerance_percent: FiniteFloat = Field(ge=0, le=100)
    communication_ok: bool
    previous_stop_latched: bool
    profile: EquipmentProfile
    profile_fingerprint: Fingerprint
    main_flow_basis: Literal["carrier", "final"]
    mode_settings: ModeSettings = Field(default_factory=ModeSettings)
    panel_intent: PLCPanelIntent | None = Field(default=None, exclude_if=lambda value: value is None)
    panel_receipt_reference: PanelReceiptReference | None = Field(default=None, exclude_if=lambda value: value is None)
    industrial_contract_fingerprint: Fingerprint | None = Field(default=None, exclude_if=lambda value: value is None)
    acid_receipt_fingerprint: Fingerprint | None = Field(default=None, exclude_if=lambda value: value is None)
    acid_capacity_fingerprint: Fingerprint | None = Field(default=None, exclude_if=lambda value: value is None)
    pumps: dict[Channel, PumpOperatingPoint] = Field(default_factory=dict, max_length=13)
    simultaneous_max_flow_l_per_h: FiniteFloat | None = Field(default=None, gt=0)
    samples: dict[MeterChannel, MeterObservation] = Field(default_factory=dict, max_length=14)
    gateway_frame: GatewayFrame | None = None
    gateway_previous: GatewayCheckpoint | None = None
    gateway_proof: GatewayProof | None = None
    counter_baselines: dict[MeterChannel, CounterCheckpoint] = Field(default_factory=dict, max_length=14)
    previous_counters: dict[MeterChannel, CounterCheckpoint] = Field(default_factory=dict, max_length=14)


def _counter_has_evidence(counter):
    return any(value is not None for value in (counter.sampled_at_s, counter.quality, counter.sequence, counter.event))


def _counter_evidence_complete(counter):
    return (
        counter.sampled_at_s is not None
        and counter.quality == "good"
        and counter.sequence is not None
        and counter.event == "normal"
    )


def _counter_volume(settings, channel, sample, calibration):
    start = settings.counter_baselines.get(channel)
    previous = settings.previous_counters.get(channel)
    current = sample.counter
    if start is None and previous is None and current is None:
        return None, "not_declared"
    if start is None or previous is None or current is None or calibration.pulses_per_liter is None:
        return None, "counter_evidence_incomplete"
    if current.event in ("reset", "overflow"):
        return None, "counter_discontinuity"
    if any(
        _counter_has_evidence(checkpoint) and not _counter_evidence_complete(checkpoint)
        for checkpoint in (start, previous)
    ):
        return None, "counter_evidence_invalid"
    if (
        start.sampled_at_s is not None
        and previous.sampled_at_s is not None
        and (
            start.sampled_at_s > previous.sampled_at_s
            or (start.sampled_at_s == previous.sampled_at_s and start != previous)
        )
    ):
        return None, "counter_discontinuity"
    has_evidence = _counter_has_evidence(current)
    had_evidence = _counter_has_evidence(previous) or _counter_has_evidence(start)
    if had_evidence and not has_evidence:
        return None, "counter_evidence_invalid"
    if has_evidence:
        if (
            current.sampled_at_s is None
            or current.quality != "good"
            or current.sequence is None
            or current.event is None
            or not 0 <= settings.evaluated_at_s - current.sampled_at_s <= settings.max_sample_age_s
        ):
            return None, "counter_evidence_invalid"
        if previous.sampled_at_s is not None and (
            current.sampled_at_s < previous.sampled_at_s
            or (current.sampled_at_s == previous.sampled_at_s and current != previous)
            or (
                previous.sequence is not None
                and current != previous
                and not plc_sequence_advances(
                    previous.sequence,
                    current.sequence,
                    previous.sampled_at_s,
                    current.sampled_at_s,
                    bool(
                        settings.profile.live_instrumentation
                        and settings.profile.live_instrumentation.timestamped
                        and settings.profile.live_instrumentation.sequence_wrap
                        and sample.sample_time_source == "plc"
                    ),
                )
            )
        ):
            return None, "counter_discontinuity"
    if not start.epoch == previous.epoch == current.epoch or not start.count <= previous.count <= current.count:
        return None, "counter_discontinuity"
    volume = (current.count - start.count) / calibration.pulses_per_liter / 1000
    if not math.isfinite(volume):
        return None, "counter_conversion_invalid"
    return volume, "calculated_from_counter"


def _counter_discontinuity_kind(settings, channel, sample):
    current = sample.counter
    previous = settings.previous_counters.get(channel)
    if current is None:
        return None
    if current.event in ("reset", "overflow"):
        return current.event
    if previous is not None and current.epoch != previous.epoch:
        return "epoch_changed"
    if previous is not None and current.count < previous.count:
        return "reset_or_overflow_unknown"
    return None


def _invalid_meter(reason, age=None, sample=None):
    return {
        "status": reason,
        "age_s": age,
        "sampled_at_s": sample.sampled_at_s if sample is not None else None,
        "sample_time_source": sample.sample_time_source if sample is not None else None,
        "quality": sample.quality if sample is not None else None,
        "raw_unit": sample.raw_unit if sample is not None else None,
        "flow_m3_h": None,
        "counter_volume_m3": None,
        "counter": None,
        "session_volume_m3": None,
        "counter_status": "unavailable",
        "counter_discontinuity_kind": None,
    }


def _meter(settings, channel):
    sample = settings.samples.get(channel)
    calibration = settings.profile.flowmeters.get(channel)
    if sample is None or calibration is None:
        return _invalid_meter("missing_meter_or_sample")
    age = settings.evaluated_at_s - sample.sampled_at_s
    if age < 0 or age > settings.max_sample_age_s:
        return _invalid_meter("invalid_sample_time", age, sample)
    if sample.quality != "good" or sample.raw is None or sample.raw_unit != calibration.raw_unit:
        return _invalid_meter("invalid_sample_quality_or_unit", age, sample)
    try:
        converted = calibration.convert(sample.raw)
    except (ValueError, OverflowError):
        return _invalid_meter("invalid_calibration_sample", age, sample)
    try:
        volume, counter_status = _counter_volume(settings, channel, sample, calibration)
        counter_total = (
            calibration.convert(sample.raw, sample.counter.count)["counter_volume_m3"]
            if counter_status == "calculated_from_counter"
            else None
        )
    except (ValueError, OverflowError):
        volume, counter_total, counter_status = None, None, "counter_conversion_invalid"
    return {
        "status": "valid",
        "age_s": age,
        "sampled_at_s": sample.sampled_at_s,
        "sample_time_source": sample.sample_time_source,
        "quality": sample.quality,
        "raw_unit": sample.raw_unit,
        "flow_m3_h": converted["flow_m3_h"],
        "counter_volume_m3": counter_total,
        "counter": sample.counter.model_dump(mode="json") if sample.counter is not None else None,
        "session_volume_m3": volume,
        "counter_status": counter_status,
        "counter_discontinuity_kind": _counter_discontinuity_kind(settings, channel, sample),
    }


def review_meter_observations(profile, samples, now, max_age, baseline, previous):
    """Reuse the session meter validator for recipe-independent observation."""
    context = SimpleNamespace(
        profile=profile,
        samples=samples,
        evaluated_at_s=now,
        max_sample_age_s=max_age,
        counter_baselines=baseline,
        previous_counters=previous,
    )
    result = {}
    for channel, calibration in profile.flowmeters.items():
        meter = _meter(context, channel)
        meter["channel_id"] = channel
        meter["meter_id"] = calibration.meter_id
        meter["meter_model"] = calibration.model
        meter["flow_unit"] = "m³/h"
        meter["volume_unit"] = "m³"
        result[channel] = meter
    return result


def _compare(channel, actual_m3_h, target, tolerance):
    actual = actual_m3_h * 1000
    difference = actual - target
    percent = 100 * (difference / target) if target > 0 else None
    if not all(math.isfinite(value) for value in (actual, difference)) or (
        percent is not None and not math.isfinite(percent)
    ):
        raise ValueError(f"Nonfinite comparison for channel {channel}")
    within = (
        actual == 0
        if percent is None
        else abs(percent) <= tolerance or math.isclose(abs(percent), tolerance, rel_tol=1e-12, abs_tol=1e-12)
    )
    return {
        "channel_id": channel,
        "actual_l_per_h": actual,
        "target_l_per_h": target,
        "difference_l_per_h": difference,
        "difference_percent": percent,
        "status": "within_tolerance" if within else ("under_injection" if difference < 0 else "over_injection"),
    }


def _session_material_amounts(plan, meters, settings, fingerprint):
    """Calculated product quantities, not a sensor measurement of dissolved ions."""
    if plan["mode"] == "direct":
        return {"direct": {"status": "not_applicable_finished_solution", "materials": []}}
    result = {}
    identity_changed = {
        name for finding in plan["findings"] if finding["code"] == "material_changed" for name in finding["materials"]
    }
    for tank in plan["tanks"]:
        channel = tank["id"]
        meter = meters[channel]
        prepared = tank.get("prepared")
        volume = meter["session_volume_m3"]
        materials = []
        if not settings.communication_ok or settings.profile_fingerprint != fingerprint:
            status = "observation_context_invalid"
        elif meter["counter_status"] != "calculated_from_counter" or volume is None:
            status = "counter_volume_unavailable"
        elif prepared is None:
            status = "prepared_concentration_not_declared"
        elif any(item["name"] in identity_changed for item in tank["ingredients"]):
            status = "material_identity_changed"
        else:
            status = "calculated_from_declared_concentration_and_counter"
            for item in tank["ingredients"]:
                concentration = prepared["amounts_per_l"][item["name"]]
                amount = concentration * (volume * 1000)
                if not math.isfinite(amount):
                    status = "nonfinite_product_amount"
                    materials = []
                    break
                materials.append(
                    {
                        "name": item["name"],
                        "concentration_per_l": concentration,
                        "amount": amount,
                        "unit": item["unit"],
                    }
                )
        result[channel] = {"status": status, "materials": materials}
    return result


def _proportional_contract(settings, meters, targets, reasons):
    """Recipe-derived ratio data for a local PLC, never an executable program."""
    if reasons or targets is None or settings.mode_settings.mode != "proportional":
        return None
    main_flow = meters["main"]["flow_m3_h"]
    if main_flow is None or main_flow <= 0:
        return None
    capacity = targets["simultaneous_capacity"]
    factor = targets["input_flow_l_per_h"] / targets["final_flow_l_per_h"] / 1000
    return {
        "schema_version": 1,
        "preparation_fingerprint": targets["controller_draft"]["preparation_fingerprint"],
        "equipment_profile_fingerprint": settings.profile_fingerprint,
        "main_flow_basis": settings.main_flow_basis,
        "main_flow_m3_h": main_flow,
        "minimum_main_flow_m3_h": settings.minimum_main_flow_m3_h,
        "calibrated_main_flow_min_m3_h": capacity["min_final_flow_l_per_h"] * factor
        if capacity["min_final_flow_l_per_h"] is not None
        else None,
        "calibrated_main_flow_max_m3_h": capacity["max_final_flow_l_per_h"] * factor
        if capacity["max_final_flow_l_per_h"] is not None
        else None,
        "shared_capacity_l_per_h": capacity["declared_max_flow_l_per_h"],
        "channels": {
            row["channel_id"]: {
                "target_l_per_m3_main": row["required_flow_l_per_h"] / main_flow,
                "target_l_per_h": row["required_flow_l_per_h"],
                "required_liters": row["required_liters"],
                "available_liters": row["available_liters"],
                "operating_point": row["operating_point"],
            }
            for row in targets["channels"]
        },
        "control_location": "local_plc_required",
        "requires_independent_plc_safety_acceptance": True,
        "hardware_command": False,
        "authorization": "not_authorized",
    }


def _session_feedback(settings, meters, targets, comparisons, reasons):
    """Read-only flow feedback, preserving the source recipe identity."""
    main = meters["main"]["flow_m3_h"]
    valid = not reasons and targets is not None
    rows = {}
    for row in comparisons if valid else ():
        channel = row["channel_id"]
        rows[channel] = {
            **row,
            "target_l_per_m3_main": row["target_l_per_h"] / main if main else None,
            "actual_l_per_m3_main": row["actual_l_per_h"] / main if main else None,
            "sampled_at_s": meters[channel]["sampled_at_s"],
            "main_sampled_at_s": meters["main"]["sampled_at_s"],
            "consecutive_deviation_samples": int(row["status"] != "within_tolerance"),
            "observed_deviation_duration_s": 0.0,
            "sample_skew_s": abs(meters[channel]["sampled_at_s"] - meters["main"]["sampled_at_s"]),
        }
    context_valid = (
        settings.communication_ok and settings.profile_fingerprint == settings.profile.descriptor()["fingerprint"]
    )
    volumes = {
        channel: {
            "volume_m3": meter["session_volume_m3"] if context_valid else None,
            "counter_status": meter["counter_status"] if context_valid else "observation_context_invalid",
            "sampled_at_s": meter["sampled_at_s"],
            "counter_sampled_at_s": meter["counter"].get("sampled_at_s") if meter["counter"] is not None else None,
            "volume_unit": "m³",
        }
        for channel, meter in meters.items()
    }
    if context_valid and targets is not None:
        for target in targets["channels"]:
            channel = target["channel_id"]
            opening = target["available_liters"]
            cumulative = volumes[channel]["volume_m3"]
            if opening is not None and cumulative is not None:
                volumes[channel]["remaining_inventory_liters"] = max(0.0, opening - 1000 * cumulative)
                volumes[channel]["inventory_shortfall_liters"] = max(0.0, 1000 * cumulative - opening)
    status = "unavailable"
    if valid and rows:
        status = (
            "within_tolerance" if all(row["status"] == "within_tolerance" for row in rows.values()) else "deviation"
        )
    return {
        "session_id": settings.session_id,
        "evaluated_at_s": settings.evaluated_at_s,
        "main_flow_m3_h": main if valid else None,
        "main_flow_basis": settings.main_flow_basis,
        "preparation_fingerprint": targets["controller_draft"]["preparation_fingerprint"] if valid else None,
        "channels": rows,
        "session_volumes": volumes,
        "status": status,
        "stability": "not_established_from_single_sample",
        "consecutive_within_tolerance_samples": int(status == "within_tolerance"),
        "observed_within_tolerance_duration_s": 0.0,
        "control_location": "local_plc_required",
        "hardware_command": False,
    }


def extend_feedback_history(report, previous, max_gap_s):
    """Count only independently newer, coherent, consecutive measured observations."""
    current = report["feedback"]
    if previous is None or report["stop_required"] or previous["stop_required"]:
        return
    before = previous["feedback"]
    gap = current["evaluated_at_s"] - before["evaluated_at_s"]
    if (
        not 0 < gap <= max_gap_s
        or not current["channels"]
        or set(current["channels"]) != set(before["channels"])
        or current["preparation_fingerprint"] != before["preparation_fingerprint"]
        or current["session_id"] != before["session_id"]
        or report["equipment_profile_fingerprint"] != previous["equipment_profile_fingerprint"]
        or current["main_flow_basis"] != before["main_flow_basis"]
    ):
        return
    if any(
        not 0 < row["sampled_at_s"] - before["channels"][channel]["sampled_at_s"] <= max_gap_s
        or not 0
        < row["main_sampled_at_s"] - before["channels"][channel].get("main_sampled_at_s", math.inf)
        <= max_gap_s
        for channel, row in current["channels"].items()
    ):
        return
    coherent_elapsed = gap
    for channel, row in current["channels"].items():
        prior = before["channels"][channel]
        elapsed = min(
            row["sampled_at_s"] - prior["sampled_at_s"], row["main_sampled_at_s"] - prior["main_sampled_at_s"]
        )
        coherent_elapsed = min(coherent_elapsed, elapsed)
        if row["status"] == prior["status"] and row["status"] != "within_tolerance":
            row["consecutive_deviation_samples"] = prior.get("consecutive_deviation_samples", 1) + 1
            row["observed_deviation_duration_s"] = prior.get("observed_deviation_duration_s", 0) + elapsed
    if current["status"] == before["status"] == "within_tolerance":
        current["consecutive_within_tolerance_samples"] = before.get("consecutive_within_tolerance_samples", 1) + 1
        current["observed_within_tolerance_duration_s"] = (
            before.get("observed_within_tolerance_duration_s", 0) + coherent_elapsed
        )
        current["stability"] = "two_consecutive_samples_within_tolerance"
    elif current["status"] == "deviation":
        current["stability"] = "deviation_observed"


def _feedback_sample_skew(settings, meters):
    if settings.max_channel_skew_s is None:
        return []
    valid = [meter["sampled_at_s"] for meter in meters.values() if meter["status"] == "valid"]
    reasons = []
    if len(valid) == len(meters) and max(valid) - min(valid) > settings.max_channel_skew_s:
        reasons.append("channel_sample_skew_exceeds_declared_limit")
    counter_times = [
        meter["counter"]["sampled_at_s"]
        for meter in meters.values()
        if meter["counter_status"] == "calculated_from_counter" and meter["counter"].get("sampled_at_s") is not None
    ]
    if counter_times and max(valid + counter_times) - min(valid + counter_times) > settings.max_channel_skew_s:
        reasons.append("counter_sample_skew_exceeds_declared_limit")
    return reasons


def _fixed_nominal_flow_review_only(targets):
    """Allow residual-budget review only for nominal flow-capacity findings."""
    allowed = {
        "equipment_or_inventory_review",
        "simultaneous_capacity_exceeded",
        "no_common_calibrated_flow_range",
    }
    if not targets["channels"] or not set(targets["findings"]) <= allowed:
        return False
    return all(set(row["findings"]) <= {"outside_declared_flow_range"} for row in targets["channels"])


def _industrial_acid_handoff(plan):
    """Expose the upstream inventory; never deduct or estimate another acid dose."""
    accounting = plan["delivery"].get("acid_accounting")
    final = plan.get("final_solution") or {}
    balance = final.get("contribution_balance") or {}
    adjusters = {name: row for name, row in balance.get("material_sources", {}).items() if row["role"] == "ph_adjuster"}
    if accounting is None and not adjusters:
        return None
    return {
        "status": "requires_upstream_review"
        if accounting is None or accounting["requires_review"] or not balance.get("balanced")
        else "upstream_inventory_reconciled",
        "accounting": accounting,
        "adjusters": adjusters,
        "nutrient_contribution_mg_per_l": {
            key: row["ph_adjuster_contribution_mg_per_l"]
            for key, row in balance.get("elements", {}).items()
            if row["ph_adjuster_contribution_mg_per_l"]
        },
        "additional_acid_dose_authorized": False,
        "basis": "upstream_recipe_inventory_not_new_dose",
    }


def _acid_capacity_review(plan, settings, meters, gateway, observation_reasons):
    """C16.2: diagnostic hydraulic review of the received volume; never dispatch."""
    receipt = plan["delivery"].get("acid_receipt") or {}
    profile = settings.profile
    channel = profile.ph_reagent_channels.get("acid")
    reagent = profile.ph_reagents.get("acid")
    calibration = profile.pumps.get(channel)
    curve = profile.pump_curves.get(channel)
    plate = profile.pump_nameplates.get(channel)
    main = meters.get("main", _invalid_meter("missing_meter_or_sample"))
    acid = meters.get(channel, _invalid_meter("missing_meter_or_sample"))
    pressure = settings.mode_settings.pressure_reading
    planned = receipt.get("independent_dose_liters")
    carrier = receipt.get("carrier_liters")
    reasons = []
    flow = duration = ratio = measured = remaining = available = candidate = None
    if receipt.get("status") != "received":
        reasons.append("acid_receipt_unavailable")
    else:
        try:
            verify_prepared_acid_receipt(plan, settings.acid_receipt_fingerprint)
        except ValueError:
            reasons.append("acid_receipt_confirmation_required")
    if receipt.get("route") in ("zero", "direct_preparation") and not reasons:
        unexpected = (acid.get("flow_m3_h") or 0) > 0 or (acid.get("session_volume_m3") or 0) > 0
        if unexpected:
            reasons.append("unexpected_acid_delivery_for_zero_dose")
        if channel is not None and (
            acid.get("status") != "valid" or acid.get("counter_status") != "calculated_from_counter"
        ):
            reasons.append("zero_dose_acid_observation_unverified")
        if channel is not None and (not settings.communication_ok or settings.previous_stop_latched):
            reasons.append("acid_session_stopped_or_disconnected")
        return {
            "status": "blocked" if reasons else "no_independent_dose",
            "channel": channel,
            "nominal_flow_l_per_h": 0.0,
            "planned_liters": 0.0,
            "reasons": reasons,
            "proposal": None,
            "diagnostic_confirmed": False,
            "plc_acknowledged": False,
            "hardware_command": False,
            "execution_authorized": False,
        }
    if receipt.get("route") != "independent" or not planned or not carrier:
        reasons.append("acid_independent_volume_unavailable")
    mode = settings.mode_settings
    if settings.main_flow_basis != "carrier" or mode.channel_targets is not None:
        reasons.append("acid_requires_unchanged_carrier_basis")
    if mode.mode != "proportional" or mode.ec_adjustment is not None or mode.industrial_review:
        reasons.append("acid_capacity_requires_separate_proportional_diagnostic")
    if "mixed_gateway_process_observations" in observation_reasons:
        reasons.append("mixed_gateway_process_observations")
    if settings.gateway_frame is not None and (
        profile.ble_binding is None or "pressure" not in profile.ble_binding.process_sensors
    ):
        reasons.append("acid_signed_pressure_required")
    reasons.extend(process_guard(settings, mode, {"main": main, channel: acid}))
    if not settings.communication_ok or settings.previous_stop_latched:
        reasons.append("acid_session_stopped_or_disconnected")
    if profile.descriptor()["fingerprint"] != settings.profile_fingerprint:
        reasons.append("equipment_profile_changed")
    if settings.gateway_frame is not None and (gateway is None or not gateway["accepted"]):
        reasons.append("acid_gateway_evidence_invalid")
    if channel is None or channel in {tank["id"] for tank in plan["tanks"]}:
        reasons.append("dedicated_acid_channel_required")
    declaration = receipt.get("product") or {}
    density = declaration.get("density_g_ml")
    concentration = declaration.get("concentration_wt_percent")
    if (
        reagent is None
        or reagent.chemical != declaration.get("chemical")
        or density is None
        or concentration is None
        or reagent.density_kg_l is None
        or not math.isclose(reagent.density_kg_l, density, rel_tol=1e-6)
        or not math.isclose(reagent.concentration_wt_percent, concentration, rel_tol=1e-6)
    ):
        reasons.append("acid_product_declaration_mismatch_or_unsupported")
    if calibration is None or curve is None:
        reasons.append("acid_pump_calibration_required")
    if plate is None or not plate.model or not plate.motor_model or not plate.drive_type:
        reasons.append("acid_pump_motor_drive_identity_required")
    if not all(
        profile.flowmeters.get(key) is not None
        and profile.flowmeters[key].pulses_per_liter is not None
        and profile.flowmeters[key].meter_id is not None
        for key in ("main", channel)
    ):
        reasons.append("acid_independent_meter_identity_and_counter_required")
    if any(
        meter.get("status") != "valid" or meter.get("counter_status") != "calculated_from_counter"
        for meter in (main, acid)
    ):
        reasons.append("acid_flow_and_counter_evidence_required")
    main_flow = main.get("flow_m3_h")
    if main_flow is None or main_flow <= settings.minimum_main_flow_m3_h or main_flow <= 0:
        reasons.append("insufficient_main_flow")
    elif planned and carrier and receipt.get("route") == "independent":
        ratio = planned / carrier * 1000
        duration = carrier / (main_flow * 1000)
        flow = ratio * main_flow
        if not all(math.isfinite(value) and value > 0 for value in (ratio, duration, flow)):
            ratio = duration = flow = None
            reasons.append("acid_invalid_hydraulic_target")
    if acid.get("counter_status") == "calculated_from_counter":
        measured = acid["session_volume_m3"] * 1000
        if planned is not None:
            remaining = max(0.0, planned - measured)
            if measured >= planned:
                reasons.append("acid_session_dose_exhausted")
    remaining_carrier_duration_s = None
    if main.get("counter_status") == "calculated_from_counter" and carrier is not None:
        remaining_carrier = max(0.0, carrier - main["session_volume_m3"] * 1000)
        if remaining_carrier == 0:
            reasons.append("acid_carrier_batch_complete")
        elif main_flow is not None and main_flow > 0:
            seconds = remaining_carrier / main_flow * 3.6
            if math.isfinite(seconds) and seconds > 0:
                remaining_carrier_duration_s = seconds
            else:
                reasons.append("acid_remaining_carrier_duration_invalid")
    if reagent is not None:
        available = reagent.available_liters
    if available is None or measured is None:
        reasons.append("acid_inventory_unverified")
    elif planned is not None and (available < planned or measured >= available):
        reasons.append("acid_inventory_insufficient_or_exhausted")
    if calibration is not None and acid.get("flow_m3_h") is not None:
        actual_flow = acid["flow_m3_h"] * 1000
        if not math.isfinite(actual_flow) or actual_flow > calibration.max_flow_l_per_h:
            reasons.append("acid_observed_flow_exceeds_pump_range")
    if pressure is None or not pressure.fresh(settings, "bar") or pressure.value < 0:
        reasons.append("acid_measured_pressure_required")
    elif calibration is not None and curve is not None and flow is not None:
        if not calibration.min_flow_l_per_h <= flow <= calibration.max_flow_l_per_h:
            reasons.append("acid_flow_outside_pump_range")
        else:
            try:
                value = curve.interpolate(flow, pressure.value)
                if plate is not None and (
                    (curve.unit == "Hz" and plate.rated_frequency_hz is not None and value > plate.rated_frequency_hz)
                    or (curve.unit == "rpm" and plate.rated_speed_rpm is not None and value > plate.rated_speed_rpm)
                ):
                    reasons.append("acid_setpoint_exceeds_motor_nameplate")
                else:
                    candidate = {"value": value, "unit": curve.unit}
            except ValueError:
                reasons.append("acid_pressure_or_curve_outside_calibration")
    if settings.max_channel_skew_s is None:
        reasons.append("acid_sample_skew_limit_required")
    elif pressure is not None and all(meter.get("sampled_at_s") is not None for meter in (main, acid)):
        times = [pressure.sampled_at_s, main["sampled_at_s"], acid["sampled_at_s"]]
        if max(times) - min(times) > settings.max_channel_skew_s:
            reasons.append("acid_hydraulic_samples_not_coherent")
    shared = profile.simultaneous_max_flow_l_per_h
    total = None
    if shared is None or settings.simultaneous_max_flow_l_per_h not in (None, shared):
        reasons.append("acid_shared_capacity_unverified")
    elif flow is not None and duration is not None:
        try:
            total = math.fsum([flow, *(tank["dose_ml"] / 1000 / duration for tank in plan["tanks"])])
            if not math.isfinite(total) or total > shared:
                reasons.append("acid_shared_capacity_exceeded")
        except (ValueError, OverflowError):
            reasons.append("acid_shared_capacity_exceeded")
    proposal = None
    if not reasons and candidate is not None:
        body = {
            "schema_version": 1,
            "kind": "acid_hydraulic_diagnostic",
            "session_id": settings.session_id,
            "acid_receipt_fingerprint": receipt["fingerprint"],
            "equipment_profile_fingerprint": settings.profile_fingerprint,
            "channel": channel,
            "evaluated_at_s": settings.evaluated_at_s,
            "main_sample": main,
            "acid_sample": acid,
            "pressure": pressure.model_dump(mode="json"),
            "nominal_flow_l_per_h": flow,
            "planned_liters": planned,
            "remaining_liters": remaining,
            "remaining_carrier_duration_s": remaining_carrier_duration_s,
            "setpoint_review": candidate,
            "hardware_command": False,
            "execution_authorized": False,
        }
        proposal = {**body, "fingerprint": snapshot_fingerprint(body)}
    confirmed = proposal is not None and settings.acid_capacity_fingerprint == proposal["fingerprint"]
    return {
        "status": "blocked" if reasons else "diagnostic_confirmed" if confirmed else "diagnostic_candidate",
        "channel": channel,
        "planned_liters": planned,
        "nominal_flow_l_per_h": flow,
        "ratio_l_per_m3_carrier": ratio,
        "duration_h": duration,
        "remaining_carrier_duration_s": remaining_carrier_duration_s,
        "measured_liters": measured,
        "remaining_liters": remaining,
        "opening_inventory_liters": available,
        "acid_meter_observation": acid,
        "shared_required_l_per_h": total,
        "shared_capacity_l_per_h": shared,
        "proposal": proposal,
        "diagnostic_confirmed": confirmed,
        "plc_acknowledged": False,
        "reasons": reasons,
        "hardware_command": False,
        "execution_authorized": False,
    }


def _acid_pump_review(plan, settings, meters, gateway):
    """Read-only sizing evidence for a dedicated acid channel, not an executable setpoint."""
    receipt = plan["delivery"].get("acid_receipt") or {}
    handoff = _industrial_acid_handoff(plan)
    profile = settings.profile
    channel = profile.ph_reagent_channels.get("acid")
    reagent = profile.ph_reagents.get("acid")
    result = {
        "status": "blocked",
        "channel": channel,
        "target_ph": receipt.get("target_ph"),
        "planned_liters": receipt.get("independent_dose_liters"),
        "acid_receipt_fingerprint": receipt.get("fingerprint"),
        "nominal_flow_l_per_h": None,
        "measured_liters": None,
        "hardware_command": False,
        "execution_authorized": False,
        "reasons": [],
    }
    reasons = result["reasons"]
    try:
        verify_prepared_acid_receipt(plan, settings.acid_receipt_fingerprint)
    except ValueError:
        reasons.append("acid_receipt_confirmation_required")
    if not settings.communication_ok or settings.previous_stop_latched:
        reasons.append("acid_session_stopped_or_disconnected")
    if settings.profile_fingerprint != profile.descriptor()["fingerprint"]:
        reasons.append("equipment_profile_changed")
    if settings.gateway_frame is not None and (gateway is None or not gateway["accepted"]):
        reasons.append("acid_gateway_evidence_invalid")
    if (
        not plan["complete"]
        or not plan["exportable"]
        or not handoff
        or handoff["status"] != "upstream_inventory_reconciled"
    ):
        reasons.append("acid_requires_upstream_recipe_reconciliation")
    if plan["mode"] == "direct" or settings.main_flow_basis != "carrier":
        reasons.append("acid_not_a_separate_carrier_stream")
    if channel is None or reagent is None or channel in {tank["id"] for tank in plan["tanks"]}:
        reasons.append("dedicated_acid_channel_required")
    declaration = receipt.get("product") or {}
    density = declaration.get("density_g_ml")
    concentration = declaration.get("concentration_wt_percent")
    if (
        reagent is None
        or reagent.chemical != declaration.get("chemical")
        or density is None
        or concentration is None
        or reagent.density_kg_l is None
        or not math.isclose(reagent.density_kg_l, density, rel_tol=1e-6)
        or not math.isclose(reagent.concentration_wt_percent, concentration, rel_tol=1e-6)
    ):
        reasons.append("acid_product_declaration_mismatch_or_unsupported")
    if receipt.get("route") != "independent" or not receipt.get("independent_dose_liters"):
        reasons.append("acid_separate_volume_unreconciled")
    main = meters.get("main", {})
    acid = meters.get(channel, {})
    if any(
        row.get("status") != "valid" or row.get("counter_status") != "calculated_from_counter" for row in (main, acid)
    ):
        reasons.append("acid_flow_and_counter_evidence_required")
    mode = settings.mode_settings
    observations = process_observations(settings)
    required = ("ph_inlet", "ph", "temperature_inlet", "temperature")
    result["observations"] = {key: observations.get(key) for key in required}
    timestamps = []
    for key in required:
        reading = getattr(mode, key + "_reading")
        limit = getattr(mode, key + "_limit")
        valid = observations.get(key, {}).get("status") == "valid"
        if not valid or limit is None or not limit.contains(reading.value):
            reasons.append(f"{key}:acid_sensor_or_limit_invalid")
        elif key.startswith("temperature") and not 5 <= reading.value <= 45:
            reasons.append(f"{key}:acid_temperature_outside_model_range")
        else:
            timestamps.append(reading.sampled_at_s)
    if settings.max_channel_skew_s is None:
        reasons.append("acid_sample_skew_limit_required")
    elif len(timestamps) == 4 and main.get("status") == acid.get("status") == "valid":
        timestamps.extend((main["sampled_at_s"], acid["sampled_at_s"]))
        if max(timestamps) - min(timestamps) > settings.max_channel_skew_s:
            reasons.append("acid_samples_not_coherent")
    if settings.gateway_frame is not None:
        binding = profile.ble_binding
        if binding is None or not set(required) <= set(binding.process_sensors):
            reasons.append("acid_signed_four_sensor_mapping_required")
    if not reasons:
        result["measured_liters"] = acid["session_volume_m3"] * 1000
        result["status"] = "inventory_reviewed_no_command"
    return result


def _industrial_contract(plan, settings, acid_handoff=None):
    mode = settings.mode_settings
    policy = mode.model_dump(
        exclude={
            name + "_reading"
            for name in ("ec", "ec_inlet", "ph", "ph_inlet", "pressure", "level", "temperature", "temperature_inlet")
        }
    )
    if mode.ec_adjustment is not None:
        policy["ec_adjustment"] = mode.ec_adjustment.model_dump(exclude={"previous_multiplier", "last_change_at_s"})
    body = {
        "schema_version": 1,
        "preparation_fingerprint": snapshot_fingerprint(preparation_snapshot(plan)),
        "profile_fingerprint": settings.profile.descriptor()["fingerprint"],
        "session_id": settings.session_id,
        "main_flow_basis": settings.main_flow_basis,
        "mode_policy": policy,
        "pumps": {key: value.model_dump(mode="json") for key, value in settings.pumps.items()},
        "simultaneous_max_flow_l_per_h": settings.simultaneous_max_flow_l_per_h,
        "max_sample_age_s": settings.max_sample_age_s,
        "max_channel_skew_s": settings.max_channel_skew_s,
        "max_observation_gap_s": settings.max_observation_gap_s,
        "minimum_main_flow_m3_h": settings.minimum_main_flow_m3_h,
        "tolerance_percent": settings.tolerance_percent,
        "hardware_command": False,
    }
    if acid_handoff is not None:
        body["acid_handoff"] = acid_handoff
    return {**body, "fingerprint": snapshot_fingerprint(body)}


def _industrial_profile_reasons(settings, channels):
    """Review declared installation readiness, not a physical or execution authorization."""
    profile = settings.profile
    reasons = []
    reserved = set(profile.ph_reagent_channels.values())
    required = {"main", *channels, *reserved}
    if not required <= set(profile.flowmeters):
        reasons.append("industrial_flowmeter_mapping_incomplete")
    if not set(channels) <= set(profile.pumps):
        reasons.append("industrial_pump_mapping_incomplete")
    if not set(channels) <= set(profile.pump_curves):
        reasons.append("industrial_pump_curve_mapping_incomplete")
    if profile.chemistry_module is None:
        reasons.append("industrial_chemistry_module_declaration_required")
    if profile.transport in ("modbus_tcp", "modbus_rtu") and settings.gateway_frame is None:
        instruments = profile.live_instrumentation
        if profile.wired_endpoint is None or instruments is None:
            reasons.append("industrial_wired_instrumentation_required")
        elif (
            not instruments.timestamped
            or not {"ec", "ec_inlet", "ph", "ph_inlet"} <= set(instruments.process)
            or not required <= set(instruments.counters)
        ):
            reasons.append("industrial_timestamped_four_sensors_and_counters_required")
    elif profile.ble_binding is not None or profile.transport == "ble_gateway":
        binding = profile.ble_binding
        if (
            binding is None
            or binding.public_key_hex is None
            or not {"ec", "ec_inlet", "ph", "ph_inlet"} <= set(binding.process_sensors)
            or settings.gateway_frame is None
        ):
            reasons.append("industrial_signed_four_sensor_gateway_required")
    else:
        reasons.append("industrial_equipment_profile_required")
    return reasons


def _session_delivery_plan(plan, mode):
    """Keep preparation immutable and conserve final volume for operator-entered targets."""
    values = mode.channel_targets
    if values is None:
        return plan, None
    if mode.mode not in {"proportional", "fixed_session"} or plan["mode"] == "direct":
        raise ValueError("Independent stock targets require proportional or fixed-session concentrate delivery")
    ids = {tank["id"] for tank in plan["tanks"]}
    if (
        not plan["exportable"]
        or set(values) != ids
        or any(item["assignment"] not in ids for item in plan["ingredients"])
    ):
        raise ValueError("Supply all active stock channels of a complete pump-delivered recipe")
    volume = plan["liters"]
    if mode.mode == "proportional":
        carrier = volume / (1 + math.fsum(values.values()) / 1000)
        required = {key: carrier * (ratio / 1000) for key, ratio in values.items()}
    else:
        required = values
        carrier = volume - math.fsum(required.values())
    if not math.isfinite(carrier) or carrier <= 0:
        raise ValueError("Stock volumes must leave positive carrier water")
    tanks = [{**tank, "dose_ml": required[tank["id"]] * 1000} for tank in plan["tanks"]]
    materials = [
        {
            "name": item["name"],
            "unit": item["unit"],
            "recipe_amount": item["recipe_amount"],
            "session_amount": required[item["assignment"]] * item["stock_amount_per_l"],
        }
        for item in plan["ingredients"]
    ]
    review = {
        "input_unit": "L/m3 carrier" if mode.mode == "proportional" else "L/session",
        "carrier_liters": carrier,
        "stock_liters": required,
        "materials": materials,
    }
    original = plan["final_solution"]
    scale = carrier / plan["delivery"]["carrier_water_liters"]
    projected = {key: value * scale for key, value in original["water_elements_mg_per_l"].items()}
    sources = original["contribution_balance"]["material_sources"]
    for row in materials:
        for key, value in sources[row["name"]]["contribution_mg_per_l"].items():
            projected[key] = projected.get(key, 0) + value * row["session_amount"] / row["recipe_amount"]
    if not all(math.isfinite(value) for value in projected.values()):
        raise ValueError("Non-finite operator delivery projection")
    review["projected_elements_mg_per_l"] = projected
    review["difference_from_recipe_mg_per_l"] = {
        key: projected.get(key, 0) - original["elements_mg_per_l"].get(key, 0)
        for key in projected.keys() | original["elements_mg_per_l"].keys()
    }
    review["water_calculation_provisional"] = original["water_calculation_provisional"]
    delivery = {
        **plan["delivery"],
        "carrier_water_liters": carrier,
        "stock_injected_liters": math.fsum(required.values()),
    }
    return {**plan, "tanks": tanks, "delivery": delivery, "final_solution": None}, review


def preview_injection_session(plan, settings: SessionPreviewSettings):
    """Reuse the existing injection planner; never issue or authorize a command."""
    acid_handoff = _industrial_acid_handoff(plan) if settings.mode_settings.industrial_review else None
    plan, operator_review = _session_delivery_plan(plan, settings.mode_settings)
    direct = plan["mode"] == "direct"
    expected_basis = "final" if direct else "carrier"
    channels = ["direct"] if direct else [tank["id"] for tank in plan["tanks"]]
    reasons = []
    gateway = None
    if settings.gateway_frame is not None:
        if settings.samples:
            raise ValueError("Choose supplied samples or a gateway frame, not both")
        gateway = review_gateway_frame(
            GatewayReviewRequest(
                profile=settings.profile,
                evaluated_at_s=settings.evaluated_at_s,
                frame=settings.gateway_frame,
                previous=settings.gateway_previous,
                proof=settings.gateway_proof,
                panel_receipt_reference=settings.panel_receipt_reference,
            )
        )
        reasons.extend(gateway["reasons"])
        samples = settings.gateway_frame.samples if gateway["accepted"] else {}
        mode = settings.mode_settings
        if settings.profile.ble_binding and settings.profile.ble_binding.process_sensors:
            names = settings.profile.ble_binding.process_sensors
            if any(getattr(mode, name + "_reading") is not None for name in names):
                reasons.append("mixed_gateway_process_observations")
            mode = mode.model_copy(
                update={
                    name + "_reading": settings.gateway_frame.process.get(name) if gateway["accepted"] else None
                    for name in names
                }
            )
        settings = settings.model_copy(update={"samples": samples, "mode_settings": mode})
    elif (
        settings.gateway_previous is not None
        or settings.gateway_proof is not None
        or settings.panel_receipt_reference is not None
    ):
        raise ValueError("Gateway checkpoint, proof or panel receipt reference requires a gateway frame")
    meters = {channel: _meter(settings, channel) for channel in ["main", *channels]}
    observation_meters = dict(meters)
    unplanned = (settings.samples.keys() | settings.profile.flowmeters.keys()) - meters.keys()
    for channel in sorted(unplanned):
        extra = _meter(settings, channel)
        observation_meters[channel] = extra
        if extra["status"] != "valid" or extra["flow_m3_h"] != 0:
            reasons.append(f"{channel}:unplanned_channel_flow_unverified_or_nonzero")
        if extra["counter_status"] not in ("not_declared", "calculated_from_counter"):
            reasons.append(f"{channel}:unplanned_channel_counter_invalid")
        elif extra["session_volume_m3"] is not None and extra["session_volume_m3"] > 0:
            reasons.append(f"{channel}:unplanned_channel_delivery_detected")
    fingerprint = settings.profile.descriptor()["fingerprint"]
    if settings.profile_fingerprint != fingerprint:
        reasons.append("equipment_profile_changed")
    if settings.main_flow_basis != expected_basis:
        reasons.append("wrong_main_flow_basis")
    if not settings.communication_ok:
        reasons.append("communication_lost")
    if settings.previous_stop_latched:
        reasons.append("previous_stop_latched")
    if not plan["complete"] or not plan["exportable"] or not channels:
        reasons.append("preparation_not_ready")
    for channel, meter in meters.items():
        if meter["status"] != "valid":
            reasons.append(f"{channel}:{meter['status']}")
        elif meter["counter_status"] not in ("not_declared", "calculated_from_counter"):
            reasons.append(f"{channel}:{meter['counter_status']}")
    reasons.extend(_feedback_sample_skew(settings, observation_meters))
    reasons.extend(process_guard(settings, settings.mode_settings, observation_meters))
    contract = None
    if set(settings.profile.ph_reagent_channels.values()) & set(channels):
        reasons.append("ph_reagent_channel_reserved_until_stage_8")
    if settings.mode_settings.industrial_review:
        contract = _industrial_contract(plan, settings, acid_handoff)
        if acid_handoff is not None:
            if acid_handoff["status"] == "requires_upstream_review":
                reasons.append("industrial_acid_requires_upstream_recipe_reconciliation")
            if acid_handoff["adjusters"]:
                if settings.mode_settings.ec_adjustment is not None:
                    reasons.append("industrial_ec_adjustment_cannot_scale_ph_adjuster_doses")
                if operator_review is not None and any(
                    not math.isclose(row["recipe_amount"], row["session_amount"], rel_tol=1e-9, abs_tol=1e-9)
                    for row in operator_review["materials"]
                ):
                    reasons.append("industrial_changed_acid_recipe_requires_upstream_review")
        if settings.industrial_contract_fingerprint != contract["fingerprint"]:
            reasons.append("industrial_contract_requires_confirmation")
        reasons.extend(_industrial_profile_reasons(settings, channels))
        if direct and settings.mode_settings.mode == "target_ec":
            reasons.append("direct_transfer_cannot_regulate_ec")
        for channel, meter in observation_meters.items():
            if meter["counter_status"] != "calculated_from_counter":
                reasons.append(f"{channel}:industrial_counter_evidence_required")
    main_flow = meters["main"]["flow_m3_h"]
    if main_flow is not None and main_flow <= settings.minimum_main_flow_m3_h:
        reasons.append("insufficient_main_flow")
    targets = None
    comparisons = []
    if not reasons:
        try:
            injection = InjectionSettings(
                flow_basis=expected_basis,
                flow_l_per_h=main_flow * 1000,
                pumps=settings.pumps,
                simultaneous_max_flow_l_per_h=settings.simultaneous_max_flow_l_per_h,
                equipment_profile=settings.profile,
            )
            targets = plan_stock_injection(plan, injection)
            for target in targets["channels"]:
                channel = target["channel_id"]
                comparisons.append(
                    _compare(
                        channel,
                        meters[channel]["flow_m3_h"],
                        target["required_flow_l_per_h"],
                        settings.tolerance_percent,
                    )
                )
            if targets["status"] != "calculated_draft" and not (
                settings.mode_settings.mode == "fixed_session" and _fixed_nominal_flow_review_only(targets)
            ):
                reasons.append("target_requires_equipment_or_preparation_review")
        except (ValueError, OverflowError):
            targets = None
            comparisons = []
            reasons.append("invalid_target_calculation")
    mode_report, mode_reasons = review_mode(plan, settings, meters, targets if not reasons else None)
    if operator_review is not None:
        mode_report["operator_targets"] = operator_review
    reasons.extend(mode_reasons)
    # The opening stock is a session budget, not the instantaneous tank level.
    # Fixed-volume and EC-adjustment modes also enforce their own residual budgets.
    if targets is not None and settings.mode_settings.mode != "fixed_session":
        for row in targets["channels"]:
            channel = row["channel_id"]
            opening = row["available_liters"]
            delivered = meters[channel]["session_volume_m3"]
            if opening is not None and delivered is not None and delivered * 1000 >= opening:
                reasons.append(f"{channel}:session_inventory_exhausted")
    effective_targets = mode_report["effective_flow_targets_l_per_h"]
    if effective_targets:
        try:
            comparisons = [
                _compare(
                    channel,
                    meters[channel]["flow_m3_h"],
                    target,
                    settings.tolerance_percent,
                )
                for channel, target in effective_targets.items()
            ]
        except (ValueError, OverflowError):
            comparisons = []
            reasons.append("invalid_corrected_flow_comparison")
    active = {row["channel_id"] for row in targets["channels"]} if targets is not None else set()
    # A completed channel has independent counter and zero-flow evidence.
    # It must remain stopped. Only unfinished channels need a calibrated setpoint.
    budget = mode_report.get("fixed_session_budget")
    if budget and not reasons:
        active.difference_update(budget["completed_channels"])
    setpoints = mode_report["pump_setpoints"]
    mode_report["setpoint_review"] = {
        "status": "blocked"
        if reasons
        else "calibrated_candidate"
        if active and set(setpoints) == active
        else "incomplete",
        "missing_channels": sorted(active - set(setpoints)),
        "mode": settings.mode_settings.mode,
        "requires_local_approval_and_independent_safety": True,
        "hardware_command": False,
    }
    if reasons:
        mode_report["pump_setpoints"] = {}
        mode_report["effective_flow_targets_l_per_h"] = {}
        mode_report["automatic_correction_allowed"] = False
        mode_report["ec_adjustment"] = None
    if settings.mode_settings.acid_review:
        acid_review = _acid_pump_review(plan, settings, observation_meters, gateway)
        capacity = _acid_capacity_review(plan, settings, observation_meters, gateway, reasons)
        acid_review["capacity_review"] = capacity
        acid_review["sensor_evidence"] = acid_sensor_evidence(
            settings.profile,
            process_observations(settings),
            observation_meters,
            settings.evaluated_at_s,
            settings.max_sample_age_s,
            "supplied_gateway_frame" if gateway is not None else "supplied_observations_only",
            settings.max_channel_skew_s,
        )
        if gateway is not None and (
            not gateway["accepted"]
            or not gateway["device_authentication_verified"]
            or "mixed_gateway_process_observations" in reasons
        ):
            evidence = acid_review["sensor_evidence"]
            evidence["status"] = "blocked"
            evidence["reasons"].append("acid_signed_gateway_authentication_required")
            for sensor in evidence["sensors"].values():
                sensor["accepted"] = False
                sensor["observation"].update(value=None, status="invalid_or_unverified")
        acid_review["nominal_flow_l_per_h"] = capacity["nominal_flow_l_per_h"]
        mode_report["acid_pump_review"] = acid_review
    if settings.mode_settings.industrial_review:
        mode_report["industrial_readiness"] = {
            "status": "blocked" if reasons else "diagnostic_review_complete",
            "reasons": list(reasons),
            "execution_authorized": False,
            "requires_independent_plc_safety": True,
            "ph_reagent_channels": settings.profile.ph_reagent_channels,
            "ph_reagent_execution_authorized": False,
            "ph_reagent_declarations": {
                role: reagent.diagnostic() for role, reagent in settings.profile.ph_reagents.items()
            },
            "ph_reagent_declarations_missing": sorted(
                settings.profile.ph_reagent_channels.keys() - settings.profile.ph_reagents.keys()
            ),
            "chemistry_module_declared": settings.profile.chemistry_module is not None,
            "physical_module_verified": False,
            "control_basis": {
                "proportional": "recipe_derived_ratio_per_carrier_volume",
                "fixed_session": "recipe_derived_total_channel_volume",
                "target_ec": "explicit_outlet_ec_with_bounded_recipe_ratio",
                "hybrid": "recipe_delivery_with_optional_bounded_ec_correction",
            }[settings.mode_settings.mode]
            if operator_review is None
            else operator_review["input_unit"],
            "ec_correction_configured": settings.mode_settings.ec_adjustment is not None,
            "acid_handoff": acid_handoff,
            "contract": contract,
            "contract_confirmed": settings.industrial_contract_fingerprint == contract["fingerprint"],
        }
    report = {
        "schema_version": 1,
        "session_id": settings.session_id,
        "mode_review": mode_report,
        "evaluated_at_s": settings.evaluated_at_s,
        "source": "supplied_gateway_frame" if gateway is not None else "supplied_observations_only",
        "gateway_review": gateway,
        "live_measurement": False,
        "equipment_profile_fingerprint": fingerprint,
        "main_flow_basis": expected_basis,
        "meters": meters,
        "session_material_amounts": _session_material_amounts(plan, meters, settings, fingerprint),
        "targets": targets if not reasons else None,
        "diagnostic_targets": targets if reasons else None,
        "comparisons": comparisons if not reasons else [],
        "feedback": _session_feedback(settings, meters, targets, comparisons, reasons),
        "proportional_contract": _proportional_contract(settings, meters, targets, reasons),
        "stop_required": bool(reasons),
        "safety_review": {
            "host_observation_stop_required": bool(reasons),
            "independent_plc_safety_verified": False,
            "hardware_stop_verified": False,
            "automatic_restart_allowed": False,
            "required_independent_protections": [
                "no_water_flow",
                "invalid_or_stale_sensor",
                "lease_expiry",
                "emergency_stop",
                "pressure_and_level",
            ],
        },
        "stop_latched_preview": bool(reasons),
        "stop_reasons": reasons,
        "automatic_restart_allowed": False,
        "hardware_command": False,
        "authorization": "not_authorized",
    }
    if settings.panel_intent is not None:
        report["plc_panel_request"] = prepare_plc_panel_request(report, settings)
    return report
