"""Software tests of the real Windows adapter's signed frame and confirmed-write boundary."""

import base64
import json
from contextlib import contextmanager
from copy import deepcopy
from types import SimpleNamespace

import pytest

from horticalc import windows_ble
from tests.test_injection_session import _sign_gateway_frame
from tests.test_plc_panel_contract import _PLC, _payload, _request


def _fixture(api_client, simulation=False, include_payload=False):
    payload, key = _payload(api_client)
    settings = payload["session_preview"]
    profile = settings["profile"]
    profile["ble_binding"]["receipt_probe_uuid"] = "33333333-1234-1234-1234-123456789abc"
    profile["ble_binding"]["frame_characteristic_uuids"] += [
        "44444444-1234-1234-1234-123456789abc",
        "55555555-1234-1234-1234-123456789abc",
        "66666666-1234-1234-1234-123456789abc",
    ]
    if simulation:
        profile["ble_binding"]["simulation_request_uuid"] = "77777777-1234-1234-1234-123456789abc"
        settings["gateway_frame"]["simulation_request_capability"] = {
            "protocol": "agrinest-simulation-request-v1",
            "characteristic_uuid": profile["ble_binding"]["simulation_request_uuid"],
        }
    descriptor = api_client.post("/stock-solutions/equipment-profile/validate", json=profile)
    assert descriptor.status_code == 200, descriptor.text
    fingerprint = descriptor.json()["fingerprint"]
    settings["profile_fingerprint"] = fingerprint
    for name in ("gateway_frame", "gateway_previous"):
        settings[name]["profile_fingerprint"] = fingerprint
    before = deepcopy(settings["gateway_frame"])
    settings["gateway_proof"] = _sign_gateway_frame(key, before)
    reference = _request(
        api_client, payload, "ble", "apply_recipe" if simulation else "claim", "owner", 1, 1 if simulation else 0
    )
    after = deepcopy(before)
    after["sequence"] += 1
    for sample in after["samples"].values():
        sample["sampled_at_s"] = 101.5
    after["panel_receipt"] = {
        "request_id": reference["request_id"],
        "request_fingerprint": reference["fingerprint"],
        "session_id": reference["session_id"],
        "plc_id": reference["plc_id"],
        "revision": 1,
        "received_at_s": 101.5,
        "status": "received",
    }
    request = windows_ble.WindowsBLEProbeRequest(profile=profile, reference=reference, simulation=simulation)
    result = (request, key, before, after)
    return (*result, payload) if include_payload else result


def _encode(binding, key, frame):
    proof = _sign_gateway_frame(key, frame)
    payload = bytes.fromhex(proof["payload_hex"])
    chunks = [payload[offset : offset + 512] for offset in range(0, len(payload), 512)]
    assert len(chunks) <= len(binding.frame_characteristic_uuids)
    manifest = {
        "schema_version": 2,
        "length": len(payload),
        "chunk_count": len(chunks),
        "signature": proof["signature_hex"],
    }
    values = {binding.characteristic_uuid: base64.b64encode(json.dumps(manifest).encode()).decode()}
    for identifier, chunk in zip(binding.frame_characteristic_uuids, chunks, strict=False):
        values[identifier] = base64.b64encode(chunk).decode()
    return values


@pytest.mark.parametrize("fault", ["none", "initial_identity", "expired", "wrong_receipt", "replayed"])
def test_windows_transport_checks_real_signed_frames_and_never_sends_action(api_client, monkeypatch, fault):
    request, key, before, after = _fixture(api_client)
    binding = request.profile.ble_binding
    if fault == "initial_identity":
        before["device_id"] = "wrong"
    if fault == "wrong_receipt":
        after["panel_receipt"]["request_id"] = "wrong"
    if fault == "replayed":
        after["sequence"] = before["sequence"]
    clock = [101.5]
    monkeypatch.setattr(windows_ble, "time", SimpleNamespace(time=lambda: clock[0]))
    writes = []
    closed = []

    class Peer:
        def read(self):
            if not writes:
                if fault == "expired":
                    clock[0] = request.reference.expires_at_s
                return _encode(binding, key, before)
            return _encode(binding, key, after)

        def send(self, message):
            writes.append(json.loads(base64.b64decode(message["probe_b64"])))
            assert message["expires_at_s"] == request.reference.expires_at_s

    @contextmanager
    def open_session(config):
        assert config["service"] == binding.service_uuid
        assert config["probe"] == binding.receipt_probe_uuid
        try:
            yield Peer()
        finally:
            closed.append(True)

    if fault == "none":
        result = windows_ble.exchange_windows_receipt_probe(request, open_session=open_session)
        assert result["frame"]["panel_receipt"] == after["panel_receipt"]
        assert result["evidence_scope"] == "signed_non_executing_receipt"
        assert result["physical_approval"] is False
        assert not result["hardware_command"] and not result["execution_authorized"]
    else:
        with pytest.raises(ValueError):
            windows_ble.exchange_windows_receipt_probe(request, open_session=open_session)
    assert closed == [True]
    if fault in {"initial_identity", "expired"}:
        assert writes == []
    else:
        reference = request.reference
        assert writes == [
            {
                "schema_version": 1,
                "purpose": "receipt_probe",
                "hardware_command": False,
                "request_id": reference.request_id,
                "request_fingerprint": reference.fingerprint,
                "plc_id": reference.plc_id,
                "session_id": reference.session_id,
            }
        ]


def test_windows_adapter_refuses_invalid_request_before_opening_device(api_client, monkeypatch):
    request, _, _, _ = _fixture(api_client)
    monkeypatch.setattr(windows_ble, "time", SimpleNamespace(time=lambda: 101.5))
    bad = request.model_copy(update={"reference": request.reference.model_copy(update={"fingerprint": "0" * 64})})

    def must_not_open(config):
        raise AssertionError("Invalid reference must not open a GATT session")

    with pytest.raises(ValueError, match="authenticated"):
        windows_ble.exchange_windows_receipt_probe(bad, open_session=must_not_open)


@pytest.mark.parametrize(
    "fault", ["none", "missing_capability", "wrong_capability", "incomplete", "tampered", "replay", "receipt_conflict"]
)
def test_windows_full_request_reaches_existing_virtual_plc(api_client, monkeypatch, fault):
    request, key, before, after = _fixture(api_client, simulation=True)
    reference = request.reference.model_dump(mode="json")
    plc = _PLC(reference)
    plc.owner = ("owner", "ble")
    plc.revision = 1
    binding = request.profile.ble_binding
    if fault == "missing_capability":
        before.pop("simulation_request_capability")
    if fault == "wrong_capability":
        before["simulation_request_capability"]["characteristic_uuid"] = binding.receipt_probe_uuid
    if fault in {"replay", "receipt_conflict"}:
        before["panel_receipt"] = deepcopy(after["panel_receipt"])
        if fault == "receipt_conflict":
            before["panel_receipt"]["request_id"] = "conflicting-id"
    monkeypatch.setattr(windows_ble, "time", SimpleNamespace(time=lambda: 101.5))
    sent = []

    class Peer:
        def read(self):
            return _encode(binding, key, after if sent else before)

        def send(self, message):
            packets = [base64.b64decode(value) for value in message["packets"]]
            sent.extend(packets)
            if fault == "incomplete":
                packets.pop()
            if fault == "tampered":
                packets[-1] = packets[-1][:-1] + b"!"
            assert len(packets) > 1
            count = int.from_bytes(packets[0][19:21], "big")
            if count != len(packets):
                raise ValueError("Incomplete simulation request")
            for index, packet in enumerate(packets):
                assert 22 <= len(packet) <= 160
                assert packet[0] == 1
                assert packet[1:17].hex() == reference["fingerprint"][:32]
                assert int.from_bytes(packet[17:19], "big") == index
                assert int.from_bytes(packet[19:21], "big") == count
            envelope = json.loads(b"".join(packet[21:] for packet in packets))
            assert envelope["protocol"] == "agrinest-simulation-request-v1"
            assert envelope["hardware_command"] is False
            assert envelope["execution_authorized"] is False
            assert envelope["request"] == reference
            assert plc.receive(envelope["request"], 101.5, "owner") == "accepted"
            after["panel_receipt"]["revision"] = plc.revision

    @contextmanager
    def open_session(config):
        assert config["probe"] == binding.simulation_request_uuid and config["simulation"]
        yield Peer()

    if fault == "none":
        result = windows_ble.exchange_windows_receipt_probe(request, open_session=open_session)
        assert plc.active
        assert plc.outputs == {"A": 5.0, "B": 5.0}
        plc.scan(101.5, emergency_stop=True)
        assert plc.outputs == {"A": 0.0, "B": 0.0}
        assert plc.latched and not plc.active
        assert result["frame"]["panel_receipt"]["revision"] == 2
        assert result["execution_authorized"] is False
        assert result["hardware_command"] is False
    else:
        with pytest.raises(ValueError):
            windows_ble.exchange_windows_receipt_probe(request, open_session=open_session)
        assert not plc.active
        if fault in {"missing_capability", "wrong_capability", "replay", "receipt_conflict"}:
            assert not sent


@pytest.mark.parametrize("fault", ["none", "expired", "changed_reference", "missing_binding", "overlap"])
def test_full_simulation_request_api_uses_existing_prepared_reference(api_client, monkeypatch, fault):
    settings, _, _, _ = _fixture(api_client, simulation=True)
    reference = settings.reference.model_dump(mode="json")
    profile = settings.profile.model_dump(mode="json")
    now = reference["expires_at_s"] if fault == "expired" else 101.5
    monkeypatch.setattr("horticalc.injection_session.time", SimpleNamespace(time=lambda: now))
    if fault == "changed_reference":
        reference["setpoint_estimates"]["A"]["value"] += 1
    elif fault == "missing_binding":
        profile["ble_binding"].pop("simulation_request_uuid")
    elif fault == "overlap":
        profile["ble_binding"]["simulation_request_uuid"] = profile["ble_binding"]["receipt_probe_uuid"]
    response = api_client.post(
        "/stock-solutions/gateway/simulation-request", json={"profile": profile, "reference": reference}
    )
    if fault == "none":
        assert response.status_code == 200, response.text
        result = response.json()
        envelope = json.loads(bytes.fromhex(result["envelope_hex"]))
        assert envelope["request"] == reference
        assert envelope["request"]["action"] == "apply_recipe"
        assert envelope["request"]["setpoint_estimates"]["A"]["value"] == pytest.approx(5)
        assert not envelope["hardware_command"] and not envelope["execution_authorized"]
    else:
        assert response.status_code == (422 if fault == "overlap" else 400), response.text


def test_ble_full_claim_apply_stop_through_same_virtual_plc(api_client, monkeypatch, isolated_app_root):
    template, key, frame, _, payload = _fixture(api_client, simulation=True, include_payload=True)
    profile = template.profile
    binding = profile.ble_binding
    clock = [101.25]
    monkeypatch.setattr(windows_ble, "time", SimpleNamespace(time=lambda: clock[0]))
    monkeypatch.setattr("horticalc.injection_session.time", SimpleNamespace(time=lambda: clock[0]))
    claim = _request(api_client, payload, "ble", "claim", "owner", 11, 0)
    apply = _request(api_client, payload, "ble", "apply_recipe", "owner", 12, 1)
    stop = _request(api_client, payload, "ble", "stop", "owner", 13, 2)
    plc = _PLC(claim)
    transmitted = []

    class Peer:
        def read(self):
            return _encode(binding, key, frame)

        def send(self, message):
            packets = [base64.b64decode(value) for value in message["packets"]]
            # Consume the actual ordered wire packets with the existing independent PLC peer.
            request, result = plc.receive_packets(packets, clock[0], "owner")
            transmitted.append(request["action"])
            frame["sequence"] += 1
            for sample in frame["samples"].values():
                sample["sampled_at_s"] = clock[0]
            frame["panel_receipt"] = {
                "request_id": request["request_id"],
                "request_fingerprint": request["fingerprint"],
                "session_id": request["session_id"],
                "plc_id": request["plc_id"],
                "revision": plc.revision,
                "received_at_s": clock[0],
                "status": "received" if result == "accepted" else "rejected",
            }

    @contextmanager
    def open_session(config):
        assert config["simulation"] and config["probe"] == binding.simulation_request_uuid
        yield Peer()

    for request, expected in ((claim, {}), (apply, {"A": 5.0, "B": 5.0}), (stop, {"A": 0.0, "B": 0.0})):
        settings = windows_ble.WindowsBLEProbeRequest(profile=profile, reference=request, simulation=True)
        result = windows_ble.exchange_windows_receipt_probe(settings, open_session=open_session)
        assert plc.outputs == expected
        assert result["frame"]["panel_receipt"]["status"] == "received"
        assert not result["hardware_command"] and not result["execution_authorized"]
        accepted = api_client.post(
            "/stock-solutions/gateway/accept",
            json={
                "profile": profile.model_dump(mode="json"),
                "frame": result["frame"],
                "proof": result["proof"],
                "panel_receipt_reference": request,
            },
        )
        assert accepted.status_code == 200, accepted.text
        assert accepted.json()["panel_receipt_review"]["status"] == "matched_received"
        assert accepted.json()["history_persisted"]
        clock[0] += 0.25

    assert transmitted == ["claim", "apply_recipe", "stop"]
    assert plc.revision == 3 and plc.latched and not plc.active
    assert plc.owner is None and plc.lease_until is None
