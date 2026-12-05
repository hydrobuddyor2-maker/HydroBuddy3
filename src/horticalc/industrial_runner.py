"""Explicit local operator session; no server or browser write endpoint."""

import argparse
import csv
import json
import math
import os
import shutil
import sys
import tempfile
import threading
import time
from contextlib import ExitStack, contextmanager
from datetime import date, datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, FiniteFloat, model_validator

from .industrial_control import Mailbox
from .industrial_measurements import LiveInstrumentation, read_instrumentation
from .industrial_modbus import ModbusRTU, read_budget
from .industrial_session import LocalInjectionSession, read_flow_observations
from .injection_control import ModeSettings, process_observations
from .injection_equipment import EquipmentProfile, MeterChannel, RTUEndpoint, TCPEndpoint
from .injection_session import (
    CounterCheckpoint,
    Fingerprint,
    SessionPreviewSettings,
    acid_sensor_evidence,
    review_meter_observations,
)
from .paths import user_dir
from .solver_history import snapshot_fingerprint

_wired_lock = threading.Lock()


@contextmanager
def wired_exclusive():
    """One wired owner across threads and processes of this installation."""
    if not _wired_lock.acquire(blocking=False):
        raise ValueError("Another industrial connection is active")
    try:
        folder = user_dir()
        folder.mkdir(parents=True, exist_ok=True)
        with (folder / "industrial.connection.lock").open("a+b") as lock:
            lock.seek(0, os.SEEK_END)
            if lock.tell() == 0:
                lock.write(b"0")
                lock.flush()
            lock.seek(0)
            if os.name == "nt":
                import msvcrt

                try:
                    msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
                except OSError as exc:
                    raise ValueError("Another industrial connection is active") from exc
                try:
                    yield
                finally:
                    lock.seek(0)
                    msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)
            elif os.name == "posix":
                import fcntl

                try:
                    fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                except OSError as exc:
                    raise ValueError("Another industrial connection is active") from exc
                try:
                    yield
                finally:
                    fcntl.flock(lock.fileno(), fcntl.LOCK_UN)
            else:
                raise ValueError("Local industrial locking is unavailable")
    finally:
        _wired_lock.release()


@contextmanager
def local_transport(endpoint, *, on_open_error=None):
    with wired_exclusive(), ExitStack() as stack:
        try:
            if isinstance(endpoint, RTUEndpoint):
                stream = stack.enter_context(endpoint.open())
                transport = ModbusRTU(stream, endpoint.unit_id)
            else:
                transport = endpoint.open()
        except (OSError, ValueError, OverflowError) as exc:
            if on_open_error is not None:
                on_open_error(exc)
            raise
        yield transport


def _endpoint_matches(profile, endpoint):
    transport = "modbus_rtu" if isinstance(endpoint, RTUEndpoint) else "modbus_tcp"
    binding = profile.modbus_read
    return profile.transport == transport and binding is not None and binding.unit_id == endpoint.unit_id


class ConnectionProbeConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    schema_version: Literal[1]
    profile: EquipmentProfile
    tcp: TCPEndpoint | None = None
    rtu: RTUEndpoint | None = None
    scan_timeout_s: FiniteFloat = Field(default=15, gt=0, le=60)

    @model_validator(mode="after")
    def matching_endpoint(self):
        if (self.tcp is None) == (self.rtu is None):
            raise ValueError("Exactly one local wired endpoint is required")
        endpoint = self.tcp if self.tcp is not None else self.rtu
        if not _endpoint_matches(self.profile, endpoint):
            raise ValueError("Endpoint must match explicit profile transport and unit")
        return self


def probe_connection(config: ConnectionProbeConfig) -> dict:
    """Read declared meter registers only; a connection test is not a safety or actuator test."""
    endpoint = config.rtu if config.rtu is not None else config.tcp
    with local_transport(endpoint) as transport, read_budget(transport, config.scan_timeout_s):
        observations = read_flow_observations(transport, config.profile)
    bound_profile = config.profile
    if bound_profile.wired_endpoint != endpoint:
        values = bound_profile.model_dump()
        values.update(wired_endpoint=endpoint.model_dump(), revision=bound_profile.revision + 1)
        bound_profile = EquipmentProfile.model_validate(values)
    meters = {
        channel: {
            "raw": sample.raw,
            "quality": sample.quality,
            "request_started_at_s": sample.sampled_at_s,
            "flow_m3_h": config.profile.flowmeters[channel].convert(sample.raw)["flow_m3_h"],
        }
        for channel, sample in observations.items()
    }
    return {
        "status": "registers_read",
        "evidence_scope": "register_read_only",
        "physical_approval": False,
        "plc_hardware_identity_verified": False,
        "profile_fingerprint": config.profile.descriptor()["fingerprint"],
        "bound_equipment": bound_profile.descriptor(),
        "transport": config.profile.transport,
        "meters": meters,
        "sensor_quality_verified": False,
        "hardware_command": False,
        "authorization": "not_authorized",
    }


class WiredMonitorRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    profile: EquipmentProfile
    max_sample_age_s: FiniteFloat = Field(gt=0, le=60)

    @model_validator(mode="after")
    def check_monitor(self):
        if self.profile.wired_endpoint is None or self.profile.live_instrumentation is None:
            raise ValueError("A bound wired profile and declared instrumentation are required")
        if "main" not in self.profile.flowmeters:
            raise ValueError("Main flowmeter is required")
        return self


class WiredMonitorState(BaseModel):
    model_config = ConfigDict(extra="forbid")
    schema_version: Literal[1] = 1
    fingerprint: Fingerprint
    sequences: dict[str, Annotated[int, Field(ge=0, le=65535)]] = Field(max_length=33)
    sample_times: dict[str, FiniteFloat] = Field(max_length=33)
    baseline: dict[MeterChannel, CounterCheckpoint] = Field(default_factory=dict, max_length=14)
    previous: dict[MeterChannel, CounterCheckpoint] = Field(default_factory=dict, max_length=14)
    blocked_counters: list[MeterChannel] = Field(default_factory=list, max_length=14)


def _write_monitor_state(path, state):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(state.model_dump_json())
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def _validate_monitor_counter_history(state, instruments):
    """Check stored unblocked counter checkpoints against their recorded evidence."""
    blocked = set(state.blocked_counters)
    for name in set(instruments.counters) - blocked:
        start = state.baseline.get(name)
        previous = state.previous.get(name)
        key = "counter:" + name
        if start is None:
            if key in state.sequences:
                raise ValueError("Stored counter checkpoint missing; history retained")
            continue
        if previous is None or start.epoch != previous.epoch or start.count > previous.count:
            raise ValueError("Stored counter continuity is invalid; history retained")
        if instruments.timestamped and (
            start.quality != "good"
            or start.event != "normal"
            or start.sequence is None
            or start.sampled_at_s is None
            or previous.quality != "good"
            or previous.event != "normal"
            or previous.sequence is None
            or previous.sampled_at_s is None
            or start.sampled_at_s > previous.sampled_at_s
            or (start.sampled_at_s == previous.sampled_at_s and start != previous)
            or previous.sequence != state.sequences.get(key)
            or previous.sampled_at_s != state.sample_times.get(key)
        ):
            raise ValueError("Stored counter evidence differs from checkpoint; history retained")


def read_wired_monitor(config: WiredMonitorRequest) -> dict:
    """A bounded, local read of the declared meters, independent of any recipe."""
    profile = config.profile
    instruments = profile.live_instrumentation
    fingerprint = profile.descriptor()["fingerprint"]
    path = user_dir() / "wired_observations" / (fingerprint + ".json")
    with local_transport(profile.wired_endpoint) as transport, read_budget(transport, config.max_sample_age_s):
        try:
            state = WiredMonitorState.model_validate_json(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            state = WiredMonitorState(fingerprint=fingerprint, sequences={}, sample_times={})
        if state.fingerprint != fingerprint:
            raise ValueError("Stored monitoring profile differs; history retained")
        declared_counters = set(instruments.counters)
        declared_keys = {"flow:" + name for name in instruments.flow_headers}
        declared_keys.update("process:" + name for name in instruments.process_headers)
        if instruments.timestamped:
            declared_keys.update("counter:" + name for name in declared_counters)
        if (
            set(state.sequences) != set(state.sample_times)
            or not set(state.sequences) <= declared_keys
            or any(value < 0 for value in state.sample_times.values())
        ):
            raise ValueError("Invalid stored sensor mapping; history retained")
        if (
            set(state.baseline) != set(state.previous)
            or not set(state.previous) <= declared_counters
            or not set(state.blocked_counters) <= declared_counters
        ):
            raise ValueError("Invalid stored counter mapping; history retained")
        _validate_monitor_counter_history(state, instruments)
        faults = {}
        samples, process, sequences = read_instrumentation(
            transport,
            profile,
            instruments,
            state.sequences,
            previous_times=state.sample_times,
            max_age=config.max_sample_age_s,
            faults=faults,
        )
        now = time.time()
        times = {"flow:" + name: sample.sampled_at_s for name, sample in samples.items()}
        times.update(
            {"process:" + name.removesuffix("_reading"): sample.sampled_at_s for name, sample in process.items()}
        )
        times.update(
            {
                "counter:" + name: sample.counter.sampled_at_s
                for name, sample in samples.items()
                if sample.counter is not None and sample.counter.sampled_at_s is not None
            }
        )
        stale = {
            key
            for key, value in times.items()
            if not 0 <= now - value <= config.max_sample_age_s
            or (key in state.sample_times and value <= state.sample_times[key])
        }
        for key in stale:
            kind, name = key.split(":", 1)
            faults[key] = "Observation expired or became non-increasing before cycle completion"
            if kind == "flow":
                samples.pop(name, None)
                if "counter:" + name in times:
                    faults["counter:" + name] = "Counter flow evidence unavailable"
                    times.pop("counter:" + name, None)
                    sequences.pop("counter:" + name, None)
            elif kind == "counter" and name in samples:
                samples[name] = samples[name].model_copy(update={"counter": None})
            elif kind == "process":
                process.pop(name + "_reading", None)
            times.pop(key, None)
            sequences.pop(key, None)
        baseline = dict(state.baseline)
        previous = dict(state.previous)
        blocked = set(state.blocked_counters)
        blocked.update(name for name in declared_counters if "counter:" + name in faults or "flow:" + name in faults)
        counters = {name: sample.counter for name, sample in samples.items() if sample.counter is not None}
        for name, counter in counters.items():
            baseline.setdefault(name, counter)
            previous.setdefault(name, counter)
        meters = review_meter_observations(profile, samples, now, config.max_sample_age_s, baseline, previous)
        for name, meter in meters.items():
            if "flow:" + name in faults:
                meter.update(status="sensor_evidence_invalid", quality="fault")
            if "counter:" + name in faults:
                meter.update(counter_status="counter_evidence_invalid")
            if name in declared_counters and meter["counter_status"] != "calculated_from_counter":
                blocked.add(name)
            if name in blocked:
                meter.update(counter_volume_m3=None, session_volume_m3=None)
                if meter["counter_status"] in ("calculated_from_counter", "not_declared"):
                    meter["counter_status"] = "counter_discontinuity"
            elif meter["counter_status"] == "calculated_from_counter":
                previous[name] = counters[name]
        context = SimpleNamespace(
            mode_settings=ModeSettings(**process),
            evaluated_at_s=now,
            max_sample_age_s=config.max_sample_age_s,
        )
        sensors = process_observations(context)
        units = {
            "pressure": "bar",
            "level": "L",
            "ec": "mS/cm",
            "ec_inlet": "mS/cm",
            "ph": "pH",
            "ph_inlet": "pH",
            "temperature": "°C",
            "temperature_inlet": "°C",
        }
        for name in instruments.process:
            if "process:" + name in faults:
                # Preserve the specific rejected calibration fault for every
                # downstream diagnostic without treating it as a valid sample.
                fault = faults["process:" + name]
                status = (
                    "outside_declared_calibration"
                    if fault.startswith("Outside declared sensor calibration")
                    else "sensor_evidence_invalid"
                )
                sensors[name] = {
                    "status": status,
                    "value": None,
                    "unit": units[name],
                    "quality": "fault",
                    "sampled_at_s": None,
                    "sample_time_source": None,
                    "age_s": None,
                }
        updated = WiredMonitorState(
            fingerprint=fingerprint,
            sequences=state.sequences | sequences,
            sample_times=state.sample_times | times,
            baseline=baseline,
            previous=previous,
            blocked_counters=sorted(blocked),
        )
        _write_monitor_state(path, updated)
    partial = bool(faults) or any(
        meter["status"] != "valid" or meter["counter_status"] not in ("not_declared", "calculated_from_counter")
        for meter in meters.values()
    )
    partial = partial or any(sensor["status"] != "valid" for sensor in sensors.values())
    acid_evidence = None
    if profile.ph_reagent_channels.get("acid"):
        acid_evidence = acid_sensor_evidence(profile, sensors, meters, now, config.max_sample_age_s, "local_plc_read")
        partial = partial or acid_evidence["status"] != "evidence_complete"
    return {
        "schema_version": 1,
        "source": "local_plc_read",
        "evidence_scope": "instrumentation_observation_only",
        "physical_approval": False,
        "plc_hardware_identity_verified": False,
        "profile_fingerprint": fingerprint,
        "evaluated_at_s": now,
        "max_observation_age_s": max((now - value for value in times.values()), default=0),
        "meters": meters,
        "process_observations": sensors,
        "sensor_faults": faults,
        "observation_status": "partial_or_invalid" if partial else "read_complete",
        "timestamped": instruments.timestamped,
        **({"acid_sensor_evidence": acid_evidence} if acid_evidence is not None else {}),
        "history_persisted": True,
        "hardware_command": False,
        "authorization": "not_authorized",
    }


def probe_cli(argv):
    parser = argparse.ArgumentParser(prog="horticalc industrial probe")
    parser.add_argument("config", type=Path, help="Local endpoint and explicit read-only profile JSON")
    args = parser.parse_args(argv)
    try:
        config = ConnectionProbeConfig.model_validate_json(args.config.read_text(encoding="utf-8"))
        print(json.dumps(probe_connection(config), ensure_ascii=False, allow_nan=False))
    except (OSError, ValueError, OverflowError) as exc:
        parser.error(str(exc))


class LocalRunConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    schema_version: Literal[1]
    endpoint: TCPEndpoint | RTUEndpoint
    stock_request: dict
    settings: SessionPreviewSettings
    preparation_fingerprint: Fingerprint
    instrumentation: LiveInstrumentation
    mailbox: Mailbox
    journal: Path
    interval_s: FiniteFloat = Field(gt=0)
    maximum_steps: Annotated[int, Field(ge=1, le=1000000)]

    @model_validator(mode="after")
    def timing_and_profile(self):
        if self.settings.panel_intent is not None or self.settings.panel_receipt_reference is not None:
            raise ValueError("Panel requests and receipt review are not local observation runner settings")
        profile = self.settings.profile
        if not _endpoint_matches(profile, self.endpoint) or profile.wired_endpoint != self.endpoint:
            raise ValueError("Endpoint must match the bound wired profile")
        if self.interval_s * 1000 >= self.mailbox.lease_ms:
            raise ValueError("Polling interval must be shorter than the PLC lease")
        if self.interval_s >= (self.settings.max_observation_gap_s or self.settings.max_sample_age_s):
            raise ValueError("Polling interval must be shorter than the observation watchdog")
        self.instrumentation.validate_profile(profile)
        if profile.live_instrumentation is not None and profile.live_instrumentation != self.instrumentation:
            raise ValueError("Instrumentation differs from the saved profile revision")
        return self


def run_session(config, *, dispatch=False, emit=print):
    """Use the existing application service to rebuild the approved preparation."""
    from api.app import StockPlanRequest, build_stock_plan

    request = StockPlanRequest.model_validate(config.stock_request)
    if any(item is not None for item in (request.injection, request.session_preview, request.session_trace)):
        raise ValueError("Local session requires only the stock preparation request")
    plan = build_stock_plan(request)
    if not plan["complete"] or not plan["exportable"]:
        raise ValueError("Stock preparation is not ready")
    if dispatch:
        raise ValueError("Wired session is observation-only until independent PLC command safety acceptance")
    session = LocalInjectionSession(
        None,
        config.mailbox,
        config.preparation_fingerprint,
        config.settings.profile_fingerprint,
        instrumentation=config.instrumentation,
        journal=config.journal,
    )
    with local_transport(
        config.endpoint, on_open_error=lambda error: session.record_interruption(config.settings, error)
    ) as transport:
        session.dispatcher.transport = transport
        try:
            for index in range(config.maximum_steps):
                started = time.monotonic()
                result = session.step(plan, config.settings, local_operator_approved=False)
                try:
                    emit(json.dumps(result, ensure_ascii=False, allow_nan=False))
                except Exception as exc:
                    session.record_interruption(config.settings, exc)
                    raise
                if index + 1 == config.maximum_steps:
                    break
                elapsed = time.monotonic() - started
                time.sleep(max(0.0, config.interval_s - elapsed))
        except KeyboardInterrupt as exc:
            session.record_interruption(config.settings, exc)
            raise


def export_session_csv(journal, output, day=None, *, daily=False, include_process=False):
    if daily and include_process:
        raise ValueError("Process evidence is available in observation reports, not daily volume totals")
    # Validate the entire chain before publishing even the header to the caller.
    with tempfile.TemporaryFile(mode="w+", encoding="utf-8", newline="") as verified:
        _write_session_csv(journal, verified, day, daily, include_process=include_process)
        verified.seek(0)
        shutil.copyfileobj(verified, output)


def _process_csv_values(record):
    review = record.get("report", {}).get("mode_review", {})
    sensors = review.get("process_observations", {})
    result = []
    stamp = record["evaluated_at_s"]
    for name in ("ec_inlet", "ec", "ph_inlet", "ph"):
        observation = sensors.get(name, {})
        valid = observation.get("status") == "valid"
        value = observation.get("value")
        sampled = observation.get("sampled_at_s")
        if valid and (
            type(value) not in (int, float)
            or not math.isfinite(value)
            or value < 0
            or (name.startswith("ph") and value > 14)
            or type(sampled) not in (int, float)
            or not math.isfinite(sampled)
            or not 0 <= sampled <= stamp
        ):
            raise ValueError("Invalid process observation in journal")
        result.extend((value if valid else None, sampled if valid else None, "valid" if valid else "unavailable"))
    ec = review.get("ec") or {}
    adjustment = review.get("ec_adjustment") or {}
    for value in (ec.get("target_mS_cm"), ec.get("expected_estimate_mS_cm"), adjustment.get("multiplier")):
        if value is not None and (type(value) not in (int, float) or not math.isfinite(value) or value < 0):
            raise ValueError("Invalid EC control evidence in journal")
        result.append(value)
    return tuple(result)


def _write_session_csv(journal, output, day, daily, *, include_process=False):
    """One verified journal, cumulative volumes and changes between consecutive observations."""
    writer = csv.writer(output)
    if daily:
        writer.writerow(
            (
                "utc_date",
                "session_id",
                "profile",
                "preparation",
                "channel",
                "observed_m3",
                "intervals",
                "unallocated_intervals",
            )
        )
    else:
        writer.writerow(
            (
                "utc_date",
                "session_id",
                "event",
                "evaluated_at_s",
                "profile",
                "preparation",
                "channel",
                "cumulative_m3",
                "interval_m3",
                "same_utc_day_interval_m3",
                "remaining_liters",
                "status",
                *(
                    tuple(
                        name + suffix
                        for name in ("ec_inlet", "ec_outlet", "ph_inlet", "ph_outlet")
                        for suffix in ("_value", "_sampled_at_s", "_status")
                    )
                    + ("ec_target_mS_cm", "ec_estimated_mS_cm", "ec_multiplier_candidate")
                    if include_process
                    else ()
                ),
            )
        )
    digest = identity = None
    last_stamp = None
    channel_scope = None
    previous = {}
    daily_totals = {}
    terminal = False
    pending = None
    candidate = None
    last_command_sequence = None
    with Path(journal).open(encoding="utf-8") as stream:
        for line in stream:
            if terminal or not line.endswith("\n"):
                raise ValueError("Unexpected record after stop or incomplete journal line")
            record = json.loads(line)
            supplied = record.pop("record_fingerprint", None)
            if (
                supplied is None
                or record.get("previous_record_fingerprint") != digest
                or snapshot_fingerprint(record) != supplied
            ):
                raise ValueError("Unverified journal record")
            digest = supplied
            event = record["event"]
            if event not in {
                "observed",
                "stop_required",
                "observation_interrupted",
                "dispatch_pending",
                "acknowledged",
            }:
                raise ValueError("Unsupported observation event")
            stamp = record["evaluated_at_s"]
            if (
                type(stamp) not in (int, float)
                or not math.isfinite(stamp)
                or stamp < 0
                or (last_stamp is not None and stamp < last_stamp)
            ):
                raise ValueError("Invalid journal evaluation time")
            last_stamp = stamp
            current_day = datetime.fromtimestamp(stamp, timezone.utc).date()
            binding = (record["session_id"], record["profile_fingerprint"], record["preparation_fingerprint"])
            if identity is not None and binding != identity:
                raise ValueError("Journal identity changed")
            identity = binding
            selected = day is None or current_day == day
            session_id, profile, preparation = binding
            if session_id.lstrip().startswith(("=", "+", "-", "@")):
                session_id = "'" + session_id
            prefix = (current_day, session_id, event, stamp, profile, preparation)
            process_values = _process_csv_values(record) if include_process else ()
            if event == "dispatch_pending":
                values = record["register_estimates"]
                if pending is not None or not isinstance(values, list) or not values or values != candidate:
                    raise ValueError("Invalid pending PLC request")
                candidate = None
                if any(type(value) is not int or not 0 <= value <= 65535 for value in values):
                    raise ValueError("Invalid pending PLC register values")
                pending = values
                if selected and not daily:
                    writer.writerow((*prefix, "", "", "", "", "", "request pending / outcome unknown", *process_values))
                continue
            if event == "acknowledged":
                reply = record["dispatch"]
                sequence = reply.get("sequence")
                if (
                    pending is None
                    or reply.get("acknowledged") is not True
                    or reply.get("readback_registers") != pending
                    or reply.get("verified_at_s") != stamp
                    or type(sequence) is not int
                    or not 1 <= sequence <= 65535
                    or (last_command_sequence is not None and sequence <= last_command_sequence)
                ):
                    raise ValueError("Unverified PLC acknowledgement")
                pending = None
                last_command_sequence = sequence
                if selected and not daily:
                    writer.writerow(
                        (*prefix, "", "", "", "", "", "request acknowledged / not actuator proof", *process_values)
                    )
                continue
            if pending is not None and event == "observed":
                raise ValueError("Unresolved PLC request before next observation")
            terminal = event != "observed"
            if terminal:
                if selected and not daily:
                    reasons = record.get("report", {}).get("stop_reasons", [])
                    detail = ", ".join(reasons) or record.get("detail", "")
                    writer.writerow((*prefix, "", "", "", "", "", "stopped " + detail, *process_values))
                continue
            review = record.get("local_setpoint_review") or {}
            candidate = (
                review.get("register_estimates") if review.get("status") == "encoding_and_inventory_reviewed" else None
            )
            volumes = record["report"]["feedback"]["session_volumes"]
            if not volumes or (channel_scope is not None and set(volumes) != channel_scope):
                raise ValueError("Journal volume channel scope changed")
            channel_scope = set(volumes)
            for channel, row in volumes.items():
                value = row["volume_m3"]
                if value is not None and (
                    type(value) not in (int, float)
                    or not math.isfinite(value)
                    or value < 0
                    or row["counter_status"] != "calculated_from_counter"
                ):
                    raise ValueError("Invalid journal counter volume evidence")
                sampled = row.get("counter_sampled_at_s")
                if sampled is None:
                    sampled = row.get("sampled_at_s")
                if sampled is None:
                    sampled = stamp
                if type(sampled) not in (int, float) or not math.isfinite(sampled) or not 0 <= sampled <= stamp:
                    raise ValueError("Invalid journal counter observation time")
                reading_day = datetime.fromtimestamp(sampled, timezone.utc).date()
                selected = day is None or reading_day == day
                previous_day, before, before_time = previous.get(channel, (None, None, None))
                if value is not None and before is not None and sampled <= before_time:
                    raise ValueError("Journal counter observation time did not advance")
                delta = value - before if value is not None and before is not None else None
                if delta is not None and delta < 0:
                    raise ValueError("Cumulative session volume regressed")
                if selected and daily:
                    totals = daily_totals.setdefault(
                        (reading_day, session_id, profile, preparation, channel), [0.0, 0, 0]
                    )
                    if delta is not None and previous_day == reading_day:
                        totals[0] += delta
                        totals[1] += 1
                    elif previous_day is not None:
                        totals[2] += 1
                elif selected:
                    writer.writerow(
                        (
                            reading_day,
                            *prefix[1:],
                            channel,
                            value,
                            delta,
                            delta if previous_day == reading_day else None,
                            row.get("remaining_inventory_liters"),
                            row["counter_status"],
                            *process_values,
                        )
                    )
                previous[channel] = (reading_day, value, sampled)
    for key, (volume, count, gaps) in sorted(daily_totals.items()):
        writer.writerow((*key, volume if count else None, count, gaps))


def industrial_cli(argv):
    if argv and argv[0] == "report":
        parser = argparse.ArgumentParser(prog="horticalc industrial report")
        parser.add_argument("journal", type=Path)
        parser.add_argument("--daily", action="store_true", help="Summarize measured intervals by UTC date and channel")
        parser.add_argument("--day", type=date.fromisoformat, help="Restrict to UTC calendar date (YYYY-MM-DD)")
        parser.add_argument("--process", action="store_true", help="Include EC/pH observation and control evidence")
        args = parser.parse_args(argv[1:])
        try:
            export_session_csv(args.journal, sys.stdout, args.day, daily=args.daily, include_process=args.process)
        except (OSError, ValueError, OverflowError, TypeError, KeyError) as exc:
            parser.error(str(exc))
        return
    if argv and argv[0] == "probe":
        probe_cli(argv[1:])
        return
    parser = argparse.ArgumentParser(prog="horticalc industrial")
    parser.add_argument("config", type=Path, help="Local installation JSON configuration")
    parser.add_argument(
        "--dispatch", action="store_true", help="Disabled until independent PLC command safety acceptance"
    )
    args = parser.parse_args(argv)
    try:
        config = LocalRunConfig.model_validate_json(args.config.read_text(encoding="utf-8"))
        if args.dispatch:
            raise ValueError("Wired session is observation-only until independent PLC command safety acceptance")
        run_session(config, dispatch=args.dispatch)
    except KeyboardInterrupt:
        print("Local session stopped; no further lease renewal.")
    except (OSError, ValueError, OverflowError) as exc:
        parser.error(str(exc))
