"""Local Modbus transport. No implicit retries, discovery, or default register addresses."""

import socket
import struct
import time
from contextlib import contextmanager
from typing import Protocol

from .modbus_read import crc16


class ModbusError(OSError):
    """Invalid or interrupted protocol transaction."""


class ByteStream(Protocol):
    def read(self, size: int) -> bytes: ...

    def write(self, data: bytes) -> int: ...


def _read_exact(read, size):
    result = bytearray()
    while len(result) < size:
        chunk = read(size - len(result))
        if not chunk:
            raise ModbusError("Incomplete Modbus response")
        result.extend(chunk)
    return bytes(result)


def _check_pdu(response, function):
    if not response:
        raise ModbusError("Empty Modbus response")
    if response[0] == function | 0x80:
        raise ModbusError("Modbus exception response")
    if response[0] != function:
        raise ModbusError("Unexpected Modbus function")
    return response


@contextmanager
def read_budget(transport, seconds):
    """Bound a complete read cycle without increasing any transaction timeout."""
    deadline = time.monotonic() + seconds
    previous = getattr(transport, "scan_deadline", None)
    if previous is not None:
        deadline = min(deadline, previous)
    transport.scan_deadline = deadline
    try:
        yield
        if time.monotonic() >= deadline:
            raise ModbusError("Modbus read cycle timed out")
    finally:
        transport.scan_deadline = previous


class ModbusTCP:
    """One bounded TCP connection per transaction; never retry a write."""

    def __init__(self, host: str, port: int, unit_id: int, timeout: float):
        if not host or not 1 <= port <= 65535 or not 1 <= unit_id <= 247 or not 0 < timeout <= 10:
            raise ValueError("Invalid explicit TCP endpoint")
        self.host = host
        self.port = port
        self.unit_id = unit_id
        self.timeout = timeout
        self.transaction = 0
        self.scan_deadline = None

    def exchange(self, pdu: bytes) -> bytes:
        self.transaction = (self.transaction + 1) % 65536
        header = struct.pack(">HHHB", self.transaction, 0, len(pdu) + 1, self.unit_id)
        deadline = time.monotonic() + self.timeout
        if self.scan_deadline is not None:
            deadline = min(deadline, self.scan_deadline)

        def remaining():
            left = deadline - time.monotonic()
            if left <= 0:
                raise ModbusError("Modbus TCP transaction timed out")
            return left

        with socket.create_connection((self.host, self.port), timeout=remaining()) as connection:

            def receive(size):
                connection.settimeout(remaining())
                return connection.recv(size)

            connection.settimeout(remaining())
            connection.sendall(header + pdu)
            transaction, protocol, length, unit = struct.unpack(">HHHB", _read_exact(receive, 7))
            if transaction != self.transaction or protocol != 0 or unit != self.unit_id or not 2 <= length <= 254:
                raise ModbusError("Invalid Modbus TCP header")
            response = _read_exact(receive, length - 1)
            remaining()
        return _check_pdu(response, pdu[0])


class ModbusRTU:
    """RTU over an explicitly opened, timeout-bounded serial stream."""

    def __init__(self, stream: ByteStream, unit_id: int):
        if not 1 <= unit_id <= 247:
            raise ValueError("Invalid RTU unit")
        self.stream = stream
        self.unit_id = unit_id
        self.scan_deadline = None

    def exchange(self, pdu: bytes) -> bytes:
        if self.scan_deadline is not None and time.monotonic() >= self.scan_deadline:
            raise ModbusError("Modbus read cycle timed out")
        if hasattr(self.stream, "scan_deadline"):
            self.stream.scan_deadline = self.scan_deadline
        frame = bytes([self.unit_id]) + pdu
        frame += struct.pack("<H", crc16(frame))
        if self.stream.write(frame) != len(frame):
            raise ModbusError("Incomplete RTU write")
        header = _read_exact(self.stream.read, 2)
        if header[0] != self.unit_id:
            raise ModbusError("Unexpected RTU unit")
        if header[1] == pdu[0] | 0x80:
            tail = _read_exact(self.stream.read, 3)
        elif header[1] in (3, 4):
            count = _read_exact(self.stream.read, 1)
            if not 2 <= count[0] <= 250 or count[0] % 2:
                raise ModbusError("Invalid RTU byte count")
            tail = count + _read_exact(self.stream.read, count[0] + 2)
        elif header[1] == 16:
            tail = _read_exact(self.stream.read, 6)
        else:
            raise ModbusError("Unexpected RTU function")
        response = header + tail
        if crc16(response[:-2]) != int.from_bytes(response[-2:], "little"):
            raise ModbusError("Invalid RTU CRC")
        if hasattr(self.stream, "finish_frame"):
            self.stream.finish_frame()
        if self.scan_deadline is not None and time.monotonic() >= self.scan_deadline:
            raise ModbusError("Modbus read cycle timed out")
        return _check_pdu(response[1:-2], pdu[0])


def read_registers(transport, function, address, count):
    if function not in (3, 4) or not 1 <= count <= 125 or not 0 <= address <= 65536 - count:
        raise ValueError("Invalid read register range")
    response = transport.exchange(struct.pack(">BHH", function, address, count))
    if len(response) != 2 + count * 2 or response[:2] != bytes([function, count * 2]):
        raise ModbusError("Invalid register response")
    return struct.unpack(">" + "H" * count, response[2:])


def write_registers(transport, address, values):
    """FC16 atomic mailbox transaction. A protocol echo is not an actuator acknowledgement."""
    count = len(values)
    if not 1 <= count <= 123 or not 0 <= address <= 65536 - count:
        raise ValueError("Invalid write register range")
    if any(type(value) is not int or not 0 <= value <= 65535 for value in values):
        raise ValueError("Register values must be unsigned 16-bit integers")
    prefix = struct.pack(">BHH", 16, address, count)
    response = transport.exchange(prefix + bytes([count * 2]) + struct.pack(">" + "H" * count, *values))
    if response != prefix:
        raise ModbusError("Invalid write acknowledgement")
