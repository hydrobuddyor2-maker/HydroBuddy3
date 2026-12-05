"""Read-only Modbus frame codec, with explicit register mappings and no network I/O."""

import struct
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .injection_equipment import EquipmentProfile, MeterChannel


def crc16(data: bytes) -> int:
    crc = 0xFFFF
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = (crc >> 1) ^ 0xA001 if crc & 1 else crc >> 1
    return crc


def _rtu(payload: bytes) -> bytes:
    return payload + struct.pack("<H", crc16(payload))


class ModbusReadRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    profile: EquipmentProfile
    channel: MeterChannel
    transaction_id: int = Field(ge=0, le=65535)
    response_hex: str | None = Field(default=None, max_length=530)
    virtual_register_words: list[Annotated[int, Field(strict=True, ge=0, le=65535)]] | None = Field(
        default=None, min_length=1, max_length=2
    )

    @model_validator(mode="after")
    def exclusive_response(self):
        if self.response_hex is not None and self.virtual_register_words is not None:
            raise ValueError("Supply either a response frame or virtual register words, not both")
        return self


def review_modbus_read(settings: ModbusReadRequest) -> dict:
    profile = settings.profile
    binding = profile.modbus_read
    if binding is None or settings.channel not in binding.meters:
        raise ValueError("Explicit Modbus meter mapping required")
    mapping = binding.meters[settings.channel]
    pdu = struct.pack(">BHH", mapping.function, mapping.address, mapping.quantity)
    unit = binding.unit_id
    tcp = profile.transport == "modbus_tcp"
    if tcp:
        request = struct.pack(">HHHB", settings.transaction_id, 0, len(pdu) + 1, unit) + pdu
    else:
        request = _rtu(bytes([unit]) + pdu)
    result = {
        "request_hex": request.hex(),
        "channel": settings.channel,
        "profile_fingerprint": profile.descriptor()["fingerprint"],
        "raw": None,
        "flow_m3_h": None,
        "live_measurement": False,
        "hardware_command": False,
    }
    if settings.virtual_register_words is not None:
        words = settings.virtual_register_words
        if len(words) != mapping.quantity:
            raise ValueError("Virtual register quantity differs from mapping")
        data = bytes([mapping.function, 2 * len(words)]) + struct.pack(">" + "H" * len(words), *words)
        response = (
            struct.pack(">HHHB", settings.transaction_id, 0, len(data) + 1, unit) + data
            if tcp
            else _rtu(bytes([unit]) + data)
        )
        result.update(simulated=True, response_hex=response.hex(), authorization="not_authorized")
    elif settings.response_hex is not None:
        response = bytes.fromhex(settings.response_hex)
    else:
        return result
    if tcp:
        if len(response) < 9:
            raise ValueError("Incomplete Modbus TCP response")
        transaction, protocol, length, response_unit = struct.unpack(">HHHB", response[:7])
        if transaction != settings.transaction_id or protocol != 0 or length != len(response) - 6:
            raise ValueError("Modbus TCP header mismatch")
        data = response[7:]
    else:
        if len(response) < 5 or crc16(response[:-2]) != int.from_bytes(response[-2:], "little"):
            raise ValueError("Invalid Modbus RTU CRC or length")
        response_unit = response[0]
        data = response[1:-2]
    if response_unit != unit or data[0] != mapping.function:
        raise ValueError("Modbus unit or function mismatch")
    if data[1] != mapping.quantity * 2 or len(data) != 2 + mapping.quantity * 2:
        raise ValueError("Modbus byte count mismatch")
    raw = mapping.decode(struct.unpack(">" + "H" * mapping.quantity, data[2:]))
    converted = profile.flowmeters[settings.channel].convert(raw)
    return {**result, "raw": raw, "flow_m3_h": converted["flow_m3_h"]}
