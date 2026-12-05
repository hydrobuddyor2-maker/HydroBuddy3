"""Independent test-only PLC peer consumes actual HMI request envelopes."""

import json
import math
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from threading import Lock

import pytest

from horticalc.solver_history import snapshot_fingerprint
from tests.test_injection_session import _sign_gateway_frame, _signed_gateway_payload


class _PLC:
    """Reference test model, never a deployed controller or a source of hardware approval."""

    def __init__(self, request):
        self.plc_id = request["plc_id"]
        self.profile = request["profile_fingerprint"]
        self.session = request["session_id"]
        self.revision = 0
        self.owner = None
        self.latched = False
        self.active = False
        self.seen = set()
        self.lock = Lock()
        self.lease_until = None
        # These outputs are memory-only simulated motor setpoints, never hardware addresses.
        self.outputs = {}
        self.session_limits = {}
        self.local_totals = {}
        self.fault_reason = None
        self.last_scan = None

    def protect(self, failure):
        if failure:
            self.latched = True
            self.active = False
            self.owner = None
            self.lease_until = None
            self.outputs = dict.fromkeys(self.outputs, 0.0)
            self.fault_reason = failure

    def scan(
        self,
        now,
        *,
        flow=0.98,
        sensor_valid=True,
        pressure=2.0,
        level=100.0,
        communication_ok=True,
        emergency_stop=False,
    ):
        with self.lock:
            if (
                not all(math.isfinite(value) for value in (now, flow, pressure, level))
                or (self.last_scan is not None and now < self.last_scan)
                or flow <= 0.01
                or sensor_valid is not True
                or communication_ok is not True
                or emergency_stop is not False
                or not 1 <= pressure <= 3
                or level <= 1
                or (self.active and (self.lease_until is None or now >= self.lease_until))
            ):
                self.protect("independent_interlock")
            else:
                self.last_scan = now

    def meter_interval(self, seconds, available):
        """Integrate ideal pump motion up to each independent local counter trip."""
        with self.lock:
            volumes = {}
            for key, hz in self.outputs.items():
                volume = hz * 2.0 * seconds / 3600
                if key in self.session_limits:
                    remaining = self.session_limits[key] - self.local_totals.get(key, 0.0)
                    volume = min(volume, max(0.0, remaining))
                if volume > available.get(key, 0.0):
                    self.protect("insufficient_stock")
                    return {}
                volumes[key] = volume
            for key, volume in volumes.items():
                total = self.local_totals.get(key, 0.0) + volume
                self.local_totals[key] = total
                if key in self.session_limits and total >= self.session_limits[key]:
                    self.outputs[key] = 0.0
            self.active = any(self.outputs.values())
            return volumes

    def restart(self):
        with self.lock:
            self.protect("restart_requires_local_review")

    def receive(self, request, now, authenticated_operator):
        with self.lock:
            return self._receive(request, now, authenticated_operator)

    def receive_packets(self, packets, now, authenticated_operator):
        """Independent receiver for a complete isolated GATT transaction."""
        if not 1 <= len(packets) <= 118:
            raise ValueError("Invalid simulation packet count")
        tag = packets[0][1:17]
        for index, packet in enumerate(packets):
            if (
                not 22 <= len(packet) <= 160
                or packet[0] != 1
                or packet[1:17] != tag
                or int.from_bytes(packet[17:19], "big") != index
                or int.from_bytes(packet[19:21], "big") != len(packets)
                or (index < len(packets) - 1 and len(packet) != 160)
            ):
                raise ValueError("Incomplete, unordered or inconsistent simulation packet")
        data = b"".join(packet[21:] for packet in packets)
        if len(data) > 16384:
            raise ValueError("Oversized simulation request")

        def unique_object(pairs):
            obj = {}
            for key, value in pairs:
                if key in obj:
                    raise ValueError("Duplicate simulation request key")
                obj[key] = value
            return obj

        envelope = json.loads(data, object_pairs_hook=unique_object)
        if (
            not isinstance(envelope, dict)
            or set(envelope) != {"protocol", "hardware_command", "execution_authorized", "request"}
            or envelope["protocol"] != "agrinest-simulation-request-v1"
            or envelope["hardware_command"] is not False
            or envelope["execution_authorized"] is not False
        ):
            raise ValueError("Invalid simulation envelope")
        request = envelope["request"]
        if (
            not isinstance(request, dict)
            or request.get("route") != "ble"
            or not isinstance(request.get("fingerprint"), str)
            or request["fingerprint"][:32] != tag.hex()
        ):
            raise ValueError("Simulation packet identity mismatch")
        try:
            result = self.receive(request, now, authenticated_operator)
        except (KeyError, TypeError, ValueError, OverflowError) as exc:
            raise ValueError("Invalid simulation request") from exc
        return request, result

    def _receive(self, request, now, authenticated_operator):
        body = {key: value for key, value in request.items() if key != "fingerprint"}
        if (
            not math.isfinite(now)
            or snapshot_fingerprint(body) != request["fingerprint"]
            or request["schema_version"] != 1
            or request["route"] not in {"wired", "ble", "local"}
            or request["purpose"] != "diagnostic_request"
            or request["hardware_command"] is not False
            or request["plc_id"] != self.plc_id
            or request["profile_fingerprint"] != self.profile
            or request["session_id"] != self.session
            or request["operator_id"] != authenticated_operator
            or request["request_id"] in self.seen
            or not request["issued_at_s"] <= now < request["expires_at_s"]
        ):
            return "rejected"
        self.seen.add(request["request_id"])
        if request["action"] == "stop":
            self.protect("operator_stop")
            self.revision += 1
            return "accepted"
        if self.active and (self.lease_until is None or now >= self.lease_until):
            self.protect("expired_before_panel_update")
        if self.latched or request["expected_revision"] != self.revision:
            return "rejected"
        actor = (request["operator_id"], request["route"])
        action = request["action"]
        if action == "claim" and self.owner is None:
            self.owner = actor
        elif action == "release" and actor == self.owner and not self.active:
            self.owner = None
        elif action == "apply_recipe" and actor == self.owner and request["setpoint_estimates"]:
            values = request["setpoint_estimates"]
            if any(
                item.get("unit") != "Hz"
                or not isinstance(item.get("value"), (int, float))
                or isinstance(item["value"], bool)
                or not math.isfinite(item["value"])
                or not 0 <= item["value"] <= 50
                for item in values.values()
            ):
                return "rejected"
            limits = {
                key: item["session_limit_liters"] for key, item in values.items() if "session_limit_liters" in item
            }
            if limits and (
                limits.keys() != values.keys()
                or any(
                    isinstance(limit, bool)
                    or not isinstance(limit, (int, float))
                    or not math.isfinite(limit)
                    or limit <= self.local_totals.get(key, 0.0)
                    for key, limit in limits.items()
                )
            ):
                return "rejected"
            completed = request.get("completed_session_liters", {})
            if completed and (not limits or completed.keys() & values.keys()):
                return "rejected"
            if any(
                self.local_totals.get(key) != total or self.outputs.get(key, 0.0) != 0
                for key, total in completed.items()
            ):
                return "rejected"
            if self.session_limits and self.session_limits != {**limits, **completed}:
                return "rejected"
            self.session_limits.update(limits)
            self.outputs = {channel: float(item["value"]) for channel, item in values.items()}
            self.active = any(value > 0 for value in self.outputs.values())
            self.lease_until = now + 1
        else:
            return "rejected"
        self.revision += 1
        return "accepted"


def _payload(api_client):
    payload, key = _signed_gateway_payload(api_client)
    settings = payload["session_preview"]
    profile = settings["profile"]
    profile["transport"] = "modbus_tcp"
    profile["plc_id"] = "plc-shared"
    profile["modbus_read"] = {
        "unit_id": 7,
        "meters": {
            name: {"address": index, "function": 3, "encoding": "uint16", "scale": 1}
            for index, name in enumerate(profile["flowmeters"])
        },
    }
    profile["wired_endpoint"] = {"host": "127.0.0.1", "port": 1502, "unit_id": 7, "timeout_s": 1}
    profile["pump_curves"] = {
        channel: {
            "unit": "Hz",
            "pressure_bar": 2,
            "points": [{"flow_l_per_h": 0, "setpoint": 0}, {"flow_l_per_h": 100, "setpoint": 50}],
        }
        for channel in ("A", "B")
    }
    response = api_client.post("/stock-solutions/equipment-profile/validate", json=profile)
    assert response.status_code == 200, response.text
    fingerprint = response.json()["fingerprint"]
    settings["profile_fingerprint"] = fingerprint
    settings["gateway_frame"].update(plc_id="plc-shared", profile_fingerprint=fingerprint)
    settings["gateway_previous"]["profile_fingerprint"] = fingerprint
    settings["gateway_proof"] = _sign_gateway_frame(key, settings["gateway_frame"])
    return payload, key


def _request(api_client, payload, route, action, actor, number, revision):
    payload = deepcopy(payload)
    payload["session_preview"]["panel_intent"] = {
        "route": route,
        "action": action,
        "operator_id": actor,
        "request_id": str(number),
        "expected_revision": revision,
    }
    response = api_client.post("/stock-solutions/plan", json=payload)
    assert response.status_code == 200, response.text
    result = response.json()["session_preview"]["plc_panel_request"]
    assert result["status"] == "prepared_not_sent", result
    assert not result["hardware_command"] and not result["execution_authorized"]
    assert not result["operator_authenticated"]
    return result["request"]


@pytest.mark.parametrize("repeat", range(5))
@pytest.mark.parametrize(
    "fault",
    ["conflict", "replay", "expired", "foreign", "identity", "flow", "sensor", "lease", "pressure", "emergency"],
)
def test_shared_plc_panel_fault_cycles(api_client, repeat, fault):
    payload, key = _payload(api_client)
    route = ("wired", "ble", "local")[repeat % 3]
    other = {"wired": "ble", "ble": "local", "local": "wired"}[route]
    claim = _request(api_client, payload, route, "claim", "owner", 1, 0)
    plc = _PLC(claim)
    assert plc.receive(claim, 101, "owner") == "accepted"
    apply = _request(api_client, payload, route, "apply_recipe", "owner", 2, 1)
    assert apply["setpoint_estimates"]["A"]["value"] == pytest.approx(5)
    assert plc.receive(apply, 101, "owner") == "accepted"
    assert plc.active
    assert plc.outputs == {"A": 5.0, "B": 5.0}
    competing = _request(api_client, payload, other, "claim", "other", 3, 2)
    if fault == "conflict":
        assert plc.receive(competing, 101, "other") == "rejected"
        assert plc.active and plc.owner == ("owner", route)
    elif fault == "replay":
        assert plc.receive(apply, 101, "owner") == "rejected"
    elif fault == "expired":
        assert plc.receive(competing, competing["expires_at_s"], "other") == "rejected"
    elif fault == "foreign":
        competing["plc_id"] = "foreign"
        assert plc.receive(competing, 101, "other") == "rejected"
    elif fault == "identity":
        assert plc.receive(competing, 101, "owner") == "rejected"
    else:
        if fault == "emergency":
            stop = _request(api_client, payload, other, "stop", "other", 4, 0)
            assert plc.receive(stop, 101, "other") == "accepted"
        elif fault == "lease":
            plc.scan(102)
        else:
            inputs = {
                "flow": {"flow": 0.0},
                "sensor": {"sensor_valid": False},
                "pressure": {"pressure": 4.0},
            }
            plc.scan(101, **inputs[fault])
            damaged = deepcopy(payload)
            settings = damaged["session_preview"]
            frame = settings["gateway_frame"]
            if fault == "flow":
                frame["samples"]["main"]["raw"] = 0
            elif fault == "sensor":
                frame["samples"]["A"]["quality"] = "fault"
            else:
                settings["mode_settings"] = {
                    "pressure_limit": {"minimum": 1, "maximum": 3},
                    "pressure_reading": {"sampled_at_s": 100, "quality": "good", "value": 4, "unit": "bar"},
                }
            settings["gateway_proof"] = _sign_gateway_frame(key, frame)
            settings["panel_intent"] = {
                "route": route,
                "action": "apply_recipe",
                "operator_id": "owner",
                "request_id": "5",
                "expected_revision": 2,
            }
            response = api_client.post("/stock-solutions/plan", json=damaged)
            assert response.status_code == 200, response.text
            report = response.json()["session_preview"]
            assert report["stop_required"]
            assert report["plc_panel_request"]["status"] == "blocked"
            assert report["plc_panel_request"]["request"] is None
        assert not plc.active and plc.latched
        assert plc.outputs == {"A": 0.0, "B": 0.0}
        assert plc.receive(competing, 101, "other") == "rejected"
        assert not plc.active


def test_panel_request_explicit_transfer_when_idle(api_client):
    payload, _ = _payload(api_client)
    claim = _request(api_client, payload, "wired", "claim", "owner", 1, 0)
    plc = _PLC(claim)
    assert plc.receive(claim, 101, "owner") == "accepted"
    release = _request(api_client, payload, "wired", "release", "owner", 2, 1)
    assert plc.receive(release, 101, "owner") == "accepted"
    claim_ble = _request(api_client, payload, "ble", "claim", "other", 3, 2)
    assert plc.receive(claim_ble, 101, "other") == "accepted"
    assert plc.owner == ("other", "ble")


def test_simultaneous_claims_share_one_plc_owner(api_client):
    payload, _ = _payload(api_client)
    first = _request(api_client, payload, "wired", "claim", "wired-user", 1, 0)
    second = _request(api_client, payload, "ble", "claim", "ble-user", 2, 0)
    plc = _PLC(first)
    with ThreadPoolExecutor(max_workers=2) as executor:
        a = executor.submit(plc.receive, first, 101, "wired-user")
        b = executor.submit(plc.receive, second, 101, "ble-user")
        assert sorted((a.result(), b.result())) == ["accepted", "rejected"]
    assert plc.revision == 1
    assert plc.owner in {("wired-user", "wired"), ("ble-user", "ble")}


@pytest.mark.parametrize(
    "fault",
    [
        "none",
        "rejected",
        "wrong_request",
        "wrong_plc",
        "expired",
        "review_after_expiry",
        "tampered",
        "replay",
        "changed_reference",
    ],
)
def test_ble_signed_receipt_matches_prepared_request(api_client, fault):
    payload, key = _payload(api_client)
    prepared = _request(api_client, payload, "ble", "claim", "owner", 1, 0)
    settings = payload["session_preview"]
    reference = deepcopy(prepared)
    frame = settings["gateway_frame"]
    frame["sequence"] += 1
    frame["panel_receipt"] = {
        "request_id": prepared["request_id"],
        "request_fingerprint": prepared["fingerprint"],
        "session_id": prepared["session_id"],
        "plc_id": prepared["plc_id"],
        "revision": 1,
        "received_at_s": 101.5,
        "status": "rejected" if fault == "rejected" else "received",
    }
    settings["evaluated_at_s"] = 101.5
    for sample in frame["samples"].values():
        sample["sampled_at_s"] = 101.5
    if fault == "wrong_request":
        frame["panel_receipt"]["request_id"] = "other"
    elif fault == "wrong_plc":
        frame["panel_receipt"]["plc_id"] = "another-plc"
    elif fault == "expired":
        frame["panel_receipt"]["received_at_s"] = prepared["expires_at_s"]
        settings["evaluated_at_s"] = prepared["expires_at_s"]
        for sample in frame["samples"].values():
            sample["sampled_at_s"] = settings["evaluated_at_s"]
    elif fault == "review_after_expiry":
        settings["evaluated_at_s"] = prepared["expires_at_s"]
        for sample in frame["samples"].values():
            sample["sampled_at_s"] = settings["evaluated_at_s"]
    elif fault == "changed_reference":
        reference["expires_at_s"] += 1
    elif fault == "replay":
        settings["gateway_previous"]["sequence"] = frame["sequence"]
    proof = _sign_gateway_frame(key, frame)
    if fault == "tampered":
        frame["panel_receipt"]["revision"] = 2
    request = {
        "profile": settings["profile"],
        "frame": frame,
        "proof": proof,
        "previous": settings["gateway_previous"],
        "evaluated_at_s": settings["evaluated_at_s"],
        "panel_receipt_reference": reference,
    }
    response = api_client.post("/stock-solutions/gateway/review", json=request)
    assert response.status_code == 200, response.text
    result = response.json()
    receipt = result["panel_receipt_review"]
    assert not result["hardware_command"] and not receipt["hardware_command"]
    if fault in ("none", "rejected"):
        assert receipt["matched"]
        assert receipt["status"] == ("matched_received" if fault == "none" else "matched_rejected")
    else:
        assert receipt["status"] == "blocked" and not receipt["matched"]
        assert receipt["receipt"] is None
    settings["gateway_proof"] = proof
    settings["panel_receipt_reference"] = reference
    response = api_client.post("/stock-solutions/plan", json=payload)
    assert response.status_code == 200, response.text
    assert response.json()["session_preview"]["gateway_review"]["panel_receipt_review"] == receipt


@pytest.mark.parametrize("with_reference", [False, True])
def test_ble_receipt_durable_ingestion_rejects_replayed_frame(
    api_client, monkeypatch, isolated_app_root, with_reference
):
    from types import SimpleNamespace

    monkeypatch.setattr("horticalc.injection_session.time", SimpleNamespace(time=lambda: 101))
    payload, key = _payload(api_client)
    prepared = _request(api_client, payload, "ble", "claim", "owner", 1, 0)
    settings = payload["session_preview"]
    frame = settings["gateway_frame"]
    frame["panel_receipt"] = {
        "request_id": prepared["request_id"],
        "request_fingerprint": prepared["fingerprint"],
        "session_id": prepared["session_id"],
        "plc_id": prepared["plc_id"],
        "revision": 1,
        "received_at_s": 101,
        "status": "received",
    }
    request = {"profile": settings["profile"], "frame": frame, "proof": _sign_gateway_frame(key, frame)}
    if with_reference:
        request["panel_receipt_reference"] = prepared
    route = "/stock-solutions/gateway/accept"
    first = api_client.post(route, json=request)
    assert first.status_code == 200, first.text
    result = first.json()
    assert result["accepted"] and result["history_persisted"]
    assert result["panel_receipt_review"]["status"] == ("matched_received" if with_reference else "signed_unmatched")
    second = api_client.post(route, json=request)
    assert second.status_code == 200, second.text
    replay = second.json()
    assert not replay["accepted"]
    assert replay["panel_receipt_review"]["status"] == "blocked"
    assert replay["panel_receipt_review"]["receipt"] is None


def test_fresh_signed_frame_cannot_confirm_old_receipt_again(api_client, monkeypatch, isolated_app_root):
    from types import SimpleNamespace

    clock = [101.0]
    monkeypatch.setattr("horticalc.injection_session.time", SimpleNamespace(time=lambda: clock[0]))
    payload, key = _payload(api_client)
    prepared = _request(api_client, payload, "ble", "claim", "owner", 1, 0)
    settings = payload["session_preview"]
    frame = settings["gateway_frame"]
    frame["panel_receipt"] = {
        "request_id": prepared["request_id"],
        "request_fingerprint": prepared["fingerprint"],
        "session_id": prepared["session_id"],
        "plc_id": prepared["plc_id"],
        "revision": 1,
        "received_at_s": 101.0,
        "status": "received",
    }

    def accept():
        response = api_client.post(
            "/stock-solutions/gateway/accept",
            json={
                "profile": settings["profile"],
                "frame": frame,
                "proof": _sign_gateway_frame(key, frame),
                "panel_receipt_reference": prepared,
            },
        )
        assert response.status_code == 200, response.text
        return response.json()

    first = accept()
    assert first["accepted"] and first["history_persisted"]
    assert first["panel_receipt_review"]["status"] == "matched_received"
    clock[0] = 101.25
    frame["sequence"] += 1
    for sample in frame["samples"].values():
        sample["sampled_at_s"] = clock[0]
    next_frame = accept()
    assert next_frame["accepted"] and next_frame["history_persisted"]
    assert next_frame["panel_receipt_review"]["status"] == "blocked"
    assert next_frame["panel_receipt_review"]["reasons"] == ["panel_receipt_not_new_since_history"]
    assert not next_frame["panel_receipt_review"]["matched"]


def test_three_panels_share_one_simulated_motor_owner(api_client):
    payload, _ = _payload(api_client)
    routes = ("wired", "ble", "local")
    claims = [_request(api_client, payload, route, "claim", route, i, 0) for i, route in enumerate(routes)]
    plc = _PLC(claims[0])
    with ThreadPoolExecutor(max_workers=3) as executor:
        futures = [
            executor.submit(plc.receive, request, 101, route) for route, request in zip(routes, claims, strict=True)
        ]
        assert sorted(future.result() for future in futures) == ["accepted", "rejected", "rejected"]
    assert plc.revision == 1
    owner, route = plc.owner
    apply = _request(api_client, payload, route, "apply_recipe", owner, 4, 1)
    assert plc.receive(apply, 101, owner) == "accepted"
    assert plc.outputs == {"A": 5.0, "B": 5.0}
    other = next(candidate for candidate in routes if candidate != route)
    stop = _request(api_client, payload, other, "stop", other, 5, 0)
    assert plc.receive(stop, 101, other) == "accepted"
    assert plc.latched and not plc.active
    assert plc.outputs == {"A": 0.0, "B": 0.0}


@pytest.mark.parametrize(
    "failure",
    [
        {"communication_ok": False},
        {"emergency_stop": True},
        {"level": 0.0},
        {"flow": float("nan")},
        {"pressure": float("inf")},
        {"level": float("nan")},
        {"sensor_valid": False},
        {"flow": 0.0},
    ],
)
def test_independent_virtual_plc_protection_zeroes_motors_and_prevents_restart(api_client, failure):
    payload, _ = _payload(api_client)
    claim = _request(api_client, payload, "ble", "claim", "owner", 1, 0)
    plc = _PLC(claim)
    assert plc.receive(claim, 101, "owner") == "accepted"
    apply = _request(api_client, payload, "ble", "apply_recipe", "owner", 2, 1)
    assert plc.receive(apply, 101, "owner") == "accepted"
    assert plc.outputs == {"A": 5.0, "B": 5.0}
    plc.scan(101, **failure)
    assert plc.latched and not plc.active and plc.owner is None
    assert plc.outputs == {"A": 0.0, "B": 0.0}
    plc.scan(101.1)
    plc.restart()
    retry = _request(api_client, payload, "local", "claim", "other", 3, 2)
    assert plc.receive(retry, 101.1, "other") == "rejected"
    assert plc.outputs == {"A": 0.0, "B": 0.0}
    assert plc.lease_until is None
