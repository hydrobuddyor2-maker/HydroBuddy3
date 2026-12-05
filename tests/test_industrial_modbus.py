import socket
import struct
import threading
import time
from contextlib import suppress

import pytest

from horticalc.industrial_control import LocalDispatcher, Mailbox
from horticalc.industrial_modbus import ModbusError, ModbusRTU, ModbusTCP, read_budget, read_registers
from horticalc.modbus_read import crc16


def test_tcp_real_loopback_read():
    with socket.socket() as server:
        server.bind(("127.0.0.1", 0))
        server.listen()
        port = server.getsockname()[1]

        def serve():
            with server.accept()[0] as peer:
                request = peer.makefile("rb").read(12)
                assert request[7:] == bytes.fromhex("0300050001")
                peer.sendall(request[:4] + bytes.fromhex("0005070302002a"))

        worker = threading.Thread(target=serve)
        worker.start()
        try:
            assert read_registers(ModbusTCP("127.0.0.1", port, 7, 1), 3, 5, 1) == (42,)
        finally:
            worker.join(timeout=2)
        assert not worker.is_alive()


class Stream:
    def __init__(self, response):
        self.response = response
        self.sent = b""

    def read(self, size):
        result, self.response = self.response[:size], self.response[size:]
        return result

    def write(self, data):
        self.sent = data
        return len(data)


def test_rtu_read_and_crc_rejection():
    response = bytes.fromhex("070302002a")
    framed = response + struct.pack("<H", crc16(response))
    stream = Stream(framed)
    assert read_registers(ModbusRTU(stream, 7), 3, 5, 1) == (42,)
    assert stream.sent[:6] == bytes.fromhex("070300050001")
    with pytest.raises(ModbusError):
        read_registers(ModbusRTU(Stream(response + b"\x00\x00"), 7), 3, 5, 1)


class MailboxPeer:
    def __init__(self, permit=1, bad_ack=False):
        self.permit = permit
        self.bad_ack = bad_ack
        self.sequence = 4
        self.values = []
        self.writes = 0

    def exchange(self, pdu):
        function, address, count = struct.unpack(">BHH", pdu[:5])
        if function == 16:
            assert address == 20
            self.writes += 1
            self.sequence, _, *self.values = struct.unpack(">" + "H" * count, pdu[6:])
            return pdu[:5]
        if address == 10:
            words = [self.permit, 0, self.sequence]
        else:
            assert address == 30
            words = [self.sequence, 1, *self.values]
            if self.bad_ack:
                words[-1] += 1
        return bytes([3, count * 2]) + struct.pack(">" + "H" * count, *words)


def _mailbox():
    return Mailbox(
        status_address=10,
        command_address=20,
        acknowledgement_address=30,
        lease_ms=1000,
        acknowledgement_timeout_s=0.1,
        channel_order=["A"],
        encodings={"A": {"units_per_register": 0.1, "minimum": 0, "maximum": 50, "maximum_rounding_error": 0.01}},
    )


@pytest.mark.parametrize("permit,bad_ack,success", [(1, False, True), (0, False, False), (1, True, False)])
def test_mailbox_requires_permit_and_verifies_readback(permit, bad_ack, success):
    peer = MailboxPeer(permit, bad_ack)
    mailbox = _mailbox()
    mailbox.encodings["A"].unit = "Hz"
    dispatcher = LocalDispatcher(peer, mailbox)
    values = {"A": {"value": 10, "unit": "Hz"}}
    with pytest.raises(ValueError):
        dispatcher.send(values, local_operator_approved=False)
    assert peer.writes == 0
    if success:
        assert dispatcher.send(values, local_operator_approved=True)["readback_registers"] == [100]
    else:
        with pytest.raises(ModbusError):
            dispatcher.send(values, local_operator_approved=True)
        assert dispatcher.latched
        with pytest.raises(ValueError):
            dispatcher.send(values, local_operator_approved=True)
    assert peer.writes == int(permit == 1)


def test_mailbox_rejects_mismatched_unit_before_any_write():
    peer = MailboxPeer()
    mailbox = _mailbox()
    mailbox.encodings["A"].unit = "Hz"
    dispatcher = LocalDispatcher(peer, mailbox)
    with pytest.raises(ValueError, match="unit"):
        dispatcher.send({"A": {"value": 10, "unit": "rpm"}}, local_operator_approved=True)
    assert peer.writes == 0
    assert dispatcher.latched


def test_tcp_deadline_bounds_fragmented_response():
    with socket.socket() as server:
        server.bind(("127.0.0.1", 0))
        server.listen()
        server.settimeout(2)

        def serve():
            with suppress(OSError), server.accept()[0] as peer:
                request = peer.makefile("rb").read(12)
                response = request[:4] + bytes.fromhex("0005070302002a")
                for byte in response:
                    peer.sendall(bytes([byte]))
                    time.sleep(0.04)

        worker = threading.Thread(target=serve)
        worker.start()
        try:
            with pytest.raises(OSError):
                read_registers(ModbusTCP("127.0.0.1", server.getsockname()[1], 7, 0.15), 3, 5, 1)
        finally:
            worker.join(timeout=3)
        assert not worker.is_alive()


def test_read_budget_rejects_expired_scan_before_wire_io():
    transport = ModbusTCP("127.0.0.1", 1, 7, 1)
    with pytest.raises(ModbusError, match="timed out"), read_budget(transport, 0.001):
        time.sleep(0.01)
        read_registers(transport, 3, 5, 1)
    assert transport.scan_deadline is None


@pytest.mark.parametrize("bad_ack", [False, True])
def test_c15_mailbox_protocol_over_real_loopback_socket(bad_ack):
    """The peer is confined to loopback; a wire ACK does not prove a physical actuator."""
    mailbox = _mailbox().model_copy(update={"acknowledgement_timeout_s": 0.5})
    mailbox.encodings["A"].unit = "Hz"
    protocol = MailboxPeer(bad_ack=bad_ack)
    requests = []
    errors = []

    with socket.socket() as server:
        server.bind(("127.0.0.1", 0))
        server.listen()
        server.settimeout(2)

        def serve():
            try:
                for _ in range(3 if bad_ack else 4):
                    connection, _ = server.accept()
                    with connection, connection.makefile("rb") as stream:
                        connection.settimeout(1)
                        header = stream.read(7)
                        transaction, version, length, unit = struct.unpack(">HHHB", header)
                        assert version == 0 and unit == 7
                        pdu = stream.read(length - 1)
                        assert len(pdu) == length - 1
                        requests.append(pdu)
                        response = protocol.exchange(pdu)
                        connection.sendall(struct.pack(">HHHB", transaction, 0, len(response) + 1, unit) + response)
            except (OSError, ValueError, AssertionError, struct.error) as exc:
                errors.append(exc)

        worker = threading.Thread(target=serve, daemon=True)
        worker.start()
        dispatcher = LocalDispatcher(ModbusTCP("127.0.0.1", server.getsockname()[1], 7, 1), mailbox)
        values = {"A": {"value": 10, "unit": "Hz"}}
        try:
            if bad_ack:
                with pytest.raises(ModbusError):
                    dispatcher.send(values, local_operator_approved=True)
                assert dispatcher.latched
                with pytest.raises(ValueError):
                    dispatcher.send(values, local_operator_approved=True)
            else:
                result = dispatcher.send(values, local_operator_approved=True)
                assert result["sequence"] == 5
                assert result["acknowledged"] and result["readback_registers"] == [100]
                assert result["verified_at_s"] > 0
        finally:
            worker.join(timeout=3)
    assert not errors
    assert not worker.is_alive()
    assert protocol.writes == 1
    assert [request[0] for request in requests] == ([3, 16, 3] if bad_ack else [3, 16, 3, 3])


def test_c12_register_review_has_no_transport_side_effect():
    peer = MailboxPeer()
    mailbox = _mailbox()
    with pytest.raises(ValueError, match="declare"):
        mailbox.encode_setpoints({"A": {"value": 10, "unit": "Hz"}}, require_declared_units=True)
    mailbox.encodings["A"].unit = "Hz"
    assert mailbox.encode_setpoints({"A": {"value": 10, "unit": "Hz"}}, require_declared_units=True) == [100]
    assert peer.writes == 0


def test_dispatch_refuses_undeclared_unit_before_accessing_transport():
    class UnavailableTransport:
        def exchange(self, pdu):
            pytest.fail("A missing pump unit must block even the first register read")

    dispatcher = LocalDispatcher(UnavailableTransport(), _mailbox())
    with pytest.raises(ValueError, match="declare"):
        dispatcher.send({"A": {"value": 10, "unit": "Hz"}}, local_operator_approved=True)
    assert dispatcher.latched


@pytest.mark.parametrize(
    "point", [None, {}, {"unit": "Hz"}, {"value": True, "unit": "Hz"}, {"value": "10", "unit": "Hz"}]
)
def test_c12_malformed_setpoint_latches_without_transport_access(point):
    class UnavailableTransport:
        def exchange(self, pdu):
            pytest.fail("Malformed setpoint must block even the first register read")

    mailbox = _mailbox()
    mailbox.encodings["A"].unit = "Hz"
    dispatcher = LocalDispatcher(UnavailableTransport(), mailbox)
    with pytest.raises(ValueError, match="Setpoint"):
        dispatcher.send({"A": point}, local_operator_approved=True)
    assert dispatcher.latched


@pytest.mark.parametrize("setpoints", [None, [], ["A"], "A"])
def test_c12_mailbox_rejects_nonmapping_command_before_io(setpoints):
    class UnavailableTransport:
        def exchange(self, pdu):
            pytest.fail("Malformed command must not access the transport")

    dispatcher = LocalDispatcher(UnavailableTransport(), _mailbox())
    with pytest.raises(ValueError, match="Setpoints"):
        dispatcher.send(setpoints, local_operator_approved=True)
    assert dispatcher.latched


def test_c12_percent_encoding_cannot_exceed_physical_unit_range():
    mailbox = _mailbox()
    encoding = mailbox.encodings["A"]
    encoding.unit = "percent"
    encoding.units_per_register = 6
    encoding.maximum = 105
    encoding.maximum_rounding_error = 2
    with pytest.raises(ValueError, match="Percentage"):
        Mailbox.model_validate(mailbox.model_dump())
    with pytest.raises(ValueError, match="Rounded"):
        mailbox.encode_setpoints({"A": {"value": 100, "unit": "percent"}})
    assert mailbox.encode_setpoints({"A": {"value": 96, "unit": "percent"}}) == [16]


@pytest.mark.parametrize("failure", [RuntimeError, KeyboardInterrupt])
def test_c14_dispatcher_unexpected_interruption_latches(failure):
    class FaultTransport:
        def exchange(self, pdu):
            raise failure("transport interrupted")

    mailbox = _mailbox()
    mailbox.encodings["A"].unit = "Hz"
    dispatcher = LocalDispatcher(FaultTransport(), mailbox)
    values = {"A": {"value": 10, "unit": "Hz"}}
    with pytest.raises(failure):
        dispatcher.send(values, local_operator_approved=True)
    assert dispatcher.latched
    with pytest.raises(ValueError, match="latched"):
        dispatcher.send(values, local_operator_approved=True)
