"""Explicit PLC measurement contract; quality and sequence originate in the local PLC."""

import time

from .industrial_modbus import ModbusError, read_registers
from .injection_control import ProcessReading
from .injection_equipment import LiveInstrumentation as LiveInstrumentation
from .injection_equipment import plc_sequence_advances
from .injection_session import CounterCheckpoint, MeterObservation


class SensorEvidenceError(ModbusError):
    """A received sample is invalid; the transport itself may still be healthy."""


def _epoch_seconds(words):
    milliseconds = 0
    for word in words:
        milliseconds = (milliseconds << 16) | word
    if milliseconds > 2**53 - 1:
        raise SensorEvidenceError("PLC timestamp exceeds exact millisecond range")
    return milliseconds / 1000


def _quality_sequence(quality, sequence, key, previous, previous_times, sampled_at, allow_wrap):
    if quality != 1 or (
        key in previous
        and not plc_sequence_advances(previous[key], sequence, previous_times.get(key), sampled_at, allow_wrap)
    ):
        raise SensorEvidenceError(f"Invalid or non-increasing PLC sample: {key}")


def _check_time(key, sampled_at, previous_times, clock, max_age):
    if max_age is not None and not 0 <= clock() - sampled_at <= max_age:
        raise SensorEvidenceError(f"Stale or future PLC sample: {key}")
    if key in previous_times and sampled_at <= previous_times[key]:
        raise SensorEvidenceError(f"Non-increasing PLC sample time: {key}")


def _sample(transport, mapping, address, key, context):
    started = context["clock"]()
    header_size = 6 if context["timestamped"] else 2
    quality, sequence, *words = read_registers(transport, mapping.function, address, mapping.quantity + header_size)
    sampled_at = _epoch_seconds(words[:4]) if context["timestamped"] else started
    _quality_sequence(
        quality, sequence, key, context["previous"], context["previous_times"], sampled_at, context["allow_wrap"]
    )
    _check_time(key, sampled_at, context["previous_times"], context["clock"], context["max_age"])
    try:
        raw = mapping.decode(words[4:] if context["timestamped"] else words)
    except (ValueError, OverflowError) as exc:
        raise SensorEvidenceError(f"Invalid register conversion: {key}") from exc
    return raw, sampled_at, sequence


def _validate_process_value(profile, name, value):
    """Reject values outside physical or operator-declared sensor calibration limits."""
    if name in {"ph", "ph_inlet"} and not 0 <= value <= 14:
        raise SensorEvidenceError(f"Outside physical pH range: process:{name}")
    if name in {"ec", "ec_inlet"} and value < 0:
        raise SensorEvidenceError(f"Negative EC measurement: process:{name}")
    if name in {"pressure", "level"} and value < 0:
        raise SensorEvidenceError(f"Negative physical process measurement: process:{name}")
    if name in {"temperature", "temperature_inlet"} and value < -273.15:
        raise SensorEvidenceError(f"Below absolute zero: process:{name}")
    module = profile.chemistry_module
    declaration = module.sensors.get(name) if module is not None else None
    if declaration is not None and not declaration.minimum <= value <= declaration.maximum:
        raise SensorEvidenceError(f"Outside declared sensor calibration: process:{name}")


def _counter(transport, address, key, context):
    if not context["timestamped"]:
        epoch, high, low = read_registers(transport, 3, address, 3)
        return CounterCheckpoint(epoch=str(epoch), count=(high << 16) | low), None
    quality, sequence, *words = read_registers(transport, 3, address, 9)
    sampled_at = _epoch_seconds(words[:4])
    _quality_sequence(
        quality, sequence, key, context["previous"], context["previous_times"], sampled_at, context["allow_wrap"]
    )
    _check_time(key, sampled_at, context["previous_times"], context["clock"], context["max_age"])
    epoch_event, high, low = words[4:]
    event_code = epoch_event >> 14
    if event_code == 3:
        raise SensorEvidenceError(f"Unknown PLC counter event: {key}")
    return CounterCheckpoint(
        epoch=str(epoch_event & 0x3FFF),
        count=(high << 16) | low,
        sampled_at_s=sampled_at,
        quality="good",
        sequence=sequence,
        event=("normal", "reset", "overflow")[event_code],
    ), sequence


def read_instrumentation(
    transport, profile, instruments, previous, clock=time.time, *, previous_times=None, max_age=None, faults=None
):
    """Read declared blocks; optional diagnostic isolation never suppresses a transport failure."""
    instruments.validate_profile(profile)
    context = {
        "previous": previous,
        "previous_times": previous_times or {},
        "clock": clock,
        "max_age": max_age,
        "timestamped": instruments.timestamped,
        "allow_wrap": instruments.timestamped and instruments.sequence_wrap,
    }
    sequences = {}
    flows = {}
    process = {}
    provenance = "plc" if instruments.timestamped else "host_read"
    for channel, mapping in profile.modbus_read.meters.items():
        key = "flow:" + channel
        flow = None
        try:
            raw, started, sequence = _sample(transport, mapping, instruments.flow_headers[channel], key, context)
            try:
                profile.flowmeters[channel].convert(raw)
            except (ValueError, OverflowError) as exc:
                raise SensorEvidenceError(f"Outside declared calibration: {key}") from exc
            flow = (raw, started)
            sequences[key] = sequence
        except SensorEvidenceError as exc:
            if faults is None:
                raise
            faults[key] = str(exc)
        counter = None
        if channel in instruments.counters:
            counter_key = "counter:" + channel
            try:
                counter, sequence = _counter(transport, instruments.counters[channel], counter_key, context)
                if sequence is not None and flow is not None:
                    sequences[counter_key] = sequence
            except SensorEvidenceError as exc:
                if faults is None:
                    raise
                faults[counter_key] = str(exc)
        if flow is not None:
            raw, started = flow
            flows[channel] = MeterObservation(
                sampled_at_s=started,
                quality="good",
                raw_unit="register",
                raw=raw,
                counter=counter,
                sample_time_source=provenance,
            )
    for name, mapping in instruments.process.items():
        key = "process:" + name
        try:
            raw, started, sequence = _sample(transport, mapping, instruments.process_headers[name], key, context)
            _validate_process_value(profile, name, raw)
        except SensorEvidenceError as exc:
            if faults is None:
                raise
            faults[key] = str(exc)
            continue
        sequences[key] = sequence
        unit = {
            "pressure": "bar",
            "level": "L",
            "ec": "mS/cm",
            "ec_inlet": "mS/cm",
            "ph": "pH",
            "ph_inlet": "pH",
            "temperature": "°C",
            "temperature_inlet": "°C",
        }[name]
        process[name + "_reading"] = ProcessReading(
            sampled_at_s=started,
            quality="good",
            value=raw,
            unit=unit,
            temperature_basis_c=instruments.ec_temperature_basis_c if name in {"ec", "ec_inlet"} else None,
            sample_time_source=provenance,
        )
    return flows, process, sequences
