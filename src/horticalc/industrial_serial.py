"""Single local serial adapter for Windows and Linux RTU; no network URLs or retries."""

import os
import re
import stat
import time

from .industrial_modbus import ModbusError


class NativeSerial:
    """Use the host serial driver via pySerial, with one deadline per transaction."""

    def __init__(self, device, baud_rate, parity, stop_bits, timeout):
        if os.name == "nt":
            if not re.fullmatch(r"COM[1-9][0-9]{0,3}", device, re.IGNORECASE):
                raise ValueError("An explicit Windows COM port is required")
        elif os.name == "posix":
            if not device.startswith("/dev/"):
                raise ValueError("An explicit POSIX serial device path is required")
        else:
            raise ValueError("Local serial transport is unavailable on this runtime")
        self.device = device
        self.baud_rate = baud_rate
        self.parity = parity
        self.stop_bits = stop_bits
        self.timeout = timeout
        bits = 1 + 8 + (parity != "none") + stop_bits
        self.gap = 0.00175 if baud_rate > 19200 else 3.5 * bits / baud_rate
        self.inter_byte_gap = 0.00075 if baud_rate > 19200 else 1.5 * bits / baud_rate
        self.receiving = False
        self.port = None
        self.deadline = None
        self.scan_deadline = None
        self.last_activity = None

    def __enter__(self):
        if os.name == "posix" and not stat.S_ISCHR(os.stat(self.device).st_mode):
            raise ValueError("RTU endpoint is not a character device")
        # Browser/mobile WASM never imports this desktop driver.
        import serial

        port = serial.Serial(
            port=self.device,
            baudrate=self.baud_rate,
            bytesize=8,
            parity={"none": "N", "even": "E", "odd": "O"}[self.parity],
            stopbits=self.stop_bits,
            timeout=self.timeout,
            write_timeout=self.timeout,
            inter_byte_timeout=self.inter_byte_gap,
            exclusive=True if os.name == "posix" else None,
        )
        try:
            port.reset_input_buffer()
        except BaseException:
            port.close()
            raise
        self.port = port
        self.last_activity = time.monotonic()
        return self

    def __exit__(self, *exc):
        if self.port is not None:
            port, self.port = self.port, None
            port.close()

    def _remaining(self):
        if self.port is None or self.deadline is None:
            raise ModbusError("Serial transaction is not open")
        remaining = self.deadline - time.monotonic()
        if remaining <= 0:
            raise ModbusError("Serial transaction timed out")
        return remaining

    def write(self, data):
        if self.port is None or self.last_activity is None:
            raise ModbusError("Serial device is not open")
        self.deadline = time.monotonic() + self.timeout
        if self.scan_deadline is not None:
            self.deadline = min(self.deadline, self.scan_deadline)
        gap = max(0, self.last_activity + self.gap - time.monotonic())
        if gap >= self.timeout:
            raise ModbusError("RTU frame gap exceeds transaction timeout")
        time.sleep(gap)
        if self.port.in_waiting:
            raise ModbusError("Unexpected serial bytes before request")
        self.port.write_timeout = self._remaining()
        count = self.port.write(data)
        self._remaining()
        self.last_activity = time.monotonic()
        self.receiving = False
        return count

    def read(self, size):
        result = bytearray()
        for _ in range(size):
            remaining = self._remaining()
            self.port.timeout = min(remaining, self.inter_byte_gap) if self.receiving else remaining
            data = self.port.read(1)
            self._remaining()
            if not data:
                raise ModbusError("Interrupted RTU frame" if self.receiving else "No RTU response")
            result.extend(data)
            self.receiving = True
            self.last_activity = time.monotonic()
        return bytes(result)

    def finish_frame(self):
        """Require an observed quiet gap after the expected CRC, not merely a valid prefix."""
        remaining = self._remaining()
        if remaining <= self.gap:
            raise ModbusError("RTU silence check exceeds transaction timeout")
        self.port.timeout = self.gap
        if self.port.read(1) or self.port.in_waiting:
            raise ModbusError("Unexpected trailing RTU bytes")
        self._remaining()
