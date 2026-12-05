"""Local-only live observation and approved setpoint transaction, not a PLC safety loop."""

import json
import math
import os
import threading
import time

from .industrial_control import LocalDispatcher
from .industrial_measurements import read_instrumentation
from .industrial_modbus import ModbusError, read_budget, read_registers
from .injection_equipment import plc_sequence_advances
from .injection_session import CounterCheckpoint, MeterObservation, extend_feedback_history, preview_injection_session
from .solver_history import snapshot_fingerprint


def read_flow_observations(transport, profile, clock=time.time):
    binding = profile.modbus_read
    if binding is None:
        raise ValueError("Explicit Modbus mapping required")
    observations = {}
    for channel, mapping in binding.meters.items():
        started = clock()
        words = read_registers(transport, mapping.function, mapping.address, mapping.quantity)
        value = mapping.decode(words)
        profile.flowmeters[channel].convert(value)
        observations[channel] = MeterObservation(
            sampled_at_s=started, quality="unknown", raw_unit="register", raw=value
        )
    return observations


class LocalInjectionSession:
    """Trusted local host only; the PLC owns the independent real-time safety loop."""

    def __init__(
        self, transport, mailbox, preparation_fingerprint, profile_fingerprint, *, instrumentation=None, journal=None
    ):
        self.dispatcher = LocalDispatcher(transport, mailbox)
        self.preparation_fingerprint = preparation_fingerprint
        self.profile_fingerprint = profile_fingerprint
        self.instrumentation = instrumentation
        self.journal = journal
        self._lock = threading.Lock()
        self._sequences = {}
        self._baseline = {}
        self._previous = {}
        self._policy = None
        self._ec_checkpoint = None
        self._observation_started_at = None
        self._session_policy = None
        self._journal_loaded = False
        self._journal_settings = None
        self._last_observed_at = None
        self._last_report = None
        self._last_cycle_monotonic = None
        self._sample_times = {}
        self._journal_digest = None
        self._journal_chain_started = False
        self._terminal_recorded = False

    def _record(self, event):
        if self.journal is not None:
            event = {**event, "previous_record_fingerprint": self._journal_digest}
            digest = snapshot_fingerprint(event)
            with open(self.journal, "a", encoding="utf-8") as stream:
                stream.write(
                    json.dumps({**event, "record_fingerprint": digest}, allow_nan=False, separators=(",", ":")) + "\n"
                )
                stream.flush()
                os.fsync(stream.fileno())
            if self._journal_digest is None and os.name == "posix":
                directory = os.open(os.path.dirname(os.path.abspath(self.journal)), os.O_RDONLY | os.O_DIRECTORY)
                try:
                    os.fsync(directory)
                finally:
                    os.close(directory)
            self._journal_digest = digest
            self._journal_chain_started = True

    def _continuity_identity(self, settings):
        return snapshot_fingerprint(
            {
                # Transient stop flags are observations, not a change of session identity.
                "settings": settings.model_copy(
                    update={"communication_ok": True, "previous_stop_latched": False}
                ).model_dump(mode="json"),
                "preparation": self.preparation_fingerprint,
                "instrumentation": self.instrumentation.model_dump(mode="json") if self.instrumentation else None,
            }
        )

    def _restore_continuity(self, settings):
        if self._journal_loaded:
            return
        if self.journal is not None:
            try:
                with open(self.journal, encoding="utf-8") as stream:
                    for line in stream:
                        if not line.endswith("\n"):
                            raise ValueError("Incomplete session journal record; original history retained")
                        self._restore_record(json.loads(line), settings)
            except FileNotFoundError:
                pass
            except (KeyError, TypeError, AttributeError) as exc:
                raise ValueError("Invalid stored session journal; original history retained") from exc
        self._journal_settings = settings.model_copy(deep=True)
        self._journal_loaded = True

    def _restore_record(self, record, settings):
        if not isinstance(record, dict) or record.get("event") != "observed":
            raise ValueError("Session journal cannot be resumed; original history retained")
        if "record_fingerprint" in record:
            digest = record["record_fingerprint"]
            payload = {key: value for key, value in record.items() if key != "record_fingerprint"}
            if (
                payload.get("previous_record_fingerprint") != self._journal_digest
                or snapshot_fingerprint(payload) != digest
            ):
                raise ValueError("Stored journal fingerprint mismatch; original history retained")
        else:
            if self._journal_chain_started or "previous_record_fingerprint" in record:
                raise ValueError("Missing stored journal fingerprint; original history retained")
            # Validate legacy records structurally before continuing with a chained record.
            digest = snapshot_fingerprint(record)
        checkpoint = record["continuity"]
        report = record["report"]
        if (
            checkpoint["identity"] != self._continuity_identity(settings)
            or report["session_id"] != settings.session_id
            or report["equipment_profile_fingerprint"] != self.profile_fingerprint
            or report["stop_required"] is not False
            or report["targets"]["controller_draft"]["preparation_fingerprint"] != self.preparation_fingerprint
        ):
            raise ValueError("Stored session binding differs; original history retained")
        observed_at = report["evaluated_at_s"]
        if (
            type(observed_at) not in (int, float)
            or not math.isfinite(observed_at)
            or observed_at < 0
            or (self._last_observed_at is not None and observed_at < self._last_observed_at)
        ):
            raise ValueError("Invalid journal observation time")
        sequences = checkpoint["sequences"]
        baseline = {
            channel: CounterCheckpoint.model_validate(value) for channel, value in checkpoint["baseline"].items()
        }
        previous = {
            channel: CounterCheckpoint.model_validate(value) for channel, value in checkpoint["previous"].items()
        }
        times = self._restore_times(checkpoint, report, previous)
        self._validate_restored_maps(settings, sequences, times, baseline, previous, observed_at)
        self._baseline = baseline
        self._previous = previous
        self._sequences = sequences
        self._sample_times = times
        if self._observation_started_at is None:
            self._observation_started_at = observed_at
        self._last_observed_at = observed_at
        self._last_report = report
        self._journal_digest = digest
        self._journal_chain_started = "record_fingerprint" in record

    def _restore_times(self, checkpoint, report, previous):
        if "sample_times" in checkpoint:
            times = checkpoint["sample_times"]
        else:
            times = {
                "flow:" + name: meter["sampled_at_s"]
                for name, meter in report["meters"].items()
                if meter["status"] == "valid"
            }
            times.update(
                {
                    "process:" + name: sensor["sampled_at_s"]
                    for name, sensor in report["mode_review"]["process_observations"].items()
                }
            )
            times.update(
                {
                    "counter:" + name: counter.sampled_at_s
                    for name, counter in previous.items()
                    if counter.sampled_at_s is not None
                }
            )
        for name, meter in report["meters"].items():
            if meter["status"] != "valid" or times.get("flow:" + name) != meter["sampled_at_s"]:
                raise ValueError("Stored flow evidence differs from its report")
            declared = meter.get("counter")
            if (CounterCheckpoint.model_validate(declared) if declared is not None else None) != previous.get(name):
                raise ValueError("Stored counter differs from its report")
        for name, sensor in report["mode_review"]["process_observations"].items():
            if times.get("process:" + name) != sensor["sampled_at_s"]:
                raise ValueError("Stored process time differs from its report")
        return times

    def _validate_restored_maps(self, settings, sequences, times, baseline, previous, observed_at):
        instruments = self.instrumentation
        if instruments is None:
            raise ValueError("Stored live continuity requires declared instrumentation")
        expected = {"flow:" + name for name in instruments.flow_headers}
        expected.update("process:" + name for name in instruments.process_headers)
        if instruments.timestamped:
            expected.update("counter:" + name for name in instruments.counters)
        if (
            set(sequences) != expected
            or set(times) != expected
            or any(type(value) is not int or not 0 <= value <= 65535 for value in sequences.values())
        ):
            raise ValueError("Stored sensor mapping or sequence is invalid")
        if any(
            type(value) not in (int, float)
            or not math.isfinite(value)
            or not 0 <= observed_at - value <= settings.max_sample_age_s
            or (key in self._sample_times and value <= self._sample_times[key])
            for key, value in times.items()
        ):
            raise ValueError("Stored sensor time is invalid")
        if any(
            key in self._sequences
            and not plc_sequence_advances(
                self._sequences[key], value, self._sample_times[key], times[key], instruments.sequence_wrap
            )
            for key, value in sequences.items()
        ):
            raise ValueError("Stored sensor sequence is not increasing")
        self._validate_restored_counters(instruments, baseline, previous, times, sequences)

    def _validate_restored_counters(self, instruments, baseline, previous, times, sequences):
        if set(baseline) != set(previous) or set(previous) != set(instruments.counters):
            raise ValueError("Stored counter mapping differs")
        if self._last_observed_at is None and baseline != previous:
            raise ValueError("Initial counter baseline differs from first observation")
        if self._last_observed_at is not None and baseline != self._baseline:
            raise ValueError("Stored irrigation baseline changed")
        for name, current in previous.items():
            start = baseline[name]
            before = self._previous.get(name, start)
            if not start.epoch == before.epoch == current.epoch or not start.count <= before.count <= current.count:
                raise ValueError("Stored counter continuity is invalid")
            if instruments.timestamped:
                key = "counter:" + name
                if (
                    current.quality != "good"
                    or current.event != "normal"
                    or current.sequence != sequences[key]
                    or current.sampled_at_s != times[key]
                    or start.quality != "good"
                    or start.event != "normal"
                    or start.sequence is None
                    or start.sampled_at_s is None
                    or start.sampled_at_s > current.sampled_at_s
                ):
                    raise ValueError("Stored independent counter evidence is invalid")

    def record_interruption(self, settings, error):
        """Persist a terminal observation failure only in a verified journal scope."""
        if self._terminal_recorded:
            return
        self.dispatcher.latched = True
        self._restore_continuity(settings)
        if self._journal_settings is not None:
            settings = self._journal_settings
        wall_at = time.time()
        ordered_at = max(wall_at, self._last_observed_at if self._last_observed_at is not None else 0)
        self._record(
            {
                "event": "observation_interrupted",
                "session_id": settings.session_id,
                "evaluated_at_s": ordered_at,
                "interruption_wall_at_s": wall_at,
                "interruption_clock_regressed": wall_at < ordered_at,
                "preparation_fingerprint": self.preparation_fingerprint,
                "profile_fingerprint": self.profile_fingerprint,
                "last_verified_observed_at_s": self._last_observed_at,
                "last_verified_volumes": self._last_report["feedback"]["session_volumes"] if self._last_report else {},
                "failure": type(error).__name__,
                "detail": str(error),
                "hardware_command": False,
                "automatic_restart_allowed": False,
            }
        )
        self._terminal_recorded = True

    def _measure(self, settings, approved):
        mode = settings.mode_settings
        if self.instrumentation is None:
            if approved or mode.industrial_review or mode.require_dual_ec or mode.mode != "proportional":
                raise ValueError("Dispatch requires explicit PLC instrumentation")
            return read_flow_observations(self.dispatcher.transport, settings.profile), mode, {}
        if any(
            getattr(mode, name + "_reading") is not None
            for name in ("ec", "ec_inlet", "ph", "ph_inlet", "pressure", "level", "temperature", "temperature_inlet")
        ):
            raise ValueError("Live process measurements cannot be supplied by the caller")
        samples, process, sequences = read_instrumentation(
            self.dispatcher.transport,
            settings.profile,
            self.instrumentation,
            self._sequences,
            previous_times=self._sample_times,
            max_age=settings.max_sample_age_s,
        )
        if approved and (
            mode.pressure_limit is None
            or mode.level_limit is None
            or not {"pressure_reading", "level_reading"} <= set(process)
        ):
            raise ValueError("Live dispatch requires pressure and level interlocks and valid measurements")
        if (mode.require_dual_ec or mode.industrial_review) and (
            not self.instrumentation.timestamped or not {"ec_reading", "ec_inlet_reading"} <= set(process)
        ):
            raise ValueError("Dual EC requires two independently timestamped PLC measurements")
        if mode.industrial_review and not {"ph_reading", "ph_inlet_reading"} <= set(process):
            raise ValueError("Industrial review requires two independently timestamped pH measurements")
        if approved and any(sample.counter is None for sample in samples.values()):
            raise ValueError("Live dispatch requires cumulative counters for all measured channels")
        return samples, mode.model_copy(update=process), sequences

    def _policy_mode(self, mode, now):
        correction = mode.ec_adjustment
        policy = mode.model_dump(
            exclude={
                "ec_reading",
                "ec_inlet_reading",
                "ph_reading",
                "ph_inlet_reading",
                "pressure_reading",
                "level_reading",
                "temperature_reading",
                "temperature_inlet_reading",
            }
        )
        if correction is not None:
            policy["ec_adjustment"] = correction.model_dump(exclude={"previous_multiplier", "last_change_at_s"})
        if self._policy is None:
            self._policy = policy
        elif policy != self._policy:
            raise ValueError("Live mode or approved policy changed; explicit new session required")
        if correction is not None:
            if self._observation_started_at is None:
                self._observation_started_at = now
            previous, changed = self._ec_checkpoint or (1.0, self._observation_started_at)
            correction = correction.model_copy(update={"previous_multiplier": previous, "last_change_at_s": changed})
            mode = mode.model_copy(update={"ec_adjustment": correction})
        return mode

    def step(self, plan, settings, *, local_operator_approved=False):
        with self._lock:
            if self.dispatcher.latched:
                raise ValueError("Local session is latched; operator intervention required")
            try:
                if local_operator_approved:
                    raise ValueError(
                        "Wired session is observation-only until independent PLC command safety acceptance"
                    )
                return self._step(plan, settings, local_operator_approved)
            except (Exception, KeyboardInterrupt) as exc:
                # Even an unexpected software fault must fail closed at the session boundary.
                self.dispatcher.latched = True
                if self._journal_loaded and not local_operator_approved:
                    self.record_interruption(settings, exc)
                raise

    def _step(self, plan, settings, approved):
        if (
            settings.profile.descriptor()["fingerprint"] != self.profile_fingerprint
            or settings.profile_fingerprint != self.profile_fingerprint
            or settings.gateway_frame is not None
            or settings.samples
            or settings.counter_baselines
            or settings.previous_counters
        ):
            raise ValueError("Live step requires matching local Modbus profile and no supplied observations")
        if approved and self.journal is None:
            raise ValueError("Live dispatch requires a local durable journal")
        # Verify the journal scope before recording any bound session fault.
        # A foreign profile or damaged journal must never receive new records.
        self._restore_continuity(settings)
        if not settings.communication_ok or settings.previous_stop_latched:
            raise ValueError("Local session has lost communication or is stopped")
        binding = settings.profile.modbus_read
        if binding is None or getattr(self.dispatcher.transport, "unit_id", None) != binding.unit_id:
            raise ValueError("Transport unit differs from approved profile")
        endpoint = settings.profile.wired_endpoint
        if endpoint is None or not endpoint.matches_transport(self.dispatcher.transport):
            raise ValueError("Transport endpoint differs from approved profile")
        policy = (
            settings.session_id,
            settings.max_sample_age_s,
            settings.max_channel_skew_s,
            settings.max_observation_gap_s,
            settings.minimum_main_flow_m3_h,
            settings.tolerance_percent,
            settings.main_flow_basis,
            settings.simultaneous_max_flow_l_per_h,
            {key: value.model_dump() for key, value in settings.pumps.items()},
        )
        if self._session_policy is None:
            self._session_policy = policy
        elif self._session_policy != policy:
            raise ValueError("Approved session configuration changed")
        if settings.panel_intent is not None or settings.panel_receipt_reference is not None:
            raise ValueError("Panel request preparation and receipt review are not wired session settings")
        if approved:
            self._validate_command_prerequisites(settings)
        self._check_observation_watchdog(settings)
        # Finish the complete scan deadline check before publishing any observation.
        with read_budget(self.dispatcher.transport, settings.max_sample_age_s):
            samples, mode, sequences = self._measure(settings, approved)
        self._check_observation_watchdog(settings)
        now = time.time()
        times = {"flow:" + name: sample.sampled_at_s for name, sample in samples.items()}
        times.update(
            {
                "process:" + name: reading.sampled_at_s
                for name in (
                    "ec",
                    "ec_inlet",
                    "ph",
                    "ph_inlet",
                    "pressure",
                    "level",
                    "temperature",
                    "temperature_inlet",
                )
                if (reading := getattr(mode, name + "_reading")) is not None
            }
        )
        times.update(
            {
                "counter:" + name: sample.counter.sampled_at_s
                for name, sample in samples.items()
                if sample.counter is not None and sample.counter.sampled_at_s is not None
            }
        )
        if self._last_observed_at is not None and now < self._last_observed_at:
            raise ModbusError("Runtime clock moved backwards; session continuity unavailable")
        if any(
            not 0 <= now - value <= settings.max_sample_age_s
            or (key in self._sample_times and value <= self._sample_times[key])
            for key, value in times.items()
        ):
            raise ModbusError("Stale, future or non-increasing session sensor time")
        mode = self._policy_mode(mode, now)
        counters = {channel: sample.counter for channel, sample in samples.items() if sample.counter is not None}
        baseline = self._baseline or counters
        previous = self._previous or counters
        current = settings.model_copy(
            update={
                "samples": samples,
                "mode_settings": mode,
                "evaluated_at_s": now,
                "communication_ok": True,
                "counter_baselines": baseline,
                "previous_counters": previous,
            }
        )
        report = preview_injection_session(plan, current)
        feedback_gap = min(settings.max_sample_age_s, settings.max_observation_gap_s or settings.max_sample_age_s)
        extend_feedback_history(report, self._last_report, feedback_gap)
        targets = report["targets"]
        if report["stop_required"] or targets is None:
            self._record(
                {
                    "event": "stop_required",
                    "session_id": settings.session_id,
                    "evaluated_at_s": now,
                    "preparation_fingerprint": self.preparation_fingerprint,
                    "profile_fingerprint": self.profile_fingerprint,
                    "last_verified_observed_at_s": self._last_observed_at,
                    "report": report,
                }
            )
            self._terminal_recorded = True
            raise ModbusError("Live observations or preparation require stop")
        if targets["controller_draft"]["preparation_fingerprint"] != self.preparation_fingerprint:
            raise ValueError("Approved preparation fingerprint changed")
        output = {
            "report": report,
            "live_observations": True,
            "dispatch": None,
            "local_setpoint_review": self._review_local_setpoints(report),
        }
        output["command_prerequisite_review"] = self._command_prerequisite_review(
            settings, report, output["local_setpoint_review"]
        )
        self._check_observation_watchdog(settings)
        completed_at = time.time()
        if any(not 0 <= completed_at - value <= settings.max_sample_age_s for value in times.values()):
            raise ModbusError("Measurements expired before observation record")
        self._record(
            {
                "event": "observed",
                "session_id": settings.session_id,
                "evaluated_at_s": now,
                "preparation_fingerprint": self.preparation_fingerprint,
                "profile_fingerprint": self.profile_fingerprint,
                "volume_record": {
                    "source": "local_plc_counter",
                    "main_flow_basis": settings.main_flow_basis,
                    "channels": report["feedback"]["session_volumes"],
                    "product_amounts_calculated": report["session_material_amounts"],
                },
                "report": report,
                "local_setpoint_review": output["local_setpoint_review"],
                "continuity": {
                    "identity": self._continuity_identity(settings),
                    "baseline": {key: value.model_dump(mode="json") for key, value in baseline.items()},
                    "previous": {key: value.model_dump(mode="json") for key, value in (previous | counters).items()},
                    "sequences": self._sequences | sequences,
                    "sample_times": times,
                },
            }
        )
        if approved:
            if output["local_setpoint_review"]["status"] != "encoding_and_inventory_reviewed":
                raise ModbusError("Local setpoint review did not approve encoding and inventory")
            checked_at = time.time()
            if any(not 0 <= checked_at - value <= settings.max_sample_age_s for value in times.values()):
                raise ModbusError("Measurements expired before dispatch")
            pressure = mode.pressure_reading
            if pressure is None or any(
                not math.isclose(pressure.value, point.operating_pressure_bar, rel_tol=1e-9, abs_tol=1e-9)
                for point in settings.pumps.values()
            ):
                raise ModbusError("Measured common operating pressure differs from pump calibration")
            self._check_remaining_inventory(report)
            binding = {
                "session_id": settings.session_id,
                "profile_fingerprint": self.profile_fingerprint,
                "preparation_fingerprint": self.preparation_fingerprint,
            }
            # Record uncertainty before the transaction. A crash or rejected ACK
            # must not leave a resumable observation-only journal.
            self._record(
                {
                    **binding,
                    "event": "dispatch_pending",
                    "evaluated_at_s": checked_at,
                    "register_estimates": output["local_setpoint_review"]["register_estimates"],
                }
            )
            checked_at = time.time()
            if any(not 0 <= checked_at - value <= settings.max_sample_age_s for value in times.values()):
                raise ModbusError("Measurements expired while recording command intent")
            output["dispatch"] = self.dispatcher.send(
                report["mode_review"]["pump_setpoints"], local_operator_approved=True
            )
            self._record(
                {
                    **binding,
                    "event": "acknowledged",
                    "evaluated_at_s": output["dispatch"]["verified_at_s"],
                    "dispatch": output["dispatch"],
                }
            )
            adjustment = report["mode_review"]["ec_adjustment"]
            if adjustment is not None:
                self._ec_checkpoint = (adjustment["multiplier"], adjustment["last_change_at_s"])
        self._last_observed_at = now
        self._last_cycle_monotonic = time.monotonic()
        self._last_report = report
        self._sample_times = times
        self._baseline = baseline
        self._previous = previous | counters
        self._sequences.update(sequences)
        return output

    def _check_observation_watchdog(self, settings):
        maximum = settings.max_observation_gap_s or settings.max_sample_age_s
        if self._last_observed_at is None:
            return
        wall_gap = time.time() - self._last_observed_at
        monotonic_gap = (
            time.monotonic() - self._last_cycle_monotonic if self._last_cycle_monotonic is not None else wall_gap
        )
        if not 0 <= wall_gap <= maximum or not 0 <= monotonic_gap <= maximum:
            raise ModbusError("Observation watchdog expired; a new local session is required")

    def _validate_command_prerequisites(self, settings):
        if self.journal is None:
            raise ValueError("Live dispatch requires a local durable journal")
        if self.instrumentation is None or not self.instrumentation.timestamped:
            raise ValueError("Command preparation requires independently timestamped PLC instrumentation")
        if self.instrumentation != settings.profile.live_instrumentation:
            raise ValueError("Command instrumentation must match the confirmed equipment profile")
        if set(self.instrumentation.counters) != set(settings.profile.flowmeters):
            raise ValueError("Command preparation requires all independent PLC counters")
        self.dispatcher.mailbox.validate_measurements(settings.profile, self.instrumentation)
        mode = settings.mode_settings
        if mode.pressure_limit is None or mode.level_limit is None:
            raise ValueError("Command preparation requires explicit pressure and level interlocks")
        if not {"pressure", "level"} <= set(self.instrumentation.process):
            raise ValueError("Command preparation requires independent pressure and level measurements")
        for channel in self.dispatcher.mailbox.channel_order:
            curve = settings.profile.pump_curves.get(channel)
            encoding = self.dispatcher.mailbox.encodings[channel]
            if curve is None or encoding.unit is None or encoding.unit != curve.unit:
                raise ValueError("Every live register encoding must declare the calibrated pump unit")

    def _command_prerequisite_review(self, settings, report, setpoint_review):
        result = {
            "status": "blocked",
            "reasons": [],
            "physical_dispatch_authorized": False,
            "hardware_command": False,
            "commissioning_required": True,
        }
        try:
            self._validate_command_prerequisites(settings)
        except (ValueError, OverflowError) as exc:
            result["reasons"].append(str(exc))
        if report["stop_required"] or setpoint_review["status"] != "encoding_and_inventory_reviewed":
            result["reasons"].append("local_setpoint_review_blocked")
        sensors = report["mode_review"]["process_observations"]
        if any(sensors.get(name, {}).get("status") != "valid" for name in ("pressure", "level")):
            result["reasons"].append("pressure_or_level_evidence_invalid")
        if any(meter["counter_status"] != "calculated_from_counter" for meter in report["meters"].values()):
            result["reasons"].append("independent_counter_evidence_invalid")
        if not result["reasons"]:
            result["status"] = "software_prerequisites_reviewed"
        return result

    def _review_local_setpoints(self, report):
        """Review the existing mailbox encoding and inventory without performing any write."""
        result = {"status": "blocked", "hardware_command": False, "authorization": "not_authorized"}
        if report["stop_required"]:
            return {**result, "reason": "session_stop_required"}
        if report["mode_review"]["setpoint_review"]["status"] != "calibrated_candidate":
            return {**result, "reason": "calibrated_setpoints_incomplete"}
        pressure = report["mode_review"]["process_observations"].get("pressure")
        if pressure is not None and (
            pressure["status"] != "valid"
            or any(
                not math.isclose(
                    pressure["value"], row["operating_point"]["operating_pressure_bar"], rel_tol=1e-9, abs_tol=1e-9
                )
                for row in report["targets"]["channels"]
            )
        ):
            return {**result, "reason": "measured_line_pressure_differs_from_declared_operating_point"}
        try:
            values = self.dispatcher.mailbox.encode_setpoints(
                report["mode_review"]["pump_setpoints"], require_declared_units=True
            )
            self._check_remaining_inventory(report)
        except (ValueError, OSError, OverflowError) as exc:
            return {**result, "reason": str(exc)}
        return {
            **result,
            "status": "encoding_and_inventory_reviewed",
            "channel_order": self.dispatcher.mailbox.channel_order,
            "register_estimates": values,
            "lease_ms": self.dispatcher.mailbox.lease_ms,
            "requires_independent_plc_safety_acceptance": True,
        }

    def _check_remaining_inventory(self, report):
        """Do not renew a lease if the recorded remaining stock cannot cover it."""
        effective = report["mode_review"]["effective_flow_targets_l_per_h"]
        fixed = report["mode_review"]["fixed_session_budget"]
        for row in report["targets"]["channels"]:
            channel = row["channel_id"]
            volume = report["meters"][channel]["session_volume_m3"]
            inventory = row["available_liters"]
            flow = effective.get(channel, row["required_flow_l_per_h"])
            lease_volume = flow * self.dispatcher.mailbox.lease_ms / 3_600_000
            if volume is None or inventory is None or inventory - volume * 1000 < lease_volume:
                raise ModbusError("Remaining measured inventory cannot cover the next PLC lease")
            if fixed is not None and lease_volume > report["mode_review"]["fixed_session"][channel]["remaining_liters"]:
                raise ModbusError("Fixed-session target cannot cover a complete lease")
        if fixed is not None:
            main_flow = report["meters"]["main"]["flow_m3_h"] * 1000
            water_lease = main_flow * self.dispatcher.mailbox.lease_ms / 3_600_000
            if water_lease > fixed["water_remaining_liters"]:
                raise ModbusError("Remaining water cannot cover a complete lease")
