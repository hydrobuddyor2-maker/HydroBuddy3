import struct

import pytest

from horticalc.industrial_measurements import LiveInstrumentation, read_instrumentation
from horticalc.industrial_modbus import ModbusError
from horticalc.injection_equipment import EquipmentProfile


class RegisterPeer:
    def __init__(self):
        self.words = {10: [1, 7, 100], 20: [1, 7, 25], 30: [3, 0, 1000]}

    def exchange(self, pdu):
        function, address, count = struct.unpack(">BHH", pdu)
        words = self.words[address]
        assert count == len(words)
        return bytes([function, count * 2]) + struct.pack(">" + "H" * count, *words)


def _mapping(address):
    return {"address": address, "function": 3, "encoding": "uint16", "scale": 0.1}


def _inputs():
    profile = EquipmentProfile(
        profile_id="local",
        revision=1,
        name="Local PLC",
        transport="modbus_tcp",
        modbus_read={"unit_id": 1, "meters": {"main": _mapping(12)}},
        flowmeters={
            "main": {
                "raw_unit": "register",
                "raw_low": 0,
                "raw_high": 100,
                "flow_low_m3_h": 0,
                "flow_high_m3_h": 100,
                "pulses_per_liter": 10,
            }
        },
    )
    instruments = LiveInstrumentation(
        flow_headers={"main": 10},
        process_headers={"ec": 20},
        process={"ec": _mapping(22)},
        counters={"main": 30},
        ec_temperature_basis_c=25,
    )
    return profile, instruments


def test_live_instrumentation_quality_counter_and_ec():
    peer = RegisterPeer()
    profile, instruments = _inputs()
    flow, process, sequence = read_instrumentation(peer, profile, instruments, {}, clock=lambda: 100)
    assert flow["main"].raw == pytest.approx(10)
    assert flow["main"].counter.count == 1000
    assert flow["main"].counter.epoch == "3"
    assert process["ec_reading"].value == pytest.approx(2.5)
    assert process["ec_reading"].temperature_basis_c == 25
    assert sequence == {"flow:main": 7, "process:ec": 7}
    with pytest.raises(ModbusError, match="non-increasing"):
        read_instrumentation(peer, profile, instruments, sequence)
    peer.words[10] = [0, 8, 100]
    with pytest.raises(ModbusError, match="Invalid"):
        read_instrumentation(peer, profile, instruments, sequence)


def test_live_instrumentation_rejects_unqualified_mapping():
    profile, instruments = _inputs()
    instruments.flow_headers["main"] = 9
    with pytest.raises(ValueError, match="contiguous"):
        read_instrumentation(RegisterPeer(), profile, instruments, {})


def test_overlapping_counter_block_is_rejected():
    profile, instruments = _inputs()
    instruments.counters["main"] = 10
    with pytest.raises(ValueError, match="overlap"):
        read_instrumentation(RegisterPeer(), profile, instruments, {})


def test_live_temperature_is_read_from_declared_register_and_requires_fresh_sequence():
    peer = RegisterPeer()
    profile, instruments = _inputs()
    instruments.process_headers["temperature"] = 40
    instruments.process["temperature"] = instruments.process["ec"].model_copy(update={"address": 42})
    peer.words[40] = [1, 8, 247]
    _, process, sequence = read_instrumentation(peer, profile, instruments, {}, clock=lambda: 100)
    assert process["temperature_reading"].value == pytest.approx(24.7)
    assert process["temperature_reading"].unit == "°C"
    assert process["temperature_reading"].quality == "good"
    assert process["temperature_reading"].sampled_at_s == 100
    assert sequence["process:temperature"] == 8
    peer.words[10][1] += 1
    peer.words[20][1] += 1
    with pytest.raises(ModbusError, match="process:temperature"):
        read_instrumentation(peer, profile, instruments, sequence)


def test_timestamped_plc_measurement_and_independent_counter_quality():
    profile, instruments = _inputs()
    instruments.timestamped = True
    profile.modbus_read.meters["main"] = profile.modbus_read.meters["main"].model_copy(update={"address": 16})
    instruments.process["ec"] = instruments.process["ec"].model_copy(update={"address": 26})
    peer = RegisterPeer()
    peer.words = {
        10: [1, 7, 0, 0, 1, 34464, 100],
        20: [1, 7, 0, 0, 1, 34464, 25],
        30: [1, 8, 0, 0, 1, 34964, 3, 0, 1000],
    }
    flow, process, sequences = read_instrumentation(peer, profile, instruments, {}, clock=lambda: 101)
    assert flow["main"].sampled_at_s == 100
    assert flow["main"].sample_time_source == "plc"
    assert process["ec_reading"].sampled_at_s == 100
    assert flow["main"].counter.sampled_at_s == 100.5
    assert flow["main"].counter.quality == "good"
    assert flow["main"].counter.sequence == 8
    assert sequences["counter:main"] == 8
    peer.words[10][1] += 1
    peer.words[20][1] += 1
    with pytest.raises(ModbusError, match="Non-increasing PLC sample time: flow:main"):
        read_instrumentation(
            peer,
            profile,
            instruments,
            sequences,
            clock=lambda: 101,
            previous_times={"flow:main": 100},
            max_age=2,
        )
    with pytest.raises(ModbusError, match="counter:main"):
        read_instrumentation(peer, profile, instruments, sequences)
    peer.words[30][1] += 1
    peer.words[30][6] = (2 << 14) | 3
    flow, _, _ = read_instrumentation(peer, profile, instruments, sequences)
    assert flow["main"].counter.event == "overflow"
    peer.words[30][0] = 0
    with pytest.raises(ModbusError, match="counter:main"):
        read_instrumentation(peer, profile, instruments, sequences)


def test_c11_explicit_sequence_rollover_requires_newer_timestamp():
    profile, instruments = _inputs()
    instruments.timestamped = True
    instruments.sequence_wrap = True
    profile.modbus_read.meters["main"] = profile.modbus_read.meters["main"].model_copy(update={"address": 16})
    instruments.process["ec"] = instruments.process["ec"].model_copy(update={"address": 26})
    peer = RegisterPeer()
    peer.words = {
        10: [1, 0, 0, 0, 1, 34464, 100],
        20: [1, 0, 0, 0, 1, 34464, 25],
        30: [1, 0, 0, 0, 1, 34964, 3, 0, 1000],
    }
    keys = ("flow:main", "process:ec", "counter:main")
    prior = dict.fromkeys(keys, 65535)
    prior_times = dict.fromkeys(keys, 99.0)
    _, _, sequences = read_instrumentation(
        peer, profile, instruments, prior, clock=lambda: 101, previous_times=prior_times, max_age=2
    )
    assert sequences == dict.fromkeys(keys, 0)
    with pytest.raises(ModbusError):
        read_instrumentation(peer, profile, instruments, prior, clock=lambda: 101)
    instruments.sequence_wrap = False
    with pytest.raises(ModbusError):
        read_instrumentation(peer, profile, instruments, prior, clock=lambda: 101, previous_times=prior_times)


def test_c11_diagnostic_sensor_fault_does_not_hide_independent_valid_flow():
    profile, instruments = _inputs()
    peer = RegisterPeer()
    peer.words[20][0] = 0
    faults = {}
    flow, process, sequences = read_instrumentation(peer, profile, instruments, {}, clock=lambda: 100, faults=faults)
    assert flow["main"].quality == "good"
    assert flow["main"].counter.count == 1000
    assert process == {}
    assert sequences == {"flow:main": 7}
    assert set(faults) == {"process:ec"}
    with pytest.raises(ModbusError):
        read_instrumentation(peer, profile, instruments, {}, clock=lambda: 100)


def test_c16_independent_inlet_and_outlet_registers():
    peer = RegisterPeer()
    profile, instruments = _inputs()
    instruments.process_headers["ec_inlet"] = 40
    instruments.process["ec_inlet"] = instruments.process["ec"].model_copy(update={"address": 42})
    peer.words[40] = [1, 8, 7]
    _, process, sequences = read_instrumentation(peer, profile, instruments, {}, clock=lambda: 100)
    assert process["ec_inlet_reading"].value == pytest.approx(0.7)
    assert process["ec_reading"].value == pytest.approx(2.5)
    assert process["ec_inlet_reading"].temperature_basis_c == 25
    assert sequences["process:ec_inlet"] == 8
    instruments.ec_temperature_basis_c = None
    with pytest.raises(ValueError, match="25 C"):
        read_instrumentation(peer, profile, instruments, {})
    instruments.ec_temperature_basis_c = 25
    instruments.process_headers["ec_inlet"] = 20
    instruments.process["ec_inlet"] = instruments.process["ec"]
    with pytest.raises(ValueError, match="overlap"):
        read_instrumentation(peer, profile, instruments, {})


def test_c16_four_independent_process_sensor_registers():
    peer = RegisterPeer()
    profile, instruments = _inputs()
    for name, address, raw in (("ec_inlet", 40, 7), ("ph", 50, 61), ("ph_inlet", 60, 75)):
        instruments.process_headers[name] = address
        instruments.process[name] = instruments.process["ec"].model_copy(update={"address": address + 2})
        peer.words[address] = [1, 8, raw]
    _, process, sequences = read_instrumentation(peer, profile, instruments, {}, clock=lambda: 100)
    assert process["ec_inlet_reading"].value == pytest.approx(0.7)
    assert process["ec_reading"].value == pytest.approx(2.5)
    assert process["ph_reading"].value == pytest.approx(6.1)
    assert process["ph_inlet_reading"].value == pytest.approx(7.5)
    assert process["ph_inlet_reading"].unit == "pH"
    assert sequences["process:ph_inlet"] == 8
    instruments.process_headers["ph_inlet"] = 50
    instruments.process["ph_inlet"] = instruments.process["ph"]
    with pytest.raises(ValueError, match="overlap"):
        read_instrumentation(peer, profile, instruments, {})


def test_c16_declared_sensor_calibration_range_is_enforced_without_hiding_valid_sensor():
    profile, instruments = _inputs()
    profile_data = profile.model_dump()
    profile_data["chemistry_module"] = {
        "module_id": "chem-1",
        "model": "declared-module",
        "sensors": {
            name: {
                "sensor_id": "sensor-" + name,
                "input_id": "input-" + name,
                "interface": "4-20mA",
                "calibration_reference": "field-calibration-2026",
                "minimum": 3 if name == "ec" else 0,
                "maximum": 4 if name == "ec" else 14,
            }
            for name in ("ec", "ec_inlet", "ph", "ph_inlet")
        },
    }
    profile = EquipmentProfile.model_validate(profile_data)
    instruments.process_headers["ec_inlet"] = 40
    instruments.process["ec_inlet"] = instruments.process["ec"].model_copy(update={"address": 42})
    peer = RegisterPeer()
    peer.words[40] = [1, 8, 35]
    faults = {}
    _, process, sequences = read_instrumentation(peer, profile, instruments, {}, clock=lambda: 100, faults=faults)
    assert "ec_reading" not in process
    assert process["ec_inlet_reading"].value == pytest.approx(3.5)
    assert faults["process:ec"] == "Outside declared sensor calibration: process:ec"
    assert sequences == {"flow:main": 7, "process:ec_inlet": 8}


def test_c16_physical_pH_range_is_enforced_even_without_optional_module_declaration():
    profile, instruments = _inputs()
    instruments.process_headers["ph"] = 40
    instruments.process["ph"] = instruments.process["ec"].model_copy(update={"address": 42})
    peer = RegisterPeer()
    peer.words[40] = [1, 8, 150]
    faults = {}
    _, process, sequences = read_instrumentation(peer, profile, instruments, {}, clock=lambda: 100, faults=faults)
    assert set(process) == {"ec_reading"}
    assert process["ec_reading"].value == pytest.approx(2.5)
    assert sequences == {"flow:main": 7, "process:ec": 7}
    assert faults["process:ph"] == "Outside physical pH range: process:ph"


@pytest.mark.parametrize(
    "name,raw,error",
    [
        ("temperature", -3000, "Below absolute zero"),
        ("temperature_inlet", -3000, "Below absolute zero"),
        ("pressure", -10, "Negative physical"),
        ("level", -10, "Negative physical"),
    ],
)
def test_c11_physical_sensor_guards_reject_invalid_values_without_advancing_sequence(name, raw, error):
    peer = RegisterPeer()
    profile, instruments = _inputs()
    instruments.process_headers[name] = 40
    instruments.process[name] = instruments.process["ec"].model_copy(update={"address": 42, "encoding": "int16"})
    peer.words[40] = [1, 8, raw & 0xFFFF]
    faults = {}
    _, process, sequences = read_instrumentation(peer, profile, instruments, {}, clock=lambda: 100, faults=faults)
    assert name + "_reading" not in process
    assert "process:" + name not in sequences
    assert error in faults["process:" + name]
    assert process["ec_reading"].value == pytest.approx(2.5)


def test_c11_valid_negative_celsius_sample_uses_signed_plc_calibration():
    peer = RegisterPeer()
    profile, instruments = _inputs()
    instruments.process_headers["temperature"] = 40
    instruments.process["temperature"] = instruments.process["ec"].model_copy(
        update={"address": 42, "encoding": "int16"}
    )
    peer.words[40] = [1, 8, (-250) & 0xFFFF]
    _, process, sequences = read_instrumentation(peer, profile, instruments, {}, clock=lambda: 100)
    assert process["temperature_reading"].value == pytest.approx(-25)
    assert process["temperature_reading"].unit == "°C"
    assert sequences["process:temperature"] == 8
