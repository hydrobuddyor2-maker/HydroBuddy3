import pytest


def profile():
    point = {"min_flow_l_per_h": 5, "max_flow_l_per_h": 100, "calibrated_pressure_bar": 2}
    return {
        "profile_id": "greenhouse-a",
        "revision": 1,
        "name": "Greenhouse A",
        "transport": "manual",
        "pumps": {"A": point, "B": point},
        "flowmeters": {
            "main": {
                "raw_unit": "mA",
                "raw_low": 4,
                "raw_high": 20,
                "flow_low_m3_h": 0,
                "flow_high_m3_h": 10,
                "pulses_per_liter": 10,
            }
        },
        "simultaneous_max_flow_l_per_h": 120,
    }


def test_equipment_profile_and_draft_binding(api_client):
    from horticalc.solver_history import snapshot_fingerprint

    equipment = profile()
    validated = api_client.post("/stock-solutions/equipment-profile/validate", json=equipment)
    assert validated.status_code == 200, validated.text
    descriptor = validated.json()
    assert descriptor["fingerprint"] == snapshot_fingerprint(descriptor["profile"])
    assert not descriptor["hardware_command"]
    point = {**equipment["pumps"]["A"], "operating_pressure_bar": 2, "available_liters": 50}
    payload = {
        "recipe": {"liters": 1000, "fertilizers": [{"name": "KNO₃", "grams": 10}, {"name": "KH₂PO₄", "grams": 10}]},
        "settings": {
            "mode": "ab",
            "tanks": {"A": {"liters": 1000, "factor": 100}, "B": {"liters": 1000, "factor": 200}},
            "assignments": {"KNO₃": "A", "KH₂PO₄": "B"},
        },
        "injection": {
            "flow_basis": "final",
            "flow_l_per_h": 8000,
            "pumps": {"A": point, "B": point.copy()},
            "equipment_profile": equipment,
        },
    }
    response = api_client.post("/stock-solutions/plan", json=payload)
    assert response.status_code == 200, response.text
    draft = response.json()["injection_plan"]["controller_draft"]
    assert draft["status"] == "calculated_draft"
    assert draft["equipment_profile"] == descriptor
    assert draft["simultaneous_capacity"]["max_final_flow_l_per_h"] == pytest.approx(8000)
    assert not draft["hardware_command"]
    equipment["revision"] = 2
    revised = api_client.post("/stock-solutions/plan", json=payload).json()["injection_plan"]["controller_draft"]
    assert revised["preparation_fingerprint"] == draft["preparation_fingerprint"]
    assert revised["draft_fingerprint"] != draft["draft_fingerprint"]
    payload["injection"]["pumps"]["B"]["max_flow_l_per_h"] = 99
    assert api_client.post("/stock-solutions/plan", json=payload).status_code == 400
    payload["injection"]["pumps"]["B"]["max_flow_l_per_h"] = 100
    payload["injection"]["simultaneous_max_flow_l_per_h"] = 121
    assert api_client.post("/stock-solutions/plan", json=payload).status_code == 400


@pytest.mark.parametrize("raw,expected", [(4, 0), (12, 5), (20, 10)])
def test_flowmeter_declared_calibration(api_client, raw, expected):
    payload = {"profile": profile(), "channel": "main", "raw": raw, "pulse_count": 25000}
    response = api_client.post("/stock-solutions/flowmeter/convert", json=payload)
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["flow_m3_h"] == pytest.approx(expected)
    assert result["counter_volume_m3"] == pytest.approx(2.5)
    assert not result["live_measurement"]


@pytest.mark.parametrize("count", [True, False, "25000", 25000.0, -1, 2**53])
def test_flowmeter_rejects_non_integer_or_out_of_range_pulses(api_client, count):
    payload = {"profile": profile(), "channel": "main", "raw": 12, "pulse_count": count}
    assert api_client.post("/stock-solutions/flowmeter/convert", json=payload).status_code == 422


@pytest.mark.parametrize("raw", [True, False, "12", None])
def test_flowmeter_rejects_non_numeric_raw_readings(api_client, raw):
    payload = {"profile": profile(), "channel": "main", "raw": raw}
    assert api_client.post("/stock-solutions/flowmeter/convert", json=payload).status_code == 422


def test_flowmeter_preserves_measured_zero_pulses(api_client):
    payload = {"profile": profile(), "channel": "main", "raw": 4, "pulse_count": 0}
    response = api_client.post("/stock-solutions/flowmeter/convert", json=payload)
    assert response.status_code == 200
    assert response.json()["counter_volume_m3"] == 0
    assert response.json()["flow_m3_h"] == 0


@pytest.mark.parametrize("raw", [3.99, 20.01])
def test_flowmeter_rejects_extrapolation(api_client, raw):
    payload = {"profile": profile(), "channel": "main", "raw": raw}
    assert api_client.post("/stock-solutions/flowmeter/convert", json=payload).status_code == 400


def test_invalid_profile_and_missing_meter(api_client):
    equipment = profile()
    payload = {"profile": equipment, "channel": "A", "raw": 12}
    assert api_client.post("/stock-solutions/flowmeter/convert", json=payload).status_code == 400
    equipment["flowmeters"]["main"]["raw_high"] = 4
    assert api_client.post("/stock-solutions/equipment-profile/validate", json=equipment).status_code == 422
    equipment = profile()
    equipment["pumps"]["A"]["min_flow_l_per_h"] = 101
    assert api_client.post("/stock-solutions/equipment-profile/validate", json=equipment).status_code == 422


def test_meter_rejects_nonfinite_conversion(api_client):
    equipment = profile()
    equipment["flowmeters"]["main"]["pulses_per_liter"] = 1e-310
    payload = {"profile": equipment, "channel": "main", "raw": 12, "pulse_count": 25000}
    assert api_client.post("/stock-solutions/flowmeter/convert", json=payload).status_code == 400


def test_signed_ble_binding_is_validated_and_bound_to_profile_revision(api_client):
    equipment = profile()
    equipment["transport"] = "ble_gateway"
    binding = {
        "device_id": "declared-gateway",
        "service_uuid": "12345678-1234-1234-1234-123456789abc",
        "characteristic_uuid": "87654321-4321-4321-4321-cba987654321",
        "max_sample_age_s": 2,
    }
    equipment["ble_binding"] = binding
    route = "/stock-solutions/equipment-profile/validate"
    legacy = api_client.post(route, json=equipment)
    assert legacy.status_code == 200
    assert "public_key_hex" not in legacy.json()["profile"]["ble_binding"]
    binding["public_key_hex"] = (
        "046b17d1f2e12c4247f8bce6e563a440f277037d812deb33a0f4a13945d898c296"
        "4fe342e2fe1a7f9b8ee7eb4a7c0f9e162bce33576b315ececbb6406837bf51f5"
    )
    assert api_client.post(route, json=equipment).status_code == 422
    binding["frame_characteristic_uuids"] = [binding["characteristic_uuid"]]
    assert api_client.post(route, json=equipment).status_code == 422
    binding["frame_characteristic_uuids"] = ["11111111-1234-1234-1234-123456789abc"]
    signed = api_client.post(route, json=equipment)
    assert signed.status_code == 200, signed.text
    assert signed.json()["fingerprint"] != legacy.json()["fingerprint"]
    assert signed.json()["profile"]["ble_binding"] == binding
    assert signed.json()["hardware_command"] is False
    binding["frame_characteristic_uuids"] *= 2
    assert api_client.post(route, json=equipment).status_code == 422


def test_ble_binding_rejects_invalid_p256_coordinates_before_connection(api_client):
    equipment = profile()
    equipment["transport"] = "ble_gateway"
    binding = {
        "device_id": "declared-gateway",
        "service_uuid": "12345678-1234-1234-1234-123456789abc",
        "characteristic_uuid": "87654321-4321-4321-4321-cba987654321",
        "max_sample_age_s": 2,
        "frame_characteristic_uuids": ["11111111-1234-1234-1234-123456789abc"],
    }
    equipment["ble_binding"] = binding
    for invalid_key in (
        "04" + "0" * 128,
        "04" + "f" * 64 + "0" * 64,
        "046b17d1f2e12c4247f8bce6e563a440f277037d812deb33a0f4a13945d898c296"
        "4fe342e2fe1a7f9b8ee7eb4a7c0f9e162bce33576b315ececbb6406837bf51f4",
    ):
        binding["public_key_hex"] = invalid_key
        response = api_client.post("/stock-solutions/equipment-profile/validate", json=equipment)
        assert response.status_code == 422, response.text
        assert "P-256 curve point" in response.text


@pytest.mark.parametrize("channels", [{"acid": "A", "base": "A"}, {"acid": "direct"}, {"base": "B"}])
def test_c16_reagent_channels_require_distinct_calibrated_equipment(api_client, channels):
    equipment = profile()
    equipment["ph_reagent_channels"] = channels
    response = api_client.post("/stock-solutions/equipment-profile/validate", json=equipment)
    assert response.status_code == 422


def test_c16_module_requires_distinct_inputs(api_client):
    equipment = profile()
    sensors = {
        name: {
            "sensor_id": name,
            "input_id": str(index),
            "interface": "RS485",
            "calibration_reference": "simulated-calibration",
            "minimum": 0,
            "maximum": 14 if name.startswith("ph") else 10,
        }
        for index, name in enumerate(("ec", "ec_inlet", "ph", "ph_inlet"))
    }
    equipment["chemistry_module"] = {"module_id": "sim", "model": "software-test", "sensors": sensors}
    valid = api_client.post("/stock-solutions/equipment-profile/validate", json=equipment)
    assert valid.status_code == 200, valid.text
    sensors["ec_inlet"]["input_id"] = sensors["ec"]["input_id"]
    invalid = api_client.post("/stock-solutions/equipment-profile/validate", json=equipment)
    assert invalid.status_code == 422


def test_c16_user_declared_pump_nameplate_and_reagent_concentration(api_client):
    from horticalc.injection_equipment import PHReagentDeclaration

    equipment = profile()
    equipment["pump_nameplates"] = {"A": {"model": "declared", "serial_number": "123", "rated_power_kw": 0.75}}
    response = api_client.post("/stock-solutions/equipment-profile/validate", json=equipment)
    assert response.status_code == 200, response.text
    assert response.json()["profile"]["pump_nameplates"]["A"]["rated_power_kw"] == 0.75
    equipment["pump_nameplates"]["A"]["rated_power_kw"] = -1
    assert api_client.post("/stock-solutions/equipment-profile/validate", json=equipment).status_code == 422
    reagent = PHReagentDeclaration(
        chemical="HNO3", concentration_wt_percent=10, density_kg_l=1.1, density_temperature_c=20
    )
    assert reagent.diagnostic()["active_grams_per_liter"] == pytest.approx(110)
    assert reagent.diagnostic()["ph_dose"] is None
    assert not reagent.diagnostic()["hardware_command"]
    unknown = PHReagentDeclaration(chemical="C6H8O7", concentration_wt_percent=20)
    assert unknown.diagnostic()["active_grams_per_liter"] is None


def test_c16_motor_nameplate_roundtrip_preserves_calibration_and_profile_identity(api_client):
    equipment = profile()
    route = "/stock-solutions/equipment-profile/validate"
    original = api_client.post(route, json=equipment).json()
    equipment["pump_nameplates"] = {
        "A": {
            "model": "pump-A",
            "motor_model": "motor-A",
            "motor_serial_number": "000123",
            "rated_power_kw": 0.75,
            "rated_voltage_v": 230,
            "rated_current_a": 4.5,
            "rated_speed_rpm": 1400,
            "rated_frequency_hz": 50,
            "supply_type": "ac_single_phase",
            "drive_type": "variable_frequency",
        },
        "B": {"motor_model": "motor-B", "rated_voltage_v": 400, "supply_type": "ac_three_phase"},
    }
    response = api_client.post(route, json=equipment)
    assert response.status_code == 200, response.text
    descriptor = response.json()
    assert descriptor["profile"]["pumps"] == original["profile"]["pumps"]
    assert descriptor["fingerprint"] != original["fingerprint"]
    assert not descriptor["hardware_command"]
    reread = api_client.post(route, json=descriptor["profile"])
    assert reread.status_code == 200, reread.text
    assert reread.json() == descriptor
    assert descriptor["profile"]["pump_nameplates"]["A"]["motor_serial_number"] == "000123"
    assert descriptor["profile"]["pump_nameplates"]["B"]["rated_voltage_v"] == 400
    for key in ("rated_power_kw", "rated_voltage_v", "rated_current_a", "rated_speed_rpm", "rated_frequency_hz"):
        equipment["pump_nameplates"]["A"][key] = 0
        assert api_client.post(route, json=equipment).status_code == 422
        equipment["pump_nameplates"]["A"][key] = descriptor["profile"]["pump_nameplates"]["A"][key]


def test_c16_temperature_declarations_are_independent(api_client):
    equipment = profile()
    sensors = {
        name: {
            "sensor_id": name,
            "input_id": str(index),
            "interface": "RS485",
            "calibration_reference": "software-test",
            "minimum": 0,
            "maximum": 14 if name.startswith("ph") else 45,
        }
        for index, name in enumerate(("ec", "ec_inlet", "ph", "ph_inlet", "temperature", "temperature_inlet"))
    }
    equipment["chemistry_module"] = {"module_id": "sim", "model": "software-test", "sensors": sensors}
    assert api_client.post("/stock-solutions/equipment-profile/validate", json=equipment).status_code == 200
    sensors["temperature_inlet"]["input_id"] = sensors["temperature"]["input_id"]
    assert api_client.post("/stock-solutions/equipment-profile/validate", json=equipment).status_code == 422
    sensors.pop("temperature_inlet")
    assert api_client.post("/stock-solutions/equipment-profile/validate", json=equipment).status_code == 422


def test_c16_subzero_temperature_declaration_preserves_physical_sensor_limits(api_client):
    equipment = profile()
    sensors = {
        name: {
            "sensor_id": name,
            "input_id": str(index),
            "interface": "RS485",
            "calibration_reference": "subzero-lab-fixture",
            "minimum": 0,
            "maximum": 14 if name.startswith("ph") else 10,
        }
        for index, name in enumerate(("ec", "ec_inlet", "ph", "ph_inlet", "temperature", "temperature_inlet"))
    }
    sensors["temperature"].update(minimum=-40, maximum=-10)
    sensors["temperature_inlet"].update(minimum=-50, maximum=40)
    equipment["chemistry_module"] = {"module_id": "cold", "model": "software-test", "sensors": sensors}
    route = "/stock-solutions/equipment-profile/validate"
    accepted = api_client.post(route, json=equipment)
    assert accepted.status_code == 200, accepted.text
    recorded = accepted.json()["profile"]["chemistry_module"]["sensors"]
    assert recorded["temperature"]["minimum"] == -40
    assert recorded["temperature"]["maximum"] == -10
    sensors["temperature_inlet"]["minimum"] = -273.16
    assert api_client.post(route, json=equipment).status_code == 422
    sensors["temperature_inlet"]["minimum"] = -50
    sensors["ph"]["minimum"] = -0.01
    assert api_client.post(route, json=equipment).status_code == 422
    sensors["ph"]["minimum"] = 0
    sensors["ec"]["minimum"] = -0.01
    assert api_client.post(route, json=equipment).status_code == 422
