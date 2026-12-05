"""P0 proof using the existing packaged launcher, HTTP API and persistent user data.

No alternate calculation engine. Headless package proof, not a native GUI or mobile test.
"""

from __future__ import annotations

import argparse
import hashlib
import http.cookiejar
import json
import math
import os
import platform
import socket
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from contextlib import contextmanager
from pathlib import Path

PROFILE = "AGR001_Yara2026_p53_Base"
WATER = {
    "Ca": 30.0,
    "Mg": 14.4,
    "Na": 57.5,
    "Cl": 46.2,
    "CO3": 0.0,
    "HCO3": 73.2,
    "SO4": 125.0,
    "NO3": 3.9 * 62.0049 / 14.0067,
    "P": 0.01,
    "K": 2.3,
    "Fe": 0.012,
    "Zn": 0.017,
    "Cu": 0.003,
    "B": 0.60,
    "NH4": "Trace",
    "Mn": "<0.01",
}
NAMES = [
    "Yara Tera CALCINIT",
    "Kaliumnitrat Multi-K RECI 13,5 - 0 - 46,5",
    "Haifa Monokaliumphosphat MKP",
    "Haifa MAG Magnesiumnitrat 11-0-0+16MgO",
    "K+S EPSO Top Bittersalz 16-39",
    "Haifa SOP Bio Kaliumsulfat wasserlöslich 0-0-52",
    "Biolchim Eisenchelat Fe EDTA 13%",
    "MnSO₄·H₂O",
    "ZnSO₄·7H₂O",
    "CuSO₄·5H₂O",
    "H₃BO₃",
    "Yara Tera KRISTA MAP",
]
CONFIG = {"balanced_nutrients": True}


class LocalClient:
    def __init__(self, base, token):
        self.base = base
        self.opener = urllib.request.build_opener(
            urllib.request.ProxyHandler({}), urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar())
        )
        with self.opener.open(base + "/?session=" + urllib.parse.quote(token), timeout=15) as response:
            if response.status != 200:
                raise RuntimeError("Unable to initialize the desktop session")

    def request(self, path, payload=None):
        data = json.dumps(payload).encode() if payload is not None else None
        request = urllib.request.Request(self.base + path, data=data, headers={"Content-Type": "application/json"})
        with self.opener.open(request, timeout=60) as response:
            return json.load(response)


@contextmanager
def launch(binary):
    root = binary.parent
    env = {**os.environ, "HORTICALC_NO_GUI": "1"}
    env.pop("HORTICALC_TEST_DISABLE_SOLVER_HISTORY", None)
    env.pop("HORTICALC_SESSION_TOKEN", None)
    start = time.monotonic()
    process = subprocess.Popen([str(binary)], cwd=root, env=env)
    try:
        lock = root / "user" / "horticalc.lock.json"
        while time.monotonic() - start < 90:
            if process.poll() is not None:
                raise RuntimeError(f"Launcher exited: {process.returncode}")
            try:
                state = json.loads(lock.read_text(encoding="utf-8"))
                base = f"http://127.0.0.1:{state['port']}"
                client = LocalClient(base, state["activation_token"])
            except (OSError, ValueError, KeyError):
                time.sleep(0.25)
                continue
            break
        else:
            raise RuntimeError("Packaged application did not become ready")
        yield client, time.monotonic() - start
    finally:
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=15)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=10)


def compare_values(before, after):
    assert set(before) == set(after)
    for key, value in before.items():
        assert math.isclose(value, after[key], rel_tol=1e-8, abs_tol=1e-8), key


def solve(client, targets, water):
    result = client.request(
        "/solve",
        {
            "liters": 1000,
            "targets": targets,
            "water_profile": {"mg_per_l": water, "osmosis_percent": 0},
            "fertilizers_allowed": NAMES,
            "solver_config": CONFIG,
        },
    )
    diagnostics = result["nutrient_diagnostics"]
    assert math.isclose(diagnostics["elements"]["S"]["water_excess_mg_per_l"], 9.7240944967136, abs_tol=1e-8)
    assert math.isclose(diagnostics["elements"]["B"]["water_excess_mg_per_l"], 0.492, abs_tol=1e-8)
    assert diagnostics["elements"]["N_NH4"]["water_mg_per_l"] is None
    assert diagnostics["elements"]["Mn"]["water_mg_per_l"] is None
    assert diagnostics["feasibility"]["application_status"] == "draft_only"
    assert result["fertilizers"]
    return result


def calculate(client, recipe, water):
    result = client.request(
        "/calculate",
        {"liters": recipe["liters"], "fertilizers": recipe["fertilizers"], "water_mg_l": water, "osmosis_percent": 0},
    )
    assert result["contribution_balance"]["balanced"]
    return result


def probe_wired_package(client):
    profile = {
        "profile_id": "p0-wired",
        "name": "P0 wired diagnostic",
        "revision": 1,
        "transport": "modbus_tcp",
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
    with socket.socket() as server:
        server.bind(("127.0.0.1", 0))
        server.listen()
        server.settimeout(3)
        requests = []

        def peer():
            with server.accept()[0] as connection:
                connection.settimeout(2)
                request = connection.makefile("rb").read(12)
                requests.append(request)
                connection.sendall(request[:4] + bytes.fromhex("0005070302002a"))

        worker = threading.Thread(target=peer, daemon=True)
        worker.start()
        try:
            result = client.request(
                "/stock-solutions/modbus/connection-probe",
                {
                    "schema_version": 1,
                    "profile": profile,
                    "tcp": {"host": "127.0.0.1", "port": server.getsockname()[1], "unit_id": 7, "timeout_s": 1},
                },
            )
            assert result["hardware_command"] is False
            assert result["sensor_quality_verified"] is False
            assert result["meters"]["main"]["raw"] == 42
            assert math.isclose(result["meters"]["main"]["flow_m3_h"], 4.2)
            assert requests[0][4:] == bytes.fromhex("00000006070300050001")[2:]
        finally:
            worker.join(timeout=4)
        assert not worker.is_alive()
    serial_driver_error_verified = False
    if platform.system() == "Windows":
        profile["transport"] = "modbus_rtu"
        # CI has no attached RS485. Exercise the packaged Win32 driver failure path.
        try:
            client.request(
                "/stock-solutions/modbus/connection-probe",
                {
                    "schema_version": 1,
                    "profile": profile,
                    "rtu": {
                        "device": "COM9999",
                        "baud_rate": 9600,
                        "parity": "none",
                        "stop_bits": 1,
                        "unit_id": 7,
                        "timeout_s": 1,
                    },
                },
            )
        except urllib.error.HTTPError as error:
            assert error.code == 400
            detail = json.load(error)["detail"]
            assert "COM9999" in detail and "could not open port" in detail.lower(), detail
            serial_driver_error_verified = True
        else:
            raise AssertionError("Unexpected attached serial device on CI runner")
    return {
        "read_register": 42,
        "hardware_command": False,
        "native_windows_serial_open_failure_verified": serial_driver_error_verified,
        "physical_serial_verified": False,
    }


def probe_signed_gateway(client):
    fixture = json.loads(Path(__file__).with_name("c10_signed_fixture.json").read_text(encoding="utf-8"))
    report = client.request("/stock-solutions/gateway/review", fixture)
    assert report["accepted"] and report["device_authentication_verified"], report
    assert not report["hardware_command"] and not report["live_measurement"]
    fixture["frame"]["samples"]["main"]["raw"] = 43
    rejected = client.request("/stock-solutions/gateway/review", fixture)
    assert not rejected["accepted"] and "gateway_signature_invalid" in rejected["reasons"], rejected
    return {"core_signature_verified": True, "tamper_rejected": True}


def probe_direct_session_safety(client):
    """Actual packaged HTTP/core path, including cold restart; no hardware commands."""
    point = {"min_flow_l_per_h": 0, "max_flow_l_per_h": 1000, "calibrated_pressure_bar": 2}
    meter = {
        "raw_unit": "register",
        "raw_low": 0,
        "raw_high": 10,
        "flow_low_m3_h": 0,
        "flow_high_m3_h": 10,
        "pulses_per_liter": 10,
    }
    profile = {
        "profile_id": "c15-direct-runtime",
        "revision": 1,
        "name": "Direct runtime acceptance",
        "transport": "manual",
        "pumps": {"direct": point},
        "flowmeters": {"main": meter, "direct": meter},
    }
    descriptor = client.request("/stock-solutions/equipment-profile/validate", profile)
    channels = ("main", "direct")
    session = {
        "session_id": "c15-direct-runtime",
        "evaluated_at_s": 101,
        "max_sample_age_s": 2,
        "minimum_main_flow_m3_h": 0.01,
        "tolerance_percent": 5,
        "main_flow_basis": "final",
        "communication_ok": True,
        "previous_stop_latched": False,
        "profile": profile,
        "profile_fingerprint": descriptor["fingerprint"],
        "pumps": {"direct": {**point, "operating_pressure_bar": 2, "available_liters": 1000}},
        "samples": {
            name: {
                "sampled_at_s": 100,
                "quality": "good",
                "raw_unit": "register",
                "raw": 0.5,
                "counter": {"epoch": "direct", "count": 2000},
            }
            for name in channels
        },
        "counter_baselines": {name: {"epoch": "direct", "count": 1000} for name in channels},
        "previous_counters": {name: {"epoch": "direct", "count": 1000} for name in channels},
        "mode_settings": {"mode": "fixed_session"},
    }
    payload = {
        "recipe": {
            "liters": 1000,
            "water_mg_l": {},
            "osmosis_percent": 100,
            "fertilizers": [{"name": "KNO₃", "grams": 10}],
        },
        "settings": {"mode": "direct"},
        "session_preview": session,
    }
    initial = client.request("/stock-solutions/plan", payload)
    report = initial["session_preview"]
    assert not report["stop_required"], report["stop_reasons"]
    assert math.isclose(report["mode_review"]["fixed_session_budget"]["water_remaining_liters"], 900)
    assert math.isclose(report["mode_review"]["effective_flow_targets_l_per_h"]["direct"], 500)
    session["samples"]["direct"]["counter"]["count"] = 11000
    stopped = client.request("/stock-solutions/plan", payload)
    report = stopped["session_preview"]
    assert "direct_session_counter_mismatch" in report["stop_reasons"]
    assert report["stop_required"] and report["targets"] is None
    assert report["mode_review"]["pump_setpoints"] == {}
    assert report["hardware_command"] is False
    assert report["safety_review"]["hardware_stop_verified"] is False
    assert report["automatic_restart_allowed"] is False
    compare_values(initial["final_solution"]["elements_mg_per_l"], stopped["final_solution"]["elements_mg_per_l"])
    return {"direct_fixed_budget": True, "counter_mismatch_blocked": True, "hardware_command": False}


def run(binary, mode):
    prefix = "p0_" + mode
    water_name, recipe_name = prefix + "_water", prefix + "_draft"
    with launch(binary) as (client, start):
        version = client.request("/health")["version"]
        wired = probe_wired_package(client)
        ble = probe_signed_gateway(client)
        session_safety = probe_direct_session_safety(client)
        targets = client.request("/nutrient-solutions/" + PROFILE)["targets_mg_per_l"]
        assert targets["N_total"] == 131 and targets["K"] == 156
        client.request("/water-profiles", {"name": water_name, "mg_per_l": WATER, "osmosis_percent": 0})
        water = client.request("/water-profiles/" + water_name)["mg_per_l"]
        assert water == WATER
        result = solve(client, targets, water)
        entries = client.request("/solver-history")["entries"]
        assert entries
        entry_id = entries[0]["id"]
        detail = client.request("/solver-history/" + entry_id)
        assert detail["fingerprint"] and detail["setup"]["water_profile"]["mg_per_l"] == WATER
        assert detail["result"]["nutrient_diagnostics"]["feasibility"]["application_status"] == "draft_only"
        # Test storage of an analytical draft, not acceptance for irrigation.
        recipe = {
            "name": recipe_name,
            "liters": 1000,
            "fertilizers": result["fertilizers"],
            "water_profile": water_name,
            "fertilizers_allowed": NAMES,
            "solver_config": CONFIG,
        }
        client.request("/recipes", recipe)
        calculated = calculate(client, recipe, water)
        compare_values(result["achieved_elements_mg_per_l"], calculated["elements_mg_per_l"])
    with launch(binary) as (client, restart):
        assert client.request("/health")["version"] == version
        assert probe_signed_gateway(client) == ble
        assert probe_direct_session_safety(client) == session_safety
        reopened = client.request("/recipes/" + recipe_name)
        assert reopened["fertilizers"] == recipe["fertilizers"]
        assert reopened["water_profile"] == water_name
        assert reopened["solver_config"] == CONFIG
        saved_water = client.request("/water-profiles/" + water_name)["mg_per_l"]
        assert saved_water == WATER
        restored = client.request("/solver-history/" + entry_id)
        assert restored["fingerprint"] == detail["fingerprint"]
        again = solve(client, targets, saved_water)
        compare_values(result["achieved_elements_mg_per_l"], again["achieved_elements_mg_per_l"])
        compare_values(calculated["elements_mg_per_l"], calculate(client, reopened, saved_water)["elements_mg_per_l"])
    return {
        "mode": mode,
        "platform": platform.platform(),
        "engine_version": version,
        "bank_sha256": hashlib.sha256((binary.parent / "data/fertilizers.csv").read_bytes()).hexdigest(),
        "cold_start_seconds": start,
        "restart_seconds": restart,
        "targets": targets,
        "elements": calculated["elements_mg_per_l"],
        "fertilizers": result["fertilizers"],
        "application_status": "draft_only",
        "reopened": True,
        "wired_diagnostics": wired,
        "ble": ble,
        "session_safety": session_safety,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, required=True)
    parser.add_argument("--mode", choices=["connected", "isolated"], required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--reference", type=Path)
    args = parser.parse_args()
    binary = args.binary.resolve()
    assert binary.is_file(), binary
    if args.mode == "isolated" and platform.system() == "Linux":
        assert {name for _, name in socket.if_nameindex()} == {"lo"}, "Not isolated in a loopback-only namespace"
    report = run(binary, args.mode)
    if args.reference:
        previous = json.loads(args.reference.read_text(encoding="utf-8"))
        for key in ("engine_version", "bank_sha256", "targets", "application_status", "session_safety"):
            assert report[key] == previous[key], key
        compare_values(report["elements"], previous["elements"])
        compare_values(
            {row["name"]: row["grams"] for row in report["fertilizers"]},
            {row["name"]: row["grams"] for row in previous["fertilizers"]},
        )
        report["parity"] = True
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print("P0_LOCAL_PACKAGE", json.dumps(report, ensure_ascii=True), flush=True)


if __name__ == "__main__":
    main()
