import struct

import pytest

from horticalc.injection_equipment import RegisterReadMapping
from horticalc.modbus_read import crc16


def _profile(transport):
    return {
        "profile_id": "modbus-test",
        "revision": 1,
        "name": "Modbus test",
        "transport": transport,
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
            "unit_id": 1,
            "meters": {"main": {"address": 8, "function": 4, "encoding": "uint16", "scale": 1}},
        },
    }


@pytest.mark.parametrize("transport", ["modbus_tcp", "modbus_rtu"])
def test_modbus_read_frame_and_real_conversion(api_client, transport):
    payload = {"profile": _profile(transport), "channel": "main", "transaction_id": 7}
    url = "/stock-solutions/modbus/read-preview"
    result = api_client.post(url, json=payload)
    assert result.status_code == 200, result.text
    data = result.json()
    assert not data["hardware_command"]
    if transport == "modbus_tcp":
        assert data["request_hex"] == "000700000006010400080001"
        response = bytes.fromhex("0007000000050104020032")
    else:
        request = bytes.fromhex("010400080001")
        assert data["request_hex"] == (request + crc16(request).to_bytes(2, "little")).hex()
        body = bytes.fromhex("0104020032")
        response = body + crc16(body).to_bytes(2, "little")
    payload["response_hex"] = response.hex()
    result = api_client.post(url, json=payload)
    assert result.status_code == 200, result.text
    assert result.json()["flow_m3_h"] == pytest.approx(5)
    assert not result.json()["live_measurement"]
    payload["response_hex"] = (response[:-1] + bytes([response[-1] ^ 1])).hex()
    if transport == "modbus_rtu":
        assert api_client.post(url, json=payload).status_code == 400
    else:
        payload["response_hex"] = "0008000000050104020032"
        assert api_client.post(url, json=payload).status_code == 400


def test_modbus_known_crc_and_no_write_mapping(api_client):
    assert crc16(bytes.fromhex("01030000000a")) == 0xCDC5
    payload = {"profile": _profile("modbus_tcp"), "channel": "main", "transaction_id": 7}
    payload["profile"]["modbus_read"]["meters"]["main"]["function"] = 6
    assert api_client.post("/stock-solutions/modbus/read-preview", json=payload).status_code == 422


@pytest.mark.parametrize(
    "encoding,words,value",
    [
        ("uint16_le", (0x3412,), 0x1234),
        ("int16_le", (0xFEFF,), -2),
        ("uint32_be", (0x1234, 0x5678), 0x12345678),
        ("uint32_cdab", (0x5678, 0x1234), 0x12345678),
        ("uint32_badc", (0x3412, 0x7856), 0x12345678),
        ("uint32_dcba", (0x7856, 0x3412), 0x12345678),
        ("int32_cdab", (0xFFFE, 0xFFFF), -2),
        ("float32_be", (0x3FA0, 0), 1.25),
        ("float32_cdab", (0, 0x3FA0), 1.25),
        ("float32_badc", (0xA03F, 0), 1.25),
        ("float32_dcba", (0, 0xA03F), 1.25),
    ],
)
def test_explicit_register_formats(encoding, words, value):
    mapping = RegisterReadMapping(address=5, function=3, encoding=encoding, scale=2, offset=3)
    assert mapping.decode(words) == pytest.approx(value * 2 + 3)


def test_float_register_rejects_nonfinite():
    mapping = RegisterReadMapping(address=5, function=3, encoding="float32_be", scale=1)
    with pytest.raises(ValueError, match="Nonfinite"):
        mapping.decode((0x7FC0, 0))


@pytest.mark.parametrize("transport", ["modbus_tcp", "modbus_rtu"])
def test_float_preview_uses_shared_decoder(api_client, transport):
    profile = _profile(transport)
    profile["modbus_read"]["meters"]["main"]["encoding"] = "float32_cdab"
    pdu = bytes([4, 4]) + struct.pack(">HH", 0, 0x3FA0)
    if transport == "modbus_tcp":
        response = struct.pack(">HHHB", 7, 0, len(pdu) + 1, 1) + pdu
    else:
        body = bytes([1]) + pdu
        response = body + crc16(body).to_bytes(2, "little")
    result = api_client.post(
        "/stock-solutions/modbus/read-preview",
        json={"profile": profile, "channel": "main", "transaction_id": 7, "response_hex": response.hex()},
    )
    assert result.status_code == 200, result.text
    assert result.json()["raw"] == 1.25
    assert result.json()["flow_m3_h"] == pytest.approx(0.125)


def test_profile_rejects_overlapping_meter_registers(api_client):
    profile = _profile("modbus_tcp")
    profile["flowmeters"]["A"] = dict(profile["flowmeters"]["main"])
    profile["modbus_read"]["meters"]["A"] = dict(profile["modbus_read"]["meters"]["main"])
    result = api_client.post("/stock-solutions/equipment-profile/validate", json=profile)
    assert result.status_code == 422


@pytest.mark.parametrize("transport", ["modbus_tcp", "modbus_rtu"])
def test_virtual_plc_uses_real_read_codec_without_endpoint(api_client, transport):
    url = "/stock-solutions/modbus/read-preview"
    payload = {"profile": _profile(transport), "channel": "main", "transaction_id": 7}
    response = api_client.post(url, json={**payload, "virtual_register_words": [50]})
    assert response.status_code == 200, response.text
    simulated = response.json()
    assert simulated["simulated"] is True
    assert simulated["authorization"] == "not_authorized"
    assert simulated["hardware_command"] is False
    assert simulated["live_measurement"] is False
    assert simulated["flow_m3_h"] == pytest.approx(5)
    real_codec = api_client.post(url, json={**payload, "response_hex": simulated["response_hex"]})
    assert real_codec.status_code == 200, real_codec.text
    assert real_codec.json()["raw"] == simulated["raw"]
    assert real_codec.json()["request_hex"] == simulated["request_hex"]
    assert api_client.post(url, json={**payload, "virtual_register_words": [1, 2]}).status_code == 400
    for invalid in ([65536], [-1], [True], [1.5]):
        assert api_client.post(url, json={**payload, "virtual_register_words": invalid}).status_code == 422
    assert (
        api_client.post(
            url, json={**payload, "virtual_register_words": [50], "response_hex": simulated["response_hex"]}
        ).status_code
        == 422
    )
