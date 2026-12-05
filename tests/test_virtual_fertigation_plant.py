"""Isolated test rig: real application APIs, virtual PLC, pumps and fluid inventory.

No hardware I/O, release module, production route, or second nutrient solver.
The hydraulic calibration is a declared ideal linear test fixture, not a real pump
curve. Signed fixture readings remain separate from optional modeled mixer estimates.
"""

import math
from copy import deepcopy
from types import SimpleNamespace

import pytest

from horticalc.injection_session import simulation_request_packets
from tests.test_agrinest_yara_soil import FERTILIZERS, PROFILE, WATER
from tests.test_injection_session import _sign_gateway_frame
from tests.test_plc_panel_contract import _PLC, _payload, _request
from tests.virtual_solution import VirtualMixer

CHANNELS = "ABCDEFGHIJKL"
MATERIALS = (
    "KNO₃",
    "KH₂PO₄",
    "K₂SO₄",
    "MgSO₄·7H₂O",
    "NH₄H₂PO₄",
    "H₃BO₃",
    "CuSO₄·5H₂O",
    "K₂HPO₄",
    "(NH₄)₂SO₄",
    "NH₄NO₃",
    "CO(NH₂)₂",
    "KCl",
)
PULSES_PER_LITER = 3600000
MODES = ("proportional", "fixed_session", "target_ec", "hybrid")
SENSORS = ("ec", "ec_inlet", "ph", "ph_inlet", "temperature", "temperature_inlet", "pressure", "level")


def _post(client, path, body, stage):
    response = client.post(path, json=body)
    assert response.status_code == 200, f"{stage}: {response.status_code} {response.text}"
    return response.json()


class _VirtualPlant:
    """One memory-only PLC and independent hydraulic plant, with twelve tanks."""

    def __init__(self, plc, carrier_l_per_h, *, mixer=None):
        self.mixer = mixer
        self.plc = plc
        self.carrier_l_per_h = carrier_l_per_h
        self.tanks = dict.fromkeys(CHANNELS, 50.0)
        self.stock_g_per_l = dict.fromkeys(CHANNELS, 0.0)
        self.remaining_grams = dict.fromkeys(CHANNELS, 0.0)
        self.delivered_grams = dict.fromkeys(CHANNELS, 0.0)
        self.delivered = dict.fromkeys(("main", *CHANNELS), 0.0)
        self.outlet_liters = 0.0

    def load_stock(self, concentrations):
        assert set(concentrations) == set(CHANNELS)
        assert all(math.isfinite(value) and value > 0 for value in concentrations.values())
        self.stock_g_per_l = dict(concentrations)
        self.remaining_grams = {channel: self.tanks[channel] * concentrations[channel] for channel in CHANNELS}

    def advance(self, now, seconds, **faults):
        assert math.isfinite(seconds) and 0 < seconds <= 0.5
        self.plc.scan(now, flow=self.carrier_l_per_h / 1000, **faults)
        flow = {"main": self.carrier_l_per_h}
        rates = {key: hz * 2 / 3600 for key, hz in self.plc.outputs.items() if hz > 0}
        volumes = self.plc.meter_interval(seconds, self.tanks)
        # Return interval means for mass accounting. Instantaneous readings below
        # reflect stopped motors even when they moved during part of this interval.
        flow.update({key: volumes.get(key, 0.0) * 3600 / seconds for key in CHANNELS})
        for channel, rate in flow.items():
            volume = rate * seconds / 3600
            self.delivered[channel] += volume
            if channel != "main":
                self.tanks[channel] -= volume
                grams = volume * self.stock_g_per_l[channel]
                self.remaining_grams[channel] -= grams
                self.delivered_grams[channel] += grams
        if self.mixer is not None:
            # Split at each counter trip so the washout after a stop is not
            # treated as continuous dosing at a lower concentration.
            ends = {key: min(seconds, v / rates[key]) for key, v in volumes.items() if v > 0}
            start = 0.0
            for end in sorted({seconds, *ends.values()}):
                elapsed = end - start
                part = {key: rates[key] * elapsed for key, stop in ends.items() if stop >= end}
                self.mixer.advance({"main": self.carrier_l_per_h * elapsed / 3600, **part})
                start = end
        self.outlet_liters += sum(flow.values()) * seconds / 3600
        return flow

    def readings(self, now, flows):
        return {
            channel: {
                "sampled_at_s": now,
                "quality": "good",
                "raw_unit": "register",
                "raw": (rate if channel == "main" else self.plc.outputs.get(channel, 0.0) * 2) / 1000,
                "counter": {"epoch": "virtual-plant", "count": round(self.delivered[channel] * PULSES_PER_LITER)},
            }
            for channel, rate in flows.items()
        }


def _plant_payload(client, mode):
    payload, key = _payload(client)
    # A controlled positive solve, with eleven fixed small loads so every
    # installed dosing channel is exercised. This is not a crop recommendation.
    solved = _post(
        client,
        "/solve",
        {
            "liters": 1000,
            "targets": {"K": 5},
            "water_profile": {"mg_per_l": {}, "osmosis_percent": 100},
            "fertilizers_allowed": list(MATERIALS),
            "fixed_grams": dict.fromkeys(MATERIALS[1:], 0.1),
        },
        "C1 real solver, twelve-channel reference load",
    )
    amounts = {item["name"]: item["grams"] for item in solved["fertilizers"]}
    assert set(amounts) == set(MATERIALS) and all(value > 0 for value in amounts.values())
    payload["recipe"].update(
        fertilizers=solved["fertilizers"],
        water_mg_l={},
        osmosis_percent=100,
    )
    payload["settings"] = {
        "mode": "multi",
        "tanks": {channel: {"liters": 1000, "factor": 100} for channel in CHANNELS},
        "assignments": dict(zip(MATERIALS, CHANNELS, strict=True)),
    }
    session = payload.pop("session_preview")
    plan = _post(client, "/stock-solutions/plan", payload, "C1-C3 preparation")
    assert plan["complete"] and plan["exportable"], plan["findings"]
    assert len(plan["tanks"]) == 12
    assert plan["delivery"]["stock_injected_liters"] == pytest.approx(120)
    assert plan["delivery"]["carrier_water_liters"] == pytest.approx(880)
    assert plan["final_solution"]["fertilizer_elements_mg_per_l"]["K"] == pytest.approx(5, abs=0.01)
    # Independently reconstruct every solid-stock concentration from the solver dose.
    for tank in plan["tanks"]:
        item = tank["ingredients"][0]
        assert item["unit"] == "g"
        assert item["stock_amount_per_l"] == pytest.approx(amounts[item["name"]] / 10)
    ec = plan["final_solution"]["ec"]["ec_mS_per_cm"]["25.0"]
    assert ec is not None and ec > 0, "C12: EC model unavailable for test mixture"
    profile = session["profile"]
    point = profile["pumps"]["A"]
    meter = profile["flowmeters"]["main"]
    curve = profile["pump_curves"]["A"]
    profile["pumps"] = {channel: dict(point) for channel in CHANNELS}
    profile["pump_curves"] = {channel: deepcopy(curve) for channel in CHANNELS}
    profile["flowmeters"] = {
        channel: {**meter, "pulses_per_liter": PULSES_PER_LITER} for channel in ("main", *CHANNELS)
    }
    profile["modbus_read"]["meters"] = {
        channel: {"address": index, "function": 3, "encoding": "uint16", "scale": 1}
        for index, channel in enumerate(("main", *CHANNELS))
    }
    profile["simultaneous_max_flow_l_per_h"] = 200
    profile["ble_binding"]["process_sensors"] = list(SENSORS)
    profile["ble_binding"]["simulation_request_uuid"] = "77777777-1234-1234-1234-123456789abc"
    profile["ble_binding"]["frame_characteristic_uuids"] = [
        f"{index:08x}-1234-1234-1234-123456789abc" for index in range(1, 13)
    ]
    descriptor = _post(client, "/stock-solutions/equipment-profile/validate", profile, "C9-C11 profile")
    fingerprint = descriptor["fingerprint"]
    session["profile_fingerprint"] = fingerprint
    session["pumps"] = {channel: {**point, "operating_pressure_bar": 2, "available_liters": 50} for channel in CHANNELS}
    session["counter_baselines"] = {channel: {"epoch": "virtual-plant", "count": 0} for channel in ("main", *CHANNELS)}
    session["previous_counters"] = deepcopy(session["counter_baselines"])
    frame = session["gateway_frame"]
    frame["profile_fingerprint"] = fingerprint
    session["gateway_previous"]["profile_fingerprint"] = fingerprint
    frame["simulation_request_capability"] = {
        "protocol": "agrinest-simulation-request-v1",
        "characteristic_uuid": profile["ble_binding"]["simulation_request_uuid"],
    }
    frame["samples"] = {
        channel: {
            "sampled_at_s": 100,
            "quality": "good",
            "raw_unit": "register",
            "raw": 0.88 if channel == "main" else 0,
            "counter": {"epoch": "virtual-plant", "count": 0},
        }
        for channel in ("main", *CHANNELS)
    }
    session["max_channel_skew_s"] = 0.2
    reading = {"sampled_at_s": 100, "quality": "good"}
    frame["process"] = {
        "ec_inlet": {**reading, "value": 0.0, "unit": "mS/cm", "temperature_basis_c": 25},
        "ec": {**reading, "value": ec, "unit": "mS/cm", "temperature_basis_c": 25},
        "ph_inlet": {**reading, "value": 7.0, "unit": "pH"},
        "ph": {**reading, "value": 6.0, "unit": "pH"},
        "temperature_inlet": {**reading, "value": 25.0, "unit": "°C"},
        "temperature": {**reading, "value": 25.0, "unit": "°C"},
        "pressure": {**reading, "value": 2.0, "unit": "bar"},
        "level": {**reading, "value": 50.0, "unit": "L"},
    }
    session["gateway_previous"]["process_times"] = dict.fromkeys(SENSORS, 99)
    session["gateway_proof"] = _sign_gateway_frame(key, frame)
    session["mode_settings"] = {
        "mode": mode,
        "require_dual_ec": True,
        "ec_target_mS_cm": ec,
        "ec_tolerance_mS_cm": 0.01,
        "ec_inlet_limit": {"minimum": 0, "maximum": 2},
        "ec_outlet_limit": {"minimum": 0, "maximum": 5},
        "pressure_limit": {"minimum": 1, "maximum": 3},
        "level_limit": {"minimum": 1, "maximum": 50},
        "ph_limit": {"minimum": 4, "maximum": 9},
        "ph_inlet_limit": {"minimum": 4, "maximum": 9},
        "temperature_limit": {"minimum": 5, "maximum": 40},
        "temperature_inlet_limit": {"minimum": 5, "maximum": 40},
    }
    payload["session_preview"] = session
    return payload, key


def _send_ble(client, payload, plc, reference, now):
    transfer = _post(
        client,
        "/stock-solutions/gateway/simulation-request",
        {"profile": payload["session_preview"]["profile"], "reference": reference},
        "C10 full request",
    )
    assert not transfer["hardware_command"] and not transfer["execution_authorized"]
    packets = simulation_request_packets(bytes.fromhex(transfer["envelope_hex"]), reference["fingerprint"])
    assert len(packets) > 1
    decoded, result = plc.receive_packets(packets, now, "owner")
    assert decoded == reference, "C10: complete request was not preserved"
    assert result == "accepted", f"C12: PLC rejected {reference['action']}"


@pytest.mark.parametrize("mode", MODES)
def test_virtual_plant_12_tanks_four_modes_real_api(api_client, monkeypatch, mode):
    payload, key = _plant_payload(api_client, mode)
    session = payload["session_preview"]
    clock = [101.0]
    monkeypatch.setattr("horticalc.injection_session.time", SimpleNamespace(time=lambda: clock[0]))
    claim = _request(api_client, payload, "ble", "claim", "owner", 1, 0)
    plc = _PLC(claim)
    plant = _VirtualPlant(plc, 880)
    doses = {item["name"]: item["grams"] for item in payload["recipe"]["fertilizers"]}
    concentrations = {channel: doses[name] / 10 for channel, name in zip(CHANNELS, MATERIALS, strict=True)}
    plant.load_stock(concentrations)
    _send_ble(api_client, payload, plc, claim, clock[0])
    apply = _request(api_client, payload, "ble", "apply_recipe", "owner", 2, 1)
    _send_ble(api_client, payload, plc, apply, clock[0])
    assert set(plc.outputs) == set(CHANNELS), "C12: missing pump output"
    assert plc.outputs == pytest.approx(dict.fromkeys(CHANNELS, 5.0)), "C5/C12: Hz conversion"
    if mode == "fixed_session":
        assert set(plc.session_limits) == set(CHANNELS)
        assert all(value > 0 for value in plc.session_limits.values())
    # Advance virtual time without sleep or any hardware access.
    clock[0] += 0.5
    flow = plant.advance(clock[0], 0.5)
    assert sum(flow.values()) == pytest.approx(1000), "C4: outlet L/h balance"
    assert plant.outlet_liters == pytest.approx(1000 * 0.5 / 3600), "C3/C11: volume balance"
    for channel in CHANNELS:
        assert plant.delivered[channel] == pytest.approx(10 * 0.5 / 3600)
        assert plant.tanks[channel] + plant.delivered[channel] == pytest.approx(50), f"C3: tank {channel}"
    for channel, name in zip(CHANNELS, MATERIALS, strict=True):
        assert plant.delivered_grams[channel] == pytest.approx(doses[name] * plant.outlet_liters / 1000)
        assert plant.remaining_grams[channel] + plant.delivered_grams[channel] == pytest.approx(
            50 * concentrations[channel]
        )
    frame = session["gateway_frame"]
    frame["sequence"] += 1
    frame["samples"] = plant.readings(clock[0], flow)
    frame["panel_receipt"] = {
        "request_id": apply["request_id"],
        "request_fingerprint": apply["fingerprint"],
        "session_id": apply["session_id"],
        "plc_id": apply["plc_id"],
        "revision": plc.revision,
        "received_at_s": clock[0],
        "status": "received",
    }
    for reading in frame["process"].values():
        reading["sampled_at_s"] = clock[0]
    frame["process"]["level"]["value"] = min(plant.tanks.values())
    session["gateway_proof"] = _sign_gateway_frame(key, frame)
    session["evaluated_at_s"] = clock[0]
    receipt = _post(
        api_client,
        "/stock-solutions/gateway/accept",
        {
            "profile": session["profile"],
            "frame": frame,
            "proof": session["gateway_proof"],
            "panel_receipt_reference": apply,
        },
        "C10 signed receipt",
    )
    assert receipt["history_persisted"] and receipt["panel_receipt_review"]["matched"]
    report = _post(api_client, "/stock-solutions/plan", payload, "C11-C13 feedback")["session_preview"]
    assert not report["stop_required"], report["stop_reasons"]
    assert report["targets"]["simultaneous_capacity"]["total_target_flow_l_per_h"] == pytest.approx(120)
    assert report["meters"]["main"]["flow_m3_h"] == pytest.approx(0.88)
    for channel in CHANNELS:
        meter = report["meters"][channel]
        assert meter["flow_m3_h"] * 1000 == pytest.approx(10), f"C11: {channel} m³/h to L/h"
        assert meter["session_volume_m3"] * 1000 == pytest.approx(plant.delivered[channel], abs=1e-6)
    assert report["mode_review"]["mode"] == mode
    assert report["mode_review"]["effective_flow_targets_l_per_h"] == pytest.approx(dict.fromkeys(CHANNELS, 10.0))
    assert report["mode_review"]["dual_ec"]["coherent"], "C13: dual EC evidence"
    assert report["mode_review"]["dual_ph"]["inlet"] == 7.0
    assert report["mode_review"]["dual_ph"]["outlet"] == 6.0
    # Another panel cannot take ownership; its independent stop must work.
    contender = _request(api_client, payload, "wired", "claim", "other", 3, 2)
    assert plc.receive(contender, clock[0], "other") == "rejected"
    stop = _request(api_client, payload, "local", "stop", "other", 4, 0)
    assert plc.receive(stop, clock[0], "other") == "accepted"
    assert plc.latched and not plc.active and not any(plc.outputs.values()), "C14: independent stop"
    previous_mass = dict(plant.delivered_grams)
    stopped_flow = plant.advance(clock[0], 0.25)
    assert all(stopped_flow[channel] == 0 for channel in CHANNELS)
    assert plant.delivered_grams == previous_mass
    plc.restart()
    assert plc.latched and not any(plc.outputs.values()), "C14: unexpected restart"


def test_water_analysis_and_selected_crop_reaches_real_solver_and_stock_plan(api_client):
    # Existing recorded water sample 21666 (pH 6, EC 0.48 dS/m), Yara pepper
    # profile. Excess S and B are reported, not silently treated as a valid dose.
    profile = api_client.get("/nutrient-solutions/" + PROFILE)
    assert profile.status_code == 200, profile.text
    targets = profile.json()["targets_mg_per_l"]
    assert targets["N_total"] == 131 and targets["K"] == 156
    solved = _post(
        api_client,
        "/solve",
        {
            "liters": 1000,
            "targets": targets,
            "water_profile": {"mg_per_l": WATER, "osmosis_percent": 0},
            "fertilizers_allowed": FERTILIZERS
            + ["MnSO₄·H₂O", "ZnSO₄·7H₂O", "CuSO₄·5H₂O", "H₃BO₃", "Yara Tera KRISTA MAP"],
            "solver_config": {"balanced_nutrients": True},
        },
        "C1 water and crop solver",
    )
    rows = solved["nutrient_diagnostics"]["elements"]
    assert rows["S"]["water_excess_mg_per_l"] == pytest.approx(9.72409, abs=0.001)
    assert rows["B"]["water_excess_mg_per_l"] == pytest.approx(0.492)
    recipe = {"liters": 1000, "water_mg_l": WATER, "fertilizers": solved["fertilizers"]}
    plan = _post(
        api_client,
        "/stock-solutions/plan",
        {
            "recipe": recipe,
            "settings": {
                "mode": "multi",
                "tanks": {channel: {"liters": 10, "factor": 100} for channel in CHANNELS},
                "final_flow_l_per_h": 1000,
            },
            "suggest_assignments": True,
        },
        "C1-C3 crop preparation",
    )
    assert plan["complete"], plan["findings"]
    assert len(plan["settings"]["tanks"]) == 12
    assert plan["delivery"]["carrier_water_liters"] + plan["delivery"]["stock_injected_liters"] == pytest.approx(1000)
    # This recorded sample has known nutrient excess; no simulated apply request
    # is issued from it. Positive mechanical tests use a separate declared fixture.


@pytest.mark.parametrize(
    "fault",
    [
        "missing_packet",
        "reordered_packet",
        "tampered_packet",
        "expired",
        "sensor",
        "pressure",
        "low_level",
        "disconnect",
    ],
)
def test_virtual_plant_detects_fault_without_motor_restart(api_client, monkeypatch, fault):
    payload, _ = _plant_payload(api_client, "proportional")
    monkeypatch.setattr("horticalc.injection_session.time", SimpleNamespace(time=lambda: 101.0))
    claim = _request(api_client, payload, "ble", "claim", "owner", 1, 0)
    plc = _PLC(claim)
    plant = _VirtualPlant(plc, 880)
    _send_ble(api_client, payload, plc, claim, 101)
    apply = _request(api_client, payload, "ble", "apply_recipe", "owner", 2, 1)
    if fault.endswith("packet") or fault == "expired":
        transfer = _post(
            api_client,
            "/stock-solutions/gateway/simulation-request",
            {"profile": payload["session_preview"]["profile"], "reference": apply},
            "C10 fault transfer",
        )
        packets = simulation_request_packets(bytes.fromhex(transfer["envelope_hex"]), apply["fingerprint"])
        if fault == "expired":
            _, result = plc.receive_packets(packets, apply["expires_at_s"], "owner")
            assert result == "rejected"
        else:
            if fault == "missing_packet":
                packets.pop()
            elif fault == "reordered_packet":
                packets[0], packets[1] = packets[1], packets[0]
            else:
                packets[-1] = packets[-1][:-1] + b"!"
            with pytest.raises(ValueError):
                plc.receive_packets(packets, 101, "owner")
        assert not plc.active and not any(plc.outputs.values()), f"C10: {fault} started a motor"
    else:
        _send_ble(api_client, payload, plc, apply, 101)
        assert plc.active
        faults = {
            "sensor": {"sensor_valid": False},
            "pressure": {"pressure": 4.0},
            "low_level": {"level": 0.0},
            "disconnect": {"communication_ok": False},
        }
        flow = plant.advance(101.25, 0.25, **faults[fault])
        assert plc.latched and not plc.active, f"C14: {fault} did not latch"
        assert not any(flow[channel] for channel in CHANNELS)
    plc.restart()
    assert not plc.active and plc.latched and not any(plc.outputs.values())


def test_independent_counter_trip_preserves_other_channel_and_mass():
    plc = _PLC({"plc_id": "virtual", "profile_fingerprint": "test", "session_id": "interval"})
    plant = _VirtualPlant(plc, 880)
    plant.load_stock(dict.fromkeys(CHANNELS, 3.0))
    plc.outputs = {"A": 5.0, "B": 5.0}
    plc.active = True
    plc.lease_until = 2.0
    plc.session_limits = {"A": 0.0005, "B": 0.002}
    first = plant.advance(0.5, 0.5)
    assert plc.outputs == {"A": 0.0, "B": 5.0}
    assert plant.readings(0.5, first)["A"]["raw"] == 0
    assert plant.delivered["A"] == pytest.approx(0.0005)
    plant.advance(1.0, 0.5)
    assert not plc.active
    assert plant.delivered["A"] == pytest.approx(0.0005)
    assert plant.delivered["B"] == pytest.approx(0.002)
    assert plant.outlet_liters == pytest.approx(880 / 3600 + 0.0025)
    for key in ("A", "B"):
        assert plant.delivered_grams[key] == pytest.approx(3 * plc.session_limits[key])
        assert plant.remaining_grams[key] + plant.delivered_grams[key] == pytest.approx(150)


def test_closed_mixer_dosing_then_carrier_flush():
    # Known dilute NaHCO3 carrier, KCl stock and a separate HCl equivalent.
    # The counterion inventory determines pH by electroneutrality.
    streams = {
        "main": {"Na+": 0.001, "CO3-2": 0.001},
        "A": {"K+": 0.01, "Cl-": 0.01, "CO3-2": 0.0},
        "B": {"Cl-": 0.001, "CO3-2": 0.0},
    }
    mixer = VirtualMixer(0.01, streams)
    plc = _PLC({"plc_id": "virtual", "profile_fingerprint": "test", "session_id": "flush"})
    plant = _VirtualPlant(plc, 72, mixer=mixer)
    initial = mixer.estimate()
    plc.outputs = {"A": 18.0, "B": 18.0}
    plc.active = True
    plc.lease_until = 1.0
    plc.session_limits = {"A": 0.005, "B": 0.005}
    plant.advance(0.5, 0.5)
    assert not plc.active
    mixed = mixer.estimate()
    assert mixed["measured"] is False
    assert mixed["ph"] < initial["ph"]
    assert mixed["ec_estimate_mS_cm"] > initial["ec_estimate_mS_cm"]
    assert mixer.inventory["K+"] == pytest.approx(0.01 * 0.0025 * (1 - math.exp(-2)))
    for tick in range(2, 14):
        plant.advance(tick / 2, 0.5)
    flushed = mixer.estimate()
    assert mixed["ph"] < flushed["ph"]
    assert flushed["ec_estimate_mS_cm"] == pytest.approx(initial["ec_estimate_mS_cm"], rel=0.001)
    assert mixer.throughput == pytest.approx(plant.outlet_liters)
    for name, remaining in mixer.inventory.items():
        assert remaining + mixer.discharged[name] == pytest.approx(mixer.initial[name] + mixer.introduced[name])
    assert mixer.introduced["K+"] == pytest.approx(plant.delivered["A"] * 0.01)
    assert mixer.introduced["Cl-"] == pytest.approx(plant.delivered["A"] * 0.01 + plant.delivered["B"] * 0.001)


def test_virtual_mixer_rejects_unknown_carbon_and_missing_stock():
    with pytest.raises(ValueError, match="carbon"):
        VirtualMixer(1, {"main": {}})
    mixer = VirtualMixer(1, {"main": {"CO3-2": 0.0}})
    with pytest.raises(ValueError, match="inventory"):
        mixer.advance({"main": 1, "A": 0.01})
    assert mixer.throughput == 0


def _sample_plant(session, key, plant, now, flows):
    frame = session["gateway_frame"]
    frame["sequence"] += 1
    frame["samples"] = plant.readings(now, flows)
    for reading in frame["process"].values():
        reading["sampled_at_s"] = now
    frame["process"]["level"]["value"] = min(plant.tanks.values())
    session["gateway_proof"] = _sign_gateway_frame(key, frame)
    session["evaluated_at_s"] = now


def test_short_fixed_irrigation_from_solver_to_counter_stop(api_client, monkeypatch):
    payload, key = _plant_payload(api_client, "fixed_session")
    session = payload["session_preview"]
    clock = [101.0]
    monkeypatch.setattr("horticalc.injection_session.time", SimpleNamespace(time=lambda: clock[0]))
    # Scale the actual solution to 125 mL so the entire cycle fits one lease.
    # Stock concentration, pump curves and carrier ratio are unchanged.
    recipe = payload["recipe"]
    scale = 0.125 / recipe["liters"]
    recipe["liters"] = 0.125
    for item in recipe["fertilizers"]:
        item["grams"] *= scale
    doses = {item["name"]: item["grams"] for item in recipe["fertilizers"]}
    claim = _request(api_client, payload, "ble", "claim", "owner", 1, 0)
    plc = _PLC(claim)
    plant = _VirtualPlant(plc, 880)
    plant.load_stock({k: doses[name] / 0.00125 for k, name in zip(CHANNELS, MATERIALS, strict=True)})
    _send_ble(api_client, payload, plc, claim, clock[0])
    request = _request(api_client, payload, "ble", "apply_recipe", "owner", 2, 1)
    _send_ble(api_client, payload, plc, request, clock[0])
    assert plc.session_limits == pytest.approx(dict.fromkeys(CHANNELS, 0.00125))
    clock[0] += 0.2
    plant.advance(clock[0], 0.2)
    assert plc.active
    clock[0] += 0.25
    flow = plant.advance(clock[0], 0.25)
    assert plant.outlet_liters == pytest.approx(0.125)
    assert plant.delivered["main"] == pytest.approx(0.11)
    for channel, name in zip(CHANNELS, MATERIALS, strict=True):
        assert plant.delivered_grams[channel] == pytest.approx(doses[name], rel=1e-9, abs=1e-14)
    # Observe after the local trip. No further recipe request or host stop is issued.
    clock[0] += 0.1
    flow = plant.advance(clock[0], 0.1)
    assert not plc.active and not any(plc.outputs.values())
    _sample_plant(session, key, plant, clock[0], flow)
    report = _post(api_client, "/stock-solutions/plan", payload, "C12.5 final counters")["session_preview"]
    assert report["stop_required"]
    assert "session_water_target_reached" in report["stop_reasons"]
    assert not report["automatic_restart_allowed"]
    assert all(plant.delivered[k] == pytest.approx(0.00125) for k in CHANNELS)
    assert plc.receive(request, clock[0], "owner") == "rejected"


def test_proportional_replan_follows_changed_carrier_through_ble(api_client, monkeypatch):
    payload, key = _plant_payload(api_client, "proportional")
    session = payload["session_preview"]
    clock = [101.0]
    monkeypatch.setattr("horticalc.injection_session.time", SimpleNamespace(time=lambda: clock[0]))
    claim = _request(api_client, payload, "ble", "claim", "owner", 1, 0)
    plc = _PLC(claim)
    plant = _VirtualPlant(plc, 880)
    _send_ble(api_client, payload, plc, claim, clock[0])
    first = _request(api_client, payload, "ble", "apply_recipe", "owner", 2, 1)
    _send_ble(api_client, payload, plc, first, clock[0])
    clock[0] += 0.25
    flow = plant.advance(clock[0], 0.25)
    plant.carrier_l_per_h = 440
    flow["main"] = plant.carrier_l_per_h
    _sample_plant(session, key, plant, clock[0], flow)
    second = _request(api_client, payload, "ble", "apply_recipe", "owner", 3, 2)
    _send_ble(api_client, payload, plc, second, clock[0])
    assert plc.outputs == pytest.approx(dict.fromkeys(CHANNELS, 2.5))
    clock[0] += 0.25
    flow = plant.advance(clock[0], 0.25)
    for channel in CHANNELS:
        assert flow[channel] == pytest.approx(5.0)
        assert plant.delivered[channel] / plant.delivered["main"] == pytest.approx(10 / 880)


@pytest.mark.parametrize("mode", ["target_ec", "hybrid"])
def test_mixed_solution_feedback_changes_both_virtual_motors(api_client, monkeypatch, mode):
    """Feed modeled outlet EC through signed observations, then check independent motion.

    Dilute neutral salts at 25 C. The small chamber initially holds ion-free
    water. Conductivity is incomplete for H+/OH- in the existing EC model.
    Their omission is allowed only in this near-neutral synthetic fixture.
    """
    payload, key = _payload(api_client)
    clock = [101.0]
    monkeypatch.setattr("horticalc.injection_session.time", SimpleNamespace(time=lambda: clock[0]))
    payload["recipe"].update(
        osmosis_percent=100,
        water_mg_l={},
        fertilizers=[{"name": "KNO₃", "grams": 10.1103}, {"name": "KCl", "grams": 7.4551}],
    )
    payload["settings"]["assignments"] = {"KNO₃": "A", "KCl": "B"}
    session = payload.pop("session_preview")
    final = _post(api_client, "/stock-solutions/plan", payload, "binary salt preparation")["final_solution"]
    target = final["ec"]["ec_mS_per_cm"]["25.0"]
    payload["session_preview"] = session
    profile = session["profile"]
    binding = profile["ble_binding"]
    binding["process_sensors"] = ["ec_inlet", "ec"]
    binding["simulation_request_uuid"] = "77777777-1234-1234-1234-123456789abc"
    binding["frame_characteristic_uuids"] = [f"{index:08x}-1234-1234-1234-123456789abc" for index in range(1, 13)]
    for meter in profile["flowmeters"].values():
        meter["pulses_per_liter"] = PULSES_PER_LITER
    descriptor = _post(api_client, "/stock-solutions/equipment-profile/validate", profile, "EC profile")
    frame = session["gateway_frame"]
    for obj in (session, frame, session["gateway_previous"]):
        obj["profile_fingerprint"] = descriptor["fingerprint"]
    frame["simulation_request_capability"] = {
        "protocol": "agrinest-simulation-request-v1",
        "characteristic_uuid": binding["simulation_request_uuid"],
    }
    session["max_channel_skew_s"] = 0.1
    session["counter_baselines"] = {k: {"epoch": "virtual-plant", "count": 0} for k in ("main", "A", "B")}
    session["previous_counters"] = deepcopy(session["counter_baselines"])
    session["mode_settings"] = {"mode": "proportional"}
    session["gateway_previous"]["process_times"] = {"ec": 99, "ec_inlet": 99}
    mixer = VirtualMixer(
        0.04,
        {
            "main": {"CO3-2": 0.0},
            "A": {"K+": 0.01, "NO3-": 0.01, "CO3-2": 0.0},
            "B": {"K+": 0.01, "Cl-": 0.01, "CO3-2": 0.0},
        },
    )

    def observe(readings, outlet):
        now = clock[0]
        frame["sequence"] += 1
        frame["samples"] = readings
        frame["process"] = {
            name: {"value": value, "sampled_at_s": now, "unit": "mS/cm", "quality": "good", "temperature_basis_c": 25}
            for name, value in (("ec_inlet", 0.0), ("ec", outlet))
        }
        session["evaluated_at_s"] = now
        session["gateway_proof"] = _sign_gateway_frame(key, frame)

    observe(
        {
            k: {
                "raw": raw,
                "raw_unit": "register",
                "quality": "good",
                "sampled_at_s": clock[0],
                "counter": dict(session["counter_baselines"][k]),
            }
            for k, raw in (("main", 0.98), ("A", 0.0), ("B", 0.0))
        },
        0.0,
    )
    claim = _request(api_client, payload, "ble", "claim", "owner", 1, 0)
    plc = _PLC(claim)
    plant = _VirtualPlant(plc, 980, mixer=mixer)
    plant.stock_g_per_l.update(A=1.01103, B=0.74551)
    plant.remaining_grams.update(A=50 * 1.01103, B=50 * 0.74551)
    _send_ble(api_client, payload, plc, claim, clock[0])
    initial = _request(api_client, payload, "ble", "apply_recipe", "owner", 2, 1)
    _send_ble(api_client, payload, plc, initial, clock[0])
    clock[0] += 0.2
    flow = plant.advance(clock[0], 0.2)
    estimate = mixer.estimate()
    assert 6.9 < estimate["ph"] < 7.1
    assert set(estimate["coverage"]["ignored_ions"]) <= {"H+", "OH-"}
    before = estimate["ec_estimate_mS_cm"]
    assert 0 < before < target
    observe(plant.readings(clock[0], {k: flow[k] for k in ("main", "A", "B")}), before)
    session["mode_settings"] = {
        "mode": mode,
        "require_dual_ec": True,
        "ec_tolerance_mS_cm": target / 100,
        "ec_inlet_limit": {"minimum": 0, "maximum": 1},
        "ec_outlet_limit": {"minimum": 0, "maximum": 1},
        "ec_adjustment": {
            "sensitivity_mS_cm_per_multiplier": target,
            "minimum_multiplier": 0.9,
            "maximum_multiplier": 1.1,
            "maximum_step": 0.05,
            "maximum_rate_per_s": 0.25,
            "mixing_delay_s": 0.1,
            "previous_multiplier": 1,
            "last_change_at_s": 101,
        },
    }
    if mode == "target_ec":
        session["mode_settings"]["ec_target_mS_cm"] = target
    revised = _request(api_client, payload, "ble", "apply_recipe", "owner", 3, 2)
    _send_ble(api_client, payload, plc, revised, clock[0])
    assert plc.outputs == pytest.approx({"A": 5.25, "B": 5.25})
    clock[0] += 0.2
    flow = plant.advance(clock[0], 0.2)
    assert flow["A"] == pytest.approx(10.5)
    assert flow["B"] == pytest.approx(10.5)
    assert abs(mixer.estimate()["ec_estimate_mS_cm"] - target) < abs(before - target)
    assert plant.delivered_grams["A"] / plant.delivered_grams["B"] == pytest.approx(10.1103 / 7.4551)


def test_virtual_mixer_transactionally_rejects_numeric_overflow():
    with pytest.raises(ValueError, match="initial analytical inventory"):
        VirtualMixer(1e308, {"main": {"Na+": 2, "CO3-2": 0.0}})
    mixer = VirtualMixer(1, {"main": {"Na+": 1, "CO3-2": 0.0}, "A": {"Na+": 1e308, "CO3-2": 0.0}})
    before = (dict(mixer.inventory), dict(mixer.introduced), dict(mixer.discharged), mixer.throughput)
    with pytest.raises(ValueError, match="total flow volume"):
        mixer.advance({"main": 1e308, "A": 1e308})
    assert (mixer.inventory, mixer.introduced, mixer.discharged, mixer.throughput) == before
    with pytest.raises(ValueError, match="virtual mixing inventory"):
        mixer.advance({"A": 2})
    assert (mixer.inventory, mixer.introduced, mixer.discharged, mixer.throughput) == before
    mixer.advance({"main": 0.1})
    assert mixer.throughput == pytest.approx(0.1)
    for name in mixer.inventory:
        assert mixer.inventory[name] + mixer.discharged[name] == pytest.approx(
            mixer.initial[name] + mixer.introduced[name]
        )


def test_virtual_mixer_dynamic_ec_ph_and_mass_are_step_size_independent():
    streams = {
        "main": {"Na+": 0.001, "CO3-2": 0.001},
        "A": {"K+": 0.002, "Cl-": 0.002, "CO3-2": 0.0},
    }
    one_step = VirtualMixer(5, streams)
    ten_steps = VirtualMixer(5, streams)
    one_step.advance({"main": 1.0, "A": 0.1})
    for _ in range(10):
        ten_steps.advance({"main": 0.1, "A": 0.01})
    for key in one_step.inventory:
        assert ten_steps.inventory[key] == pytest.approx(one_step.inventory[key], rel=1e-10, abs=1e-14)
        for plant in (one_step, ten_steps):
            assert plant.inventory[key] + plant.discharged[key] == pytest.approx(
                plant.initial[key] + plant.introduced[key], rel=1e-10, abs=1e-14
            )
    first = one_step.estimate()
    second = ten_steps.estimate()
    assert first["measured"] is False
    assert 0 <= first["ph"] <= 14
    assert math.isfinite(first["ec_estimate_mS_cm"])
    assert first["ec_estimate_mS_cm"] == pytest.approx(second["ec_estimate_mS_cm"], rel=1e-9)
    assert first["ph"] == pytest.approx(second["ph"], rel=1e-9)
