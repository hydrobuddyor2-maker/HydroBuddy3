import csv
import io
import json
import os
import socket
import struct
import subprocess
import sys
import threading
import time

import pytest

from horticalc.industrial_modbus import ModbusError, ModbusTCP
from horticalc.industrial_runner import (
    ConnectionProbeConfig,
    LocalRunConfig,
    TCPEndpoint,
    export_session_csv,
    probe_connection,
    run_session,
    wired_exclusive,
)
from horticalc.industrial_serial import NativeSerial
from horticalc.industrial_session import LocalInjectionSession
from horticalc.injection_equipment import EquipmentProfile, RTUEndpoint
from horticalc.modbus_read import crc16


@pytest.mark.parametrize("host", ["8.8.8.8", "example.com", "0.0.0.0", "224.0.0.1"])
def test_local_endpoint_rejects_noninstallation_addresses(host):
    with pytest.raises(ValueError):
        TCPEndpoint(host=host, port=502, unit_id=1, timeout_s=1)


def test_local_endpoint_opens_declared_transport():
    endpoint = TCPEndpoint(host="192.168.10.10", port=1502, unit_id=7, timeout_s=0.1)
    transport = endpoint.open()
    assert transport.host == "192.168.10.10"
    assert transport.port == 1502
    assert transport.unit_id == 7
    assert transport.timeout == 0.1


def _probe_profile():
    return {
        "profile_id": "wired-test",
        "name": "Wired test",
        "revision": 1,
        "transport": "modbus_rtu",
        "flowmeters": {
            "main": {
                "raw_unit": "register",
                "raw_low": 0,
                "raw_high": 100,
                "flow_low_m3_h": 0,
                "flow_high_m3_h": 10,
            }
        },
        "modbus_read": {
            "unit_id": 7,
            "meters": {"main": {"address": 5, "function": 3, "encoding": "uint16", "scale": 1}},
        },
    }


def _probe_config(device):
    return {
        "schema_version": 1,
        "profile": _probe_profile(),
        "rtu": {
            "device": device,
            "baud_rate": 9600,
            "parity": "none",
            "stop_bits": 1,
            "unit_id": 7,
            "timeout_s": 1,
        },
    }


def test_probe_rejects_mismatched_unit():
    data = _probe_config("/dev/ttyS0")
    data["rtu"]["unit_id"] = 8
    with pytest.raises(ValueError, match="transport and unit"):
        ConnectionProbeConfig.model_validate(data)


@pytest.mark.skipif(os.name != "posix", reason="PTY requires POSIX; Windows driver is covered separately")
def test_probe_native_rtu_over_real_pty():
    master, slave = os.openpty()
    data = _probe_config(os.ttyname(slave))
    errors = []
    received = []

    def peer():
        try:
            request = bytearray()
            while len(request) < 8:
                request.extend(os.read(master, 8 - len(request)))
            received.append(bytes(request))
            response = bytes.fromhex("070302002a")
            os.write(master, response + struct.pack("<H", crc16(response)))
        except OSError as exc:
            errors.append(exc)

    worker = threading.Thread(target=peer, daemon=True)
    worker.start()
    try:
        report = probe_connection(ConnectionProbeConfig.model_validate(data))
        assert report["status"] == "registers_read"
        assert report["evidence_scope"] == "register_read_only"
        assert report["physical_approval"] is False
        assert report["plc_hardware_identity_verified"] is False
        assert report["hardware_command"] is False
        assert report["sensor_quality_verified"] is False
        assert report["meters"]["main"]["raw"] == 42
        assert report["meters"]["main"]["quality"] == "unknown"
        assert report["bound_equipment"]["profile"]["wired_endpoint"] == data["rtu"]
        assert report["bound_equipment"]["fingerprint"] != report["profile_fingerprint"]
        assert report["meters"]["main"]["flow_m3_h"] == pytest.approx(4.2)
        assert received[0][:6] == bytes.fromhex("070300050001")
        assert crc16(received[0][:-2]) == int.from_bytes(received[0][-2:], "little")
    finally:
        os.close(master)
        os.close(slave)
        worker.join(timeout=2)
    assert not worker.is_alive()
    assert not errors


def test_native_serial_rejects_network_and_virtual_urls():
    with pytest.raises(ValueError):
        NativeSerial("socket://127.0.0.1:502", 9600, "none", 1, 1)


def test_native_serial_explicit_port_parameters(monkeypatch):
    import serial

    port_name = "COM7" if os.name == "nt" else "/dev/ttyS0"
    if os.name == "posix":
        import stat
        from types import SimpleNamespace

        monkeypatch.setattr(
            "horticalc.industrial_serial.os",
            SimpleNamespace(name="posix", stat=lambda _: SimpleNamespace(st_mode=stat.S_IFCHR)),
        )
    calls = []

    class Port:
        in_waiting = 0

        def __init__(self, **kwargs):
            calls.append(kwargs)

        def reset_input_buffer(self):
            pass

        def write(self, data):
            return len(data)

        def read(self, size):
            return b"x" * size

        def close(self):
            calls.append("closed")

    monkeypatch.setattr(serial, "Serial", Port)
    with NativeSerial(port_name, 19200, "even", 1, 1) as stream:
        assert stream.write(b"abc") == 3
        assert stream.read(2) == b"xx"
    assert calls[0]["port"] == port_name
    assert calls[0]["baudrate"] == 19200
    assert calls[0]["parity"] == "E"
    assert calls[0]["exclusive"] == (True if os.name == "posix" else None)
    assert calls[-1] == "closed"


@pytest.mark.skipif(os.name != "posix", reason="PTY requires POSIX")
def test_rtu_observation_session_reuses_stock_service(api_client, tmp_path):
    from tests.test_injection_session import _payload

    payload = _payload(api_client)
    initial = api_client.post("/stock-solutions/plan", json=payload)
    assert initial.status_code == 200, initial.text
    report = initial.json()["session_preview"]
    assert not report["stop_required"], report
    fingerprint = report["targets"]["controller_draft"]["preparation_fingerprint"]
    settings = payload.pop("session_preview")
    settings["samples"] = {}
    settings["counter_baselines"] = {}
    settings["previous_counters"] = {}
    profile = settings["profile"]
    profile["transport"] = "modbus_rtu"
    headers = {"main": 10, "A": 20, "B": 30}
    profile["modbus_read"] = {
        "unit_id": 7,
        "meters": {
            name: {"address": address + 2, "function": 3, "encoding": "uint16", "scale": 0.01}
            for name, address in headers.items()
        },
    }
    master, slave = os.openpty()
    profile["wired_endpoint"] = _probe_config(os.ttyname(slave))["rtu"]
    settings["profile_fingerprint"] = EquipmentProfile.model_validate(profile).descriptor()["fingerprint"]
    requests = []
    errors = []

    def peer():
        try:
            for sequence in (1, 2, 3):
                for address, raw in ((10, 98), (20, 1), (30, 1)):
                    request = bytearray()
                    while len(request) < 8:
                        request.extend(os.read(master, 8 - len(request)))
                    requests.append(bytes(request))
                    assert request[:6] == struct.pack(">BBHH", 7, 3, address, 3)
                    assert crc16(request[:-2]) == int.from_bytes(request[-2:], "little")
                    response = struct.pack(">BBBHHH", 7, 3, 6, 1, sequence, raw)
                    os.write(master, response + struct.pack("<H", crc16(response)))
        except (OSError, AssertionError) as exc:
            errors.append(exc)

    point = {"units_per_register": 1, "minimum": 0, "maximum": 50, "maximum_rounding_error": 0}
    config = LocalRunConfig.model_validate(
        {
            "schema_version": 1,
            "endpoint": _probe_config(os.ttyname(slave))["rtu"],
            "stock_request": payload,
            "settings": settings,
            "preparation_fingerprint": fingerprint,
            "instrumentation": {"flow_headers": headers, "process_headers": {}, "process": {}},
            "mailbox": {
                "status_address": 100,
                "command_address": 200,
                "acknowledgement_address": 300,
                "lease_ms": 1000,
                "acknowledgement_timeout_s": 0.1,
                "channel_order": ["A", "B"],
                "encodings": {"A": point, "B": point},
            },
            "journal": tmp_path / "rtu.jsonl",
            "interval_s": 0.05,
            "maximum_steps": 2,
        }
    )
    wrong = ModbusTCP("127.0.0.1", 1, 7, 1)
    session = LocalInjectionSession(wrong, config.mailbox, fingerprint, config.settings.profile_fingerprint)
    with pytest.raises(ValueError, match="Transport endpoint differs"):
        session.step(initial.json(), config.settings)
    worker = threading.Thread(target=peer, daemon=True)
    worker.start()
    results = []
    try:
        with pytest.raises(ValueError, match="observation-only"):
            run_session(config, dispatch=True)
        run_session(config, emit=lambda line: results.append(json.loads(line)))
        assert len(results) == 2
        for result in results:
            assert result["dispatch"] is None
            assert result["live_observations"] is True
            assert not result["report"]["stop_required"]
            assert result["report"]["targets"]["final_flow_l_per_h"] == pytest.approx(1000)
        assert len(requests) == 6
        assert all(frame[1] == 3 for frame in requests)
        assert len(config.journal.read_text(encoding="utf-8").splitlines()) == 2
        run_session(config.model_copy(update={"maximum_steps": 1}), emit=lambda line: results.append(json.loads(line)))
        assert len(results) == 3
        assert results[-1]["dispatch"] is None
        records = [json.loads(line) for line in config.journal.read_text(encoding="utf-8").splitlines()]
        assert len(records) == 3
        assert records[-1]["continuity"]["sequences"] == {"flow:main": 3, "flow:A": 3, "flow:B": 3}
        assert records[0]["continuity"]["identity"] == records[-1]["continuity"]["identity"]
        assert len(requests) == 9
        assert records[1]["previous_record_fingerprint"] == records[0]["record_fingerprint"]
        assert records[2]["previous_record_fingerprint"] == records[1]["record_fingerprint"]
        assert set(records[2]["continuity"]["sample_times"]) == {"flow:main", "flow:A", "flow:B"}
        exported = io.StringIO()
        export_session_csv(config.journal, exported)
        rows = list(csv.DictReader(io.StringIO(exported.getvalue())))
        assert len(rows) == 9
        assert {row["channel"] for row in rows} == {"main", "A", "B"}
        assert all(row["preparation"] == config.preparation_fingerprint for row in rows)
        original = config.journal.read_text(encoding="utf-8")
        records[0]["continuity"]["sequences"]["flow:main"] = 0
        config.journal.write_text("".join(json.dumps(record) + "\n" for record in records), encoding="utf-8")
        damaged = config.journal.read_bytes()
        with pytest.raises(ValueError, match="fingerprint mismatch"):
            run_session(config.model_copy(update={"maximum_steps": 1}), emit=lambda line: None)
        assert config.journal.read_bytes() == damaged
        exported = io.StringIO()
        with pytest.raises(ValueError, match="Unverified"):
            export_session_csv(config.journal, exported)
        assert not exported.getvalue()
        stripped = [json.loads(line) for line in original.splitlines()]
        stripped[-1].pop("record_fingerprint")
        stripped[-1].pop("previous_record_fingerprint")
        config.journal.write_text("".join(json.dumps(row) + "\n" for row in stripped), encoding="utf-8")
        with pytest.raises(ValueError, match="Missing stored journal fingerprint"):
            run_session(config.model_copy(update={"maximum_steps": 1}), emit=lambda line: None)
        config.journal.write_text(original, encoding="utf-8")
        with pytest.raises((OSError, ValueError)):
            run_session(config.model_copy(update={"maximum_steps": 1}), emit=lambda line: None)
        terminal = json.loads(config.journal.read_text(encoding="utf-8").splitlines()[-1])
        assert terminal["event"] == "observation_interrupted"
        assert terminal["last_verified_observed_at_s"] == records[-1]["report"]["evaluated_at_s"]
        assert terminal["hardware_command"] is False
        with pytest.raises(ValueError, match="cannot be resumed"):
            run_session(config.model_copy(update={"maximum_steps": 1}), emit=lambda line: None)
    finally:
        os.close(master)
        os.close(slave)
        worker.join(timeout=2)
    assert not worker.is_alive()
    assert not errors


def test_wired_profile_endpoint_changes_fingerprint():
    data = _probe_config("/dev/ttyS0")
    profile = data["profile"]
    profile["wired_endpoint"] = data["rtu"]
    first = EquipmentProfile.model_validate(profile).descriptor()
    profile["wired_endpoint"]["device"] = "/dev/ttyS1"
    second = EquipmentProfile.model_validate(profile).descriptor()
    assert first["fingerprint"] != second["fingerprint"]
    profile["wired_endpoint"]["unit_id"] = 8
    with pytest.raises(ValueError, match="transport and unit"):
        EquipmentProfile.model_validate(profile)


def test_wired_owner_excludes_second_connection(tmp_path, monkeypatch):
    monkeypatch.setattr("horticalc.industrial_runner.user_dir", lambda: tmp_path)
    with wired_exclusive(), pytest.raises(ValueError, match="Another industrial connection"), wired_exclusive():
        pytest.fail("Second owner acquired the connection")
    with wired_exclusive():
        assert (tmp_path / "industrial.connection.lock").exists()


@pytest.mark.skipif(os.name != "posix", reason="PTY requires POSIX")
def test_rtu_rejects_trailing_byte_on_native_stream():
    master, slave = os.openpty()
    data = _probe_config(os.ttyname(slave))
    errors = []

    def peer():
        try:
            request = bytearray()
            while len(request) < 8:
                request.extend(os.read(master, 8 - len(request)))
            response = bytes.fromhex("070302002a")
            os.write(master, response + struct.pack("<H", crc16(response)) + b"\x00")
        except OSError as exc:
            errors.append(exc)

    worker = threading.Thread(target=peer, daemon=True)
    worker.start()
    try:
        with pytest.raises(ModbusError, match="trailing RTU bytes"):
            probe_connection(ConnectionProbeConfig.model_validate(data))
    finally:
        os.close(master)
        os.close(slave)
        worker.join(timeout=2)
    assert not worker.is_alive()
    assert not errors


def test_wired_owner_excludes_separate_process(tmp_path, monkeypatch):
    monkeypatch.setattr("horticalc.industrial_runner.user_dir", lambda: tmp_path)
    program = (
        "import sys; from pathlib import Path; import horticalc.industrial_runner as runner\n"
        "runner.user_dir = lambda: Path(sys.argv[1])\n"
        "with runner.wired_exclusive(): print('acquired')\n"
    )
    command = [sys.executable, "-c", program, str(tmp_path)]
    with wired_exclusive():
        result = subprocess.run(command, capture_output=True, text=True, timeout=15, check=False)
        assert result.returncode != 0
        assert "Another industrial connection is active" in result.stderr
    result = subprocess.run(command, capture_output=True, text=True, timeout=15, check=True)
    assert result.stdout.strip() == "acquired"


@pytest.mark.parametrize("device", ["socket://127.0.0.1:502", "/dev/../etc/passwd", "COM0", "/dev/"])
def test_profile_rejects_invalid_serial_device_before_open(device):
    data = _probe_config(device)["rtu"]
    with pytest.raises(ValueError, match="explicit serial device"):
        RTUEndpoint.model_validate(data)


def test_tcp_profile_matches_entire_endpoint():
    endpoint = TCPEndpoint(host="127.0.0.1", port=502, unit_id=7, timeout_s=1)
    assert endpoint.matches_transport(endpoint.open())
    assert not endpoint.matches_transport(ModbusTCP("127.0.0.2", 502, 7, 1))
    assert not endpoint.matches_transport(ModbusTCP("127.0.0.1", 503, 7, 1))


@pytest.mark.skipif(os.name != "posix", reason="PTY requires POSIX")
def test_rtu_rejects_interrupted_frame():
    import time

    master, slave = os.openpty()
    data = _probe_config(os.ttyname(slave))
    errors = []

    def peer():
        try:
            request = bytearray()
            while len(request) < 8:
                request.extend(os.read(master, 8 - len(request)))
            response = bytes.fromhex("070302002a")
            os.write(master, response[:2])
            time.sleep(0.05)
            os.write(master, response[2:] + struct.pack("<H", crc16(response)))
        except OSError as exc:
            errors.append(exc)

    worker = threading.Thread(target=peer, daemon=True)
    worker.start()
    try:
        with pytest.raises(ModbusError, match="Interrupted RTU frame"):
            probe_connection(ConnectionProbeConfig.model_validate(data))
        worker.join(timeout=2)
    finally:
        os.close(master)
        os.close(slave)
        worker.join(timeout=2)
    assert not worker.is_alive()
    assert not errors


def test_recipe_independent_wired_monitor_retains_counter_continuity(isolated_app_root):
    from horticalc.industrial_runner import WiredMonitorRequest, read_wired_monitor

    def receive(stream, size):
        data = b""
        while len(data) < size:
            part = stream.recv(size - len(data))
            assert part
            data += part
        return data

    profile = _probe_profile()
    profile["transport"] = "modbus_tcp"
    profile["flowmeters"]["main"]["pulses_per_liter"] = 10
    profile["modbus_read"]["meters"]["main"]["address"] = 16
    profile["live_instrumentation"] = {
        "flow_headers": {"main": 10},
        "process_headers": {},
        "process": {},
        "counters": {"main": 30},
        "timestamped": True,
    }
    errors = []
    calls = []
    with socket.socket() as server:
        server.bind(("127.0.0.1", 0))
        server.listen()
        server.settimeout(5)
        profile["wired_endpoint"] = {
            "host": "127.0.0.1",
            "port": server.getsockname()[1],
            "unit_id": 7,
            "timeout_s": 2,
        }
        config = WiredMonitorRequest(profile=profile, max_sample_age_s=5)

        def peer():
            try:
                for sequence, count, event in ((1, 1000, 0), (2, 1500, 0), (3, 2, 2), (4, 1600, 0)):
                    words = []
                    for address, tail in ((10, [42]), (30, [(event << 14) | 3, 0, count])):
                        conn, _ = server.accept()
                        with conn:
                            conn.settimeout(2)
                            header = receive(conn, 7)
                            request = receive(conn, 5)
                            # Acquire a new PLC sample only when the next scan requests it.
                            # The two registers in this scan describe the same acquisition.
                            if address == 10:
                                stamp = int(time.time() * 1000)
                                words = list(struct.unpack(">HHHH", stamp.to_bytes(8, "big")))
                            values = [1, sequence, *words, *tail]
                            calls.append(request)
                            assert request == struct.pack(">BHH", 3, address, len(values))
                            pdu = bytes([3, len(values) * 2]) + struct.pack(">" + "H" * len(values), *values)
                            conn.sendall(header[:4] + struct.pack(">H", len(pdu) + 1) + header[6:7] + pdu)
            except (OSError, AssertionError) as exc:
                errors.append(exc)

        worker = threading.Thread(target=peer, daemon=True)
        worker.start()
        try:
            first = read_wired_monitor(config)
            checkpoint_path = (
                isolated_app_root / "user" / "wired_observations" / (first["profile_fingerprint"] + ".json")
            )
            original = checkpoint_path.read_text(encoding="utf-8")
            damaged = json.loads(original)
            damaged["previous"]["main"]["sequence"] += 1
            checkpoint_path.write_text(json.dumps(damaged), encoding="utf-8")
            with pytest.raises(ValueError, match="Stored counter evidence differs"):
                read_wired_monitor(config)
            assert json.loads(checkpoint_path.read_text(encoding="utf-8")) == damaged
            checkpoint_path.write_text(original, encoding="utf-8")
            time.sleep(0.01)
            second = read_wired_monitor(config)
            time.sleep(0.01)
            overflow = read_wired_monitor(config)
            time.sleep(0.01)
            after = read_wired_monitor(config)
        finally:
            worker.join(timeout=6)
    assert not errors
    assert len(calls) == 8
    assert first["meters"]["main"]["flow_m3_h"] == pytest.approx(4.2)
    assert second["meters"]["main"]["session_volume_m3"] == pytest.approx(0.05), second
    assert overflow["meters"]["main"]["counter_discontinuity_kind"] == "overflow"
    assert after["meters"]["main"]["session_volume_m3"] is None
    assert after["hardware_command"] is False
    path = isolated_app_root / "user" / "wired_observations" / (first["profile_fingerprint"] + ".json")
    assert json.loads(path.read_text(encoding="utf-8"))["blocked_counters"] == ["main"]


def test_c11_wired_monitor_isolates_counter_and_process_faults_over_tcp(isolated_app_root):
    from horticalc.industrial_runner import WiredMonitorRequest, read_wired_monitor

    profile = _probe_profile()
    profile["transport"] = "modbus_tcp"
    profile["flowmeters"]["main"]["pulses_per_liter"] = 10
    profile["flowmeters"]["A"] = {**profile["flowmeters"]["main"], "meter_id": "injector-a"}
    profile["modbus_read"]["meters"]["main"]["address"] = 16
    profile["modbus_read"]["meters"]["A"] = {
        "address": 26,
        "function": 3,
        "encoding": "uint16",
        "scale": 0.1,
    }
    profile["live_instrumentation"] = {
        "flow_headers": {"main": 10, "A": 20},
        "process_headers": {"temperature": 50},
        "process": {"temperature": {"address": 56, "function": 3, "encoding": "uint16", "scale": 0.1}},
        "counters": {"main": 30, "A": 40},
        "timestamped": True,
    }
    errors = []

    def receive(connection, size):
        data = bytearray()
        while len(data) < size:
            part = connection.recv(size - len(data))
            if not part:
                raise AssertionError("Incomplete test peer request")
            data.extend(part)
        return bytes(data)

    with socket.socket() as server:
        server.bind(("127.0.0.1", 0))
        server.listen()
        server.settimeout(4)
        profile["wired_endpoint"] = {
            "host": "127.0.0.1",
            "port": server.getsockname()[1],
            "unit_id": 7,
            "timeout_s": 1,
        }
        config = WiredMonitorRequest(profile=profile, max_sample_age_s=3)

        def peer():
            try:
                for sequence in (1, 2):
                    stamp = None
                    blocks = {
                        10: [1, 42],
                        20: [1, 3],
                        30: [1, 1, 0, 1000 + sequence * 100],
                        40: [int(sequence == 1), 1, 0, 200 + sequence * 10],
                        50: [int(sequence == 1), 240],
                    }
                    for _ in range(len(blocks)):
                        connection, _ = server.accept()
                        with connection:
                            connection.settimeout(1)
                            header = receive(connection, 7)
                            function, address, quantity = struct.unpack(">BHH", receive(connection, 5))
                            # Acquire a fresh snapshot on the first request of each scan.
                            # Preparing it before accept() races the previous scan timestamp.
                            if stamp is None:
                                stamp = list(struct.unpack(">HHHH", int(time.time() * 1000).to_bytes(8, "big")))
                            quality, *tail = blocks.pop(address)
                            words = [quality, sequence, *stamp, *tail]
                            assert function == 3 and quantity == len(words)
                            pdu = bytes([3, quantity * 2]) + struct.pack(">" + "H" * quantity, *words)
                            connection.sendall(header[:4] + struct.pack(">H", len(pdu) + 1) + header[6:7] + pdu)
            except (OSError, AssertionError, KeyError) as exc:
                errors.append(exc)

        worker = threading.Thread(target=peer, daemon=True)
        worker.start()
        try:
            first = read_wired_monitor(config)
            time.sleep(0.01)
            faulty = read_wired_monitor(config)
        finally:
            worker.join(timeout=5)
    assert not errors
    assert not worker.is_alive()
    assert first["observation_status"] == "read_complete"
    assert faulty["observation_status"] == "partial_or_invalid"
    assert faulty["meters"]["main"]["flow_m3_h"] == pytest.approx(4.2)
    assert faulty["meters"]["main"]["session_volume_m3"] == pytest.approx(0.01)
    assert faulty["meters"]["A"]["flow_m3_h"] == pytest.approx(0.03)
    assert faulty["meters"]["A"]["meter_id"] == "injector-a"
    assert faulty["meters"]["A"]["session_volume_m3"] is None
    assert faulty["process_observations"]["temperature"]["value"] is None
    assert set(faulty["sensor_faults"]) == {"counter:A", "process:temperature"}
    assert faulty["hardware_command"] is False
    path = isolated_app_root / "user" / "wired_observations" / (first["profile_fingerprint"] + ".json")
    assert json.loads(path.read_text(encoding="utf-8"))["blocked_counters"] == ["A"]


def test_daily_export_counts_only_intervals_observed_on_one_utc_day(tmp_path):
    journal = tmp_path / "delivery.jsonl"
    session = LocalInjectionSession(None, None, "a" * 64, "b" * 64, journal=journal)
    for sampled, value in [(86398, 0), (86399, 0.2), (86401, 0.5), (86402, 0.6)]:
        session._record(
            {
                "event": "observed",
                "evaluated_at_s": sampled + 2,
                "session_id": "daily",
                "profile_fingerprint": "b" * 64,
                "preparation_fingerprint": "a" * 64,
                "report": {
                    "feedback": {
                        "session_volumes": {
                            "A": {
                                "volume_m3": value,
                                "counter_sampled_at_s": sampled,
                                "counter_status": "calculated_from_counter",
                            }
                        }
                    }
                },
            }
        )
    stream = io.StringIO()
    export_session_csv(journal, stream, daily=True)
    first, second = list(csv.DictReader(io.StringIO(stream.getvalue())))
    assert first["utc_date"] == "1970-01-01" and second["utc_date"] == "1970-01-02"
    assert float(first["observed_m3"]) == pytest.approx(0.2)
    assert float(second["observed_m3"]) == pytest.approx(0.1)
    assert second["unallocated_intervals"] == "1"


@pytest.mark.parametrize("defect", ["missing_channel", "repeated_time", "invalid_volume", "future_time"])
def test_c13_export_rejects_contradictory_counter_evidence_before_output(tmp_path, defect):
    journal = tmp_path / "delivery.jsonl"
    session = LocalInjectionSession(None, None, "a" * 64, "b" * 64, journal=journal)
    for sampled, value in [(100, 0), (101, 0.2)]:
        volumes = {
            channel: {
                "volume_m3": value,
                "counter_sampled_at_s": sampled,
                "counter_status": "calculated_from_counter",
            }
            for channel in ("A", "B")
        }
        if sampled == 101:
            if defect == "missing_channel":
                del volumes["B"]
            elif defect == "repeated_time":
                volumes["A"]["counter_sampled_at_s"] = 100
            elif defect == "invalid_volume":
                volumes["A"]["counter_status"] = "counter_evidence_invalid"
            else:
                volumes["A"]["counter_sampled_at_s"] = 104
        session._record(
            {
                "event": "observed",
                "evaluated_at_s": sampled + 2,
                "session_id": "daily",
                "profile_fingerprint": "b" * 64,
                "preparation_fingerprint": "a" * 64,
                "report": {"feedback": {"session_volumes": volumes}},
            }
        )
    for daily in (False, True):
        output = io.StringIO()
        with pytest.raises(ValueError, match="Journal|journal"):
            export_session_csv(journal, output, daily=daily)
        assert not output.getvalue()


def test_c13_daily_legacy_counter_uses_flow_sample_time_not_export_cycle(tmp_path):
    journal = tmp_path / "delivery.jsonl"
    session = LocalInjectionSession(None, None, "a" * 64, "b" * 64, journal=journal)
    for sampled, value in [(86398, 0), (86399, 0.2)]:
        session._record(
            {
                "event": "observed",
                "evaluated_at_s": sampled + 2,
                "session_id": "legacy",
                "profile_fingerprint": "b" * 64,
                "preparation_fingerprint": "a" * 64,
                "report": {
                    "feedback": {
                        "session_volumes": {
                            "A": {
                                "volume_m3": value,
                                "sampled_at_s": sampled,
                                "counter_status": "calculated_from_counter",
                            }
                        }
                    }
                },
            }
        )
    output = io.StringIO()
    export_session_csv(journal, output, daily=True)
    rows = list(csv.DictReader(io.StringIO(output.getvalue())))
    assert len(rows) == 1
    assert rows[0]["utc_date"] == "1970-01-01"
    assert float(rows[0]["observed_m3"]) == pytest.approx(0.2)


def test_c14_terminal_clock_regression_preserves_verified_journal(api_client, tmp_path, monkeypatch):
    from horticalc.injection_session import SessionPreviewSettings
    from tests.test_injection_session import _payload

    settings = SessionPreviewSettings.model_validate(_payload(api_client)["session_preview"])
    journal = tmp_path / "clock-regression.jsonl"
    session = LocalInjectionSession(None, None, "a" * 64, "b" * 64, journal=journal)
    session._journal_loaded = True
    session._last_observed_at = 100
    session._record(
        {
            "event": "observed",
            "session_id": settings.session_id,
            "evaluated_at_s": 100,
            "profile_fingerprint": session.profile_fingerprint,
            "preparation_fingerprint": session.preparation_fingerprint,
            "report": {
                "feedback": {
                    "session_volumes": {
                        "main": {"volume_m3": 0.1, "counter_status": "calculated_from_counter", "sampled_at_s": 100}
                    }
                }
            },
        }
    )
    monkeypatch.setattr("horticalc.industrial_session.time.time", lambda: 99)
    session.record_interruption(settings, RuntimeError("Clock regressed"))
    records = [json.loads(line) for line in journal.read_text(encoding="utf-8").splitlines()]
    assert records[-1]["evaluated_at_s"] == 100
    assert records[-1]["interruption_wall_at_s"] == 99
    assert records[-1]["interruption_clock_regressed"] is True
    assert records[-1]["previous_record_fingerprint"] == records[0]["record_fingerprint"]
    assert session.dispatcher.latched
    assert not records[-1]["automatic_restart_allowed"]
    output = io.StringIO()
    export_session_csv(journal, output)
    assert len(list(csv.DictReader(io.StringIO(output.getvalue())))) == 2


def _c14_local_fixture(api_client, tmp_path):
    from horticalc.injection_equipment import LiveInstrumentation
    from horticalc.injection_session import SessionPreviewSettings
    from tests.test_injection_session import _payload

    payload = _payload(api_client)
    response = api_client.post("/stock-solutions/plan", json=payload)
    assert response.status_code == 200, response.text
    plan = response.json()
    fingerprint = plan["session_preview"]["targets"]["controller_draft"]["preparation_fingerprint"]
    settings = payload["session_preview"]
    settings.update(samples={}, counter_baselines={}, previous_counters={})
    profile = settings["profile"]
    profile["transport"] = "modbus_tcp"
    headers = {"main": 10, "A": 20, "B": 30}
    profile["modbus_read"] = {
        "unit_id": 7,
        "meters": {
            name: {"address": address + 2, "function": 3, "encoding": "uint16", "scale": 0.01}
            for name, address in headers.items()
        },
    }
    profile["wired_endpoint"] = {"host": "127.0.0.1", "port": 1502, "unit_id": 7, "timeout_s": 1}
    settings["profile_fingerprint"] = EquipmentProfile.model_validate(profile).descriptor()["fingerprint"]
    settings = SessionPreviewSettings.model_validate(settings)
    instruments = LiveInstrumentation(flow_headers=headers, process_headers={}, process={})
    transport = settings.profile.wired_endpoint.open()
    calls = []

    def exchange(pdu):
        function, address, count = struct.unpack(">BHH", pdu)
        assert function == 3 and count == 3
        calls.append(address)
        return struct.pack(">BBHHH", 3, 6, 1, (len(calls) - 1) // 3 + 1, 98 if address == 10 else 1)

    transport.exchange = exchange
    journal = tmp_path / "c14-second-audit.jsonl"

    def new_session():
        from tests.test_industrial_modbus import _mailbox

        return LocalInjectionSession(
            transport,
            _mailbox(),
            fingerprint,
            settings.profile_fingerprint,
            instrumentation=instruments,
            journal=journal,
        )

    return plan, settings, new_session, calls, journal


def test_c14_default_watchdog_latches_before_next_scan(api_client, tmp_path):
    plan, settings, new_session, calls, journal = _c14_local_fixture(api_client, tmp_path)
    session = new_session()
    session.step(plan, settings)
    assert len(calls) == 3
    assert settings.max_observation_gap_s is None
    session._last_cycle_monotonic -= settings.max_sample_age_s + 1
    with pytest.raises(ModbusError, match="watchdog expired"):
        session.step(plan, settings)
    assert len(calls) == 3
    assert session.dispatcher.latched
    records = [json.loads(line) for line in journal.read_text(encoding="utf-8").splitlines()]
    assert [row["event"] for row in records] == ["observed", "observation_interrupted"]
    with pytest.raises(ValueError, match="cannot be resumed"):
        new_session().step(plan, settings)
    assert len(calls) == 3


@pytest.mark.parametrize("flag", ["communication_ok", "previous_stop_latched"])
def test_c14_bound_early_stop_persists_across_restart(api_client, tmp_path, flag):
    plan, settings, new_session, calls, journal = _c14_local_fixture(api_client, tmp_path)
    new_session().step(plan, settings)
    stopped = settings.model_copy(update={flag: flag == "previous_stop_latched"})
    with pytest.raises(ValueError, match="lost communication or is stopped"):
        new_session().step(plan, stopped)
    records = [json.loads(line) for line in journal.read_text(encoding="utf-8").splitlines()]
    assert [row["event"] for row in records] == ["observed", "observation_interrupted"]
    assert records[-1]["session_id"] == settings.session_id
    assert not records[-1]["automatic_restart_allowed"]
    with pytest.raises(ValueError, match="cannot be resumed"):
        new_session().step(plan, settings)
    assert len(calls) == 3


def test_c14_scan_deadline_rejects_before_any_observed_record(api_client, tmp_path, monkeypatch):
    from types import SimpleNamespace

    plan, settings, new_session, calls, journal = _c14_local_fixture(api_client, tmp_path)
    ticks = iter((0, settings.max_sample_age_s + 1))
    monkeypatch.setattr("horticalc.industrial_modbus.time", SimpleNamespace(monotonic=lambda: next(ticks)))
    session = new_session()
    with pytest.raises(ModbusError, match="read cycle timed out"):
        session.step(plan, settings)
    assert len(calls) == 3
    records = [json.loads(line) for line in journal.read_text(encoding="utf-8").splitlines()]
    assert [row["event"] for row in records] == ["observation_interrupted"]
    assert session.dispatcher.latched
    assert records[0]["last_verified_observed_at_s"] is None


def test_c16_process_csv_values_distinguish_measured_and_estimated():
    from horticalc.industrial_runner import _process_csv_values

    record = {
        "evaluated_at_s": 100,
        "report": {
            "mode_review": {
                "process_observations": {
                    "ec_inlet": {"status": "valid", "value": 0.7, "sampled_at_s": 99},
                    "ec": {"status": "valid", "value": 2.5, "sampled_at_s": 99},
                    "ph_inlet": {"status": "invalid", "value": 7.5, "sampled_at_s": 98},
                },
                "ec": {"target_mS_cm": 2.4, "expected_estimate_mS_cm": 2.3},
                "ec_adjustment": {"multiplier": 1.02},
            }
        },
    }
    values = _process_csv_values(record)
    assert values[:6] == (0.7, 99, "valid", 2.5, 99, "valid")
    assert values[6:12] == (None, None, "unavailable", None, None, "unavailable")
    assert values[12:] == (2.4, 2.3, 1.02)
    record["report"]["mode_review"]["process_observations"]["ec"]["sampled_at_s"] = 101
    with pytest.raises(ValueError, match="Invalid process observation"):
        _process_csv_values(record)


def test_c16_wired_four_sensor_monitor_over_tcp(isolated_app_root):
    from horticalc.industrial_runner import WiredMonitorRequest, read_wired_monitor

    profile = _probe_profile()
    profile["transport"] = "modbus_tcp"
    profile["pumps"] = {"A": {"min_flow_l_per_h": 0, "max_flow_l_per_h": 100, "calibrated_pressure_bar": 2}}
    profile["pump_curves"] = {
        "A": {
            "unit": "Hz",
            "pressure_bar": 2,
            "points": [{"flow_l_per_h": 0, "setpoint": 0}, {"flow_l_per_h": 100, "setpoint": 50}],
        }
    }
    profile["ph_reagent_channels"] = {"acid": "A"}
    meter = {**profile["flowmeters"]["main"], "pulses_per_liter": 10}
    profile["flowmeters"] = {"main": {**meter, "meter_id": "water"}, "A": {**meter, "meter_id": "acid"}}
    mapping = {"function": 3, "encoding": "uint16", "scale": 0.1}
    profile["modbus_read"]["meters"] = {
        "main": {**mapping, "address": 16},
        "A": {**mapping, "address": 26},
    }
    names = ("ph", "ph_inlet", "temperature", "temperature_inlet")
    headers = dict(zip(names, (50, 60, 70, 80), strict=True))
    profile["live_instrumentation"] = {
        "flow_headers": {"main": 10, "A": 20},
        "process_headers": headers,
        "process": {name: {**mapping, "address": address + 6} for name, address in headers.items()},
        "counters": {"main": 30, "A": 40},
        "timestamped": True,
    }
    profile["chemistry_module"] = {
        "module_id": "sim",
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
    errors = []

    def receive(connection, size):
        data = bytearray()
        while len(data) < size:
            part = connection.recv(size - len(data))
            assert part
            data.extend(part)
        return bytes(data)

    with socket.socket() as server:
        server.bind(("127.0.0.1", 0))
        server.listen()
        server.settimeout(4)
        profile["wired_endpoint"] = {
            "host": "127.0.0.1",
            "port": server.getsockname()[1],
            "unit_id": 7,
            "timeout_s": 1,
        }
        config = WiredMonitorRequest(profile=profile, max_sample_age_s=3)

        def peer():
            try:
                for sequence in (1, 2):
                    stamp = None
                    blocks = {
                        10: [42],
                        20: [3],
                        30: [1, 0, 1000 + sequence * 10],
                        40: [1, 0, 200 + sequence],
                        50: [65],
                        60: [75],
                        70: [250],
                        80: [240 if sequence == 1 else 460],
                    }
                    for _ in range(len(blocks)):
                        connection, _ = server.accept()
                        with connection:
                            connection.settimeout(1)
                            header = receive(connection, 7)
                            function, address, quantity = struct.unpack(">BHH", receive(connection, 5))
                            if stamp is None:
                                stamp = list(struct.unpack(">HHHH", int(time.time() * 1000).to_bytes(8, "big")))
                            words = [1, sequence, *stamp, *blocks.pop(address)]
                            assert function == 3 and quantity == len(words)
                            pdu = bytes([3, quantity * 2]) + struct.pack(">" + "H" * quantity, *words)
                            connection.sendall(header[:4] + struct.pack(">H", len(pdu) + 1) + header[6:7] + pdu)
            except (OSError, AssertionError, KeyError) as exc:
                errors.append(exc)

        worker = threading.Thread(target=peer, daemon=True)
        worker.start()
        try:
            first = read_wired_monitor(config)
            time.sleep(0.01)
            faulty = read_wired_monitor(config)
        finally:
            worker.join(timeout=5)
    assert not errors
    assert not worker.is_alive()
    assert first["acid_sensor_evidence"]["status"] == "evidence_complete", first
    assert first["acid_sensor_evidence"]["sensors"]["temperature_inlet"]["observation"]["value"] == 24
    assert faulty["observation_status"] == "partial_or_invalid"
    evidence = faulty["acid_sensor_evidence"]
    assert evidence["status"] == "blocked"
    assert "temperature_inlet:outside_declared_calibration" in evidence["reasons"]
    assert evidence["sensors"]["temperature_inlet"]["observation"]["value"] is None
    assert evidence["sensors"]["ph"]["accepted"]
    assert not faulty["hardware_command"]
