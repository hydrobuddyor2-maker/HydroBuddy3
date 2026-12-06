"""Brand-neutral, declared equipment calibration; no device I/O or authorization."""

import ipaddress
import math
import re
import struct
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, FiniteFloat, model_validator

from .solver_history import snapshot_fingerprint

Channel = Annotated[str, Field(pattern=r"^(?:[A-L]|direct)$")]
MeterChannel = Annotated[str, Field(pattern=r"^(?:main|[A-L]|direct)$")]
ProfileId = Annotated[str, Field(min_length=1, max_length=80, pattern=r"^[a-zA-Z0-9_-]+$")]


class PumpCalibration(BaseModel):
    model_config = ConfigDict(extra="forbid")
    min_flow_l_per_h: FiniteFloat = Field(ge=0)
    max_flow_l_per_h: FiniteFloat = Field(gt=0)
    calibrated_pressure_bar: FiniteFloat = Field(ge=0)

    @model_validator(mode="after")
    def check_range(self):
        if self.min_flow_l_per_h > self.max_flow_l_per_h:
            raise ValueError("Pump minimum flow exceeds maximum flow")
        return self


class PumpNameplate(BaseModel):
    """Optional operator-declared equipment identification, separate from hydraulic calibration."""

    model_config = ConfigDict(extra="forbid")
    model: str | None = Field(default=None, min_length=1, max_length=120)
    serial_number: str | None = Field(default=None, min_length=1, max_length=120)
    manufacturer: str | None = Field(default=None, min_length=1, max_length=120)
    rated_power_kw: FiniteFloat | None = Field(default=None, gt=0)
    rated_voltage_v: FiniteFloat | None = Field(default=None, gt=0)
    rated_current_a: FiniteFloat | None = Field(default=None, gt=0)
    rated_speed_rpm: FiniteFloat | None = Field(default=None, gt=0)
    rated_frequency_hz: FiniteFloat | None = Field(default=None, gt=0)
    motor_model: str | None = Field(default=None, min_length=1, max_length=120, exclude_if=lambda value: value is None)
    motor_serial_number: str | None = Field(
        default=None, min_length=1, max_length=120, exclude_if=lambda value: value is None
    )
    motor_manufacturer: str | None = Field(
        default=None, min_length=1, max_length=120, exclude_if=lambda value: value is None
    )
    supply_type: Literal["ac_single_phase", "ac_three_phase", "dc", "other"] | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    drive_type: Literal["fixed_speed", "variable_frequency", "pulse", "other"] | None = Field(
        default=None, exclude_if=lambda value: value is None
    )


class PHReagentDeclaration(BaseModel):
    """Actual declared reagent solution, not a nominal bank grade or dosing instruction."""

    model_config = ConfigDict(extra="forbid")
    chemical: Literal["HNO3", "H2SO4", "H3PO4", "C6H8O7", "KOH", "NaOH", "other"]
    custom_name: str | None = Field(default=None, min_length=1, max_length=120)
    concentration_wt_percent: FiniteFloat = Field(gt=0, le=100)
    density_kg_l: FiniteFloat | None = Field(default=None, gt=0)
    density_temperature_c: FiniteFloat | None = Field(default=None, gt=-273.15)
    available_liters: FiniteFloat | None = Field(default=None, ge=0)
    declaration_reference: str | None = Field(default=None, min_length=1, max_length=200)

    @model_validator(mode="after")
    def check_declaration(self):
        if self.chemical == "other" and not self.custom_name:
            raise ValueError("An unlisted reagent requires its declared name")
        if (self.density_kg_l is None) != (self.density_temperature_c is None):
            raise ValueError("Declare solution density and its reference temperature together")
        return self

    def diagnostic(self):
        fraction = self.concentration_wt_percent / 100
        grams_per_liter = None if self.density_kg_l is None else self.density_kg_l * 1000 * fraction
        if grams_per_liter is not None and not math.isfinite(grams_per_liter):
            raise ValueError("Declared reagent concentration conversion is not finite")
        return {
            "declared": self.model_dump(mode="json"),
            "active_mass_fraction": fraction,
            "active_grams_per_liter": grams_per_liter,
            "concentration_is_operator_declared": True,
            "ph_dose": None,
            "hardware_command": False,
        }


class FlowmeterCalibration(BaseModel):
    """Two-point linear calibration in the explicitly declared raw unit."""

    model_config = ConfigDict(extra="forbid")
    raw_unit: Literal["Hz", "mA", "V", "register"]
    raw_low: FiniteFloat
    raw_high: FiniteFloat
    flow_low_m3_h: FiniteFloat = Field(ge=0)
    flow_high_m3_h: FiniteFloat = Field(gt=0)
    pulses_per_liter: FiniteFloat | None = Field(default=None, gt=0)
    meter_id: str | None = Field(default=None, min_length=1, max_length=120, exclude_if=lambda value: value is None)
    model: str | None = Field(default=None, min_length=1, max_length=120, exclude_if=lambda value: value is None)
    manufacturer: str | None = Field(default=None, min_length=1, max_length=120, exclude_if=lambda value: value is None)
    serial_number: str | None = Field(
        default=None, min_length=1, max_length=120, exclude_if=lambda value: value is None
    )

    @model_validator(mode="after")
    def check_range(self):
        if self.raw_high <= self.raw_low or self.flow_high_m3_h <= self.flow_low_m3_h:
            raise ValueError("Flowmeter calibration points must be strictly increasing")
        if not math.isfinite(self.raw_high - self.raw_low):
            raise ValueError("Flowmeter raw calibration span must be finite")
        return self

    def convert(self, raw: float, pulse_count: int | None = None) -> dict:
        if not self.raw_low <= raw <= self.raw_high:
            raise ValueError("Flowmeter sample is outside the declared calibration range")
        fraction = (raw - self.raw_low) / (self.raw_high - self.raw_low)
        flow = self.flow_low_m3_h + fraction * (self.flow_high_m3_h - self.flow_low_m3_h)
        if pulse_count is not None and self.pulses_per_liter is None:
            raise ValueError("Pulse count requires declared pulses per liter")
        volume = None if pulse_count is None else pulse_count / self.pulses_per_liter / 1000
        if not math.isfinite(flow) or (volume is not None and not math.isfinite(volume)):
            raise ValueError("Flowmeter conversion result must be finite")
        return {"flow_m3_h": flow, "counter_volume_m3": volume, "live_measurement": False}


GattUUID = Annotated[str, Field(pattern=r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")]


def _validate_p256_public_key(key_hex: str) -> None:
    """SEC1 uncompressed point, validated against the NIST P-256 curve equation."""
    x = int(key_hex[2:66], 16)
    y = int(key_hex[66:], 16)
    p = 0xFFFFFFFF00000001000000000000000000000000FFFFFFFFFFFFFFFFFFFFFFFF
    b = 0x5AC635D8AA3A93E7B3EBBD55769886BC651D06B0CC53B0F63BCE3C3E27D2604B
    if not (0 <= x < p and 0 <= y < p) or (y * y - (x * x * x - 3 * x + b)) % p:
        raise ValueError("BLE public key is not a valid P-256 curve point")


class BLEGatewayBinding(BaseModel):
    """Explicit gateway identifiers; optional non-executing receipt probe."""

    model_config = ConfigDict(extra="forbid")
    device_id: str = Field(min_length=1, max_length=120)
    service_uuid: GattUUID
    characteristic_uuid: GattUUID
    max_sample_age_s: FiniteFloat = Field(gt=0)
    receipt_probe_uuid: GattUUID | None = Field(default=None, exclude_if=lambda value: value is None)
    simulation_request_uuid: GattUUID | None = Field(default=None, exclude_if=lambda value: value is None)
    public_key_hex: Annotated[str, Field(pattern=r"^04[0-9a-f]{128}$")] | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    process_sensors: list[
        Literal["pressure", "level", "ec", "ec_inlet", "ph", "ph_inlet", "temperature", "temperature_inlet"]
    ] = Field(default_factory=list, max_length=8, exclude_if=lambda value: not value)
    frame_characteristic_uuids: list[GattUUID] | None = Field(
        default=None, min_length=1, max_length=32, exclude_if=lambda value: value is None
    )

    @model_validator(mode="after")
    def check_signed_binding(self):
        if len(set(self.process_sensors)) != len(self.process_sensors):
            raise ValueError("Duplicate gateway process sensor")
        if self.process_sensors and self.public_key_hex is None:
            raise ValueError("Gateway process sensors require signed binding")
        chunks = self.frame_characteristic_uuids
        if (self.public_key_hex is None) != (chunks is None):
            raise ValueError("Signed BLE binding requires a public key and chunk characteristics")
        if self.public_key_hex is not None:
            _validate_p256_public_key(self.public_key_hex)
        if chunks is not None and len({self.characteristic_uuid, *chunks}) != len(chunks) + 1:
            raise ValueError("BLE manifest and chunk characteristic identifiers must be distinct")
        if self.receipt_probe_uuid is not None and (
            chunks is None or self.receipt_probe_uuid in {self.characteristic_uuid, *chunks}
        ):
            raise ValueError("BLE receipt probe requires a distinct characteristic and signed binding")
        if self.simulation_request_uuid is not None and (
            chunks is None
            or self.simulation_request_uuid in {self.characteristic_uuid, self.receipt_probe_uuid, *chunks}
        ):
            raise ValueError("Simulation request transfer requires a distinct signed BLE characteristic")
        return self


class PumpCurvePoint(BaseModel):
    model_config = ConfigDict(extra="forbid")
    flow_l_per_h: FiniteFloat = Field(ge=0)
    setpoint: FiniteFloat = Field(ge=0)


class PumpSetpointCurve(BaseModel):
    model_config = ConfigDict(extra="forbid")
    unit: Literal["Hz", "rpm", "percent", "mA"]
    pressure_bar: FiniteFloat = Field(ge=0)
    points: list[PumpCurvePoint] = Field(min_length=2, max_length=100)

    @model_validator(mode="after")
    def check_points(self):
        for left, right in zip(self.points, self.points[1:], strict=False):
            if right.flow_l_per_h <= left.flow_l_per_h or right.setpoint <= left.setpoint:
                raise ValueError("Pump curve must be strictly increasing")
        if self.unit == "percent" and self.points[-1].setpoint > 100:
            raise ValueError("Percentage setpoint exceeds 100")
        return self

    def interpolate(self, flow: float, pressure: float) -> float:
        if not math.isclose(pressure, self.pressure_bar, rel_tol=1e-9, abs_tol=1e-9):
            raise ValueError("Pressure differs from pump curve calibration")
        for left, right in zip(self.points, self.points[1:], strict=False):
            if left.flow_l_per_h <= flow <= right.flow_l_per_h:
                fraction = (flow - left.flow_l_per_h) / (right.flow_l_per_h - left.flow_l_per_h)
                value = left.setpoint + fraction * (right.setpoint - left.setpoint)
                if math.isfinite(value):
                    return value
        raise ValueError("Flow outside pump curve or nonfinite setpoint")


class RegisterReadMapping(BaseModel):
    model_config = ConfigDict(extra="forbid")
    address: int = Field(ge=0, le=65535)
    function: Literal[3, 4]
    encoding: Literal[
        "uint16",
        "int16",
        "uint16_le",
        "int16_le",
        "uint32_be",
        "uint32_cdab",
        "uint32_badc",
        "uint32_dcba",
        "int32_be",
        "int32_cdab",
        "int32_badc",
        "int32_dcba",
        "float32_be",
        "float32_cdab",
        "float32_badc",
        "float32_dcba",
    ]
    scale: FiniteFloat = Field(gt=0)
    offset: FiniteFloat = 0

    @property
    def quantity(self):
        return 2 if "32" in self.encoding else 1

    def decode(self, words) -> float:
        """One register decoder for preview, wired probe and live instrumentation."""
        if len(words) != self.quantity:
            raise ValueError("Register quantity differs from mapping")
        data = struct.pack(">" + "H" * len(words), *words)
        kind, _, order = self.encoding.partition("_")
        orders = {"cdab": (2, 3, 0, 1), "badc": (1, 0, 3, 2), "dcba": (3, 2, 1, 0)}
        if order == "le":
            data = data[::-1]
        elif order in orders:
            data = bytes(data[index] for index in orders[order])
        value = (
            struct.unpack(">f", data)[0]
            if kind == "float32"
            else int.from_bytes(data, "big", signed=kind.startswith("int"))
        )
        raw = value * self.scale + self.offset
        if not math.isfinite(raw):
            raise ValueError("Nonfinite register conversion")
        return raw

    @model_validator(mode="after")
    def check_address(self):
        if self.address + self.quantity > 65536:
            raise ValueError("Register range exceeds address space")
        return self


class ModbusReadBinding(BaseModel):
    model_config = ConfigDict(extra="forbid")
    unit_id: int = Field(ge=1, le=247)
    meters: dict[MeterChannel, RegisterReadMapping] = Field(min_length=1, max_length=14)


Address = Annotated[int, Field(ge=0, le=65533)]
ProcessName = Literal["pressure", "level", "ec", "ec_inlet", "ph", "ph_inlet", "temperature", "temperature_inlet"]


def plc_sequence_advances(previous, current, previous_time, current_time, allow_wrap):
    """Only an explicitly declared, exact 16-bit rollover with newer PLC time."""
    return current > previous or (
        allow_wrap
        and previous == 65535
        and current == 0
        and previous_time is not None
        and current_time is not None
        and current_time > previous_time
    )


class ProcessSensorDeclaration(BaseModel):
    """Installation-declared sensor identity and calibrated engineering range."""

    model_config = ConfigDict(extra="forbid")
    sensor_id: str = Field(min_length=1, max_length=120)
    input_id: str = Field(min_length=1, max_length=120)
    interface: Literal["4-20mA", "0-10V", "RS485", "digital"]
    calibration_reference: str = Field(min_length=1, max_length=200)
    # Physical limits depend on the sensor's measured quantity. Negative Celsius
    # temperatures (and an entirely subzero calibration span) are legitimate.
    minimum: FiniteFloat
    maximum: FiniteFloat

    @model_validator(mode="after")
    def check_range(self):
        if self.maximum <= self.minimum:
            raise ValueError("Invalid process sensor calibration range")
        return self


class ChemistryModuleDeclaration(BaseModel):
    """Same PLC acquisition module; no claim that a physical board is commissioned."""

    model_config = ConfigDict(extra="forbid")
    module_id: str = Field(min_length=1, max_length=120)
    model: str = Field(min_length=1, max_length=120)
    sensors: dict[
        Literal["ec", "ec_inlet", "ph", "ph_inlet", "temperature", "temperature_inlet"], ProcessSensorDeclaration
    ]
    acid_sensor_max_skew_s: FiniteFloat | None = Field(default=None, gt=0, exclude_if=lambda value: value is None)

    @model_validator(mode="after")
    def check_inputs(self):
        required = {"ec", "ec_inlet", "ph", "ph_inlet"}
        temperature = {"temperature", "temperature_inlet"}
        if not required <= self.sensors.keys():
            raise ValueError("Chemistry module requires four independent sensor declarations")
        if self.sensors.keys() & temperature and not temperature <= self.sensors.keys():
            raise ValueError("Declare both independent temperature sensors")
        if self.acid_sensor_max_skew_s is not None and not temperature <= self.sensors.keys():
            raise ValueError("Acid observation policy requires both temperature sensors")
        for field in ("sensor_id", "input_id"):
            if len({getattr(sensor, field) for sensor in self.sensors.values()}) != len(self.sensors):
                raise ValueError("Chemistry module sensor and input identifiers must be unique")
        for name, sensor in self.sensors.items():
            physical_minimum = -273.15 if name in temperature else 0
            if sensor.minimum < physical_minimum:
                raise ValueError(f"{name}: declared calibration below physical minimum")
        if any(self.sensors[name].maximum > 14 for name in ("ph", "ph_inlet")):
            raise ValueError("Declared pH sensor range exceeds physical pH scale")
        return self


class LiveInstrumentation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    flow_headers: dict[MeterChannel, Address]
    process_headers: dict[ProcessName, Address]
    process: dict[ProcessName, RegisterReadMapping]
    counters: dict[MeterChannel, Address] = Field(default_factory=dict)
    ec_temperature_basis_c: Literal[25] | None = None
    timestamped: bool = False
    sequence_wrap: bool = Field(default=False, exclude_if=lambda value: not value)

    def validate_profile(self, profile):
        if self.sequence_wrap and not self.timestamped:
            raise ValueError("Sequence wrap requires PLC timestamps and an explicit compatible sequence contract")
        if profile.modbus_read is None or set(self.flow_headers) != set(profile.flowmeters):
            raise ValueError("Every live flowmeter requires an explicit PLC quality/sequence header")
        if set(self.process) != set(self.process_headers):
            raise ValueError("Every process sensor requires a quality/sequence header")
        if set(self.counters) - set(profile.flowmeters):
            raise ValueError("Counter has no declared flowmeter")
        for channel in self.counters:
            if profile.flowmeters[channel].pulses_per_liter is None:
                raise ValueError("Live counter requires pulses per liter")
        mappings = [
            (self.flow_headers[channel], mapping) for channel, mapping in profile.modbus_read.meters.items()
        ] + [(self.process_headers[name], mapping) for name, mapping in self.process.items()]
        occupied = {3: set(), 4: set()}
        for address, mapping in mappings:
            if mapping.address != address + (6 if self.timestamped else 2):
                raise ValueError("Quality, sequence and value must be in one contiguous PLC sample")
            registers = set(range(address, mapping.address + mapping.quantity))
            if occupied[mapping.function] & registers:
                raise ValueError("PLC measurement blocks overlap")
            occupied[mapping.function].update(registers)
        for address in self.counters.values():
            end = address + (9 if self.timestamped else 3)
            if end > 65536:
                raise ValueError("PLC counter exceeds register address space")
            registers = set(range(address, end))
            if occupied[3] & registers:
                raise ValueError("PLC counter overlaps another measurement")
            occupied[3].update(registers)
        if {"ec", "ec_inlet"} & self.process.keys() and self.ec_temperature_basis_c != 25:
            raise ValueError("EC requires explicit 25 C compensation evidence")


class TCPEndpoint(BaseModel):
    model_config = ConfigDict(extra="forbid")
    host: str
    port: int = Field(ge=1, le=65535)
    unit_id: int = Field(ge=1, le=247)
    timeout_s: FiniteFloat = Field(gt=0, le=10)

    @model_validator(mode="after")
    def local_address(self):
        address = ipaddress.ip_address(self.host)
        if not (address.is_private or address.is_link_local or address.is_loopback):
            raise ValueError("Industrial endpoint must be an explicit local network IP address")
        if address.is_unspecified or address.is_multicast or address.is_reserved:
            raise ValueError("Invalid industrial endpoint")
        self.host = str(address)
        return self

    def open(self):
        from .industrial_modbus import ModbusTCP

        return ModbusTCP(self.host, self.port, self.unit_id, self.timeout_s)

    def matches_transport(self, transport) -> bool:
        from .industrial_modbus import ModbusTCP

        if not isinstance(transport, ModbusTCP):
            return False
        return (transport.host, transport.port, transport.unit_id, transport.timeout) == (
            self.host,
            self.port,
            self.unit_id,
            self.timeout_s,
        )


class RTUEndpoint(BaseModel):
    model_config = ConfigDict(extra="forbid")
    device: str = Field(min_length=1, max_length=512)
    baud_rate: Literal[1200, 2400, 4800, 9600, 19200, 38400, 57600, 115200]
    parity: Literal["none", "even", "odd"]
    stop_bits: Literal[1, 2]
    unit_id: int = Field(ge=1, le=247)
    timeout_s: FiniteFloat = Field(gt=0, le=10)

    @model_validator(mode="after")
    def explicit_device(self):
        if re.fullmatch(r"COM[1-9][0-9]{0,3}", self.device, re.IGNORECASE):
            self.device = self.device.upper()
        elif not re.fullmatch(r"/dev/(?:[A-Za-z0-9_.-]+/)*[A-Za-z0-9_.-]+", self.device) or any(
            part in {".", ".."} for part in self.device.split("/")
        ):
            raise ValueError("An explicit serial device or COM port is required")
        return self

    def open(self):
        from .industrial_serial import NativeSerial

        return NativeSerial(self.device, self.baud_rate, self.parity, self.stop_bits, self.timeout_s)

    def matches_transport(self, transport) -> bool:
        from .industrial_modbus import ModbusRTU
        from .industrial_serial import NativeSerial

        if not isinstance(transport, ModbusRTU) or not isinstance(transport.stream, NativeSerial):
            return False
        stream = transport.stream
        actual = (stream.device, stream.baud_rate, stream.parity, stream.stop_bits, transport.unit_id, stream.timeout)
        expected = (self.device, self.baud_rate, self.parity, self.stop_bits, self.unit_id, self.timeout_s)
        return actual == expected


class EquipmentProfile(BaseModel):
    """Editable user declarations; revision and fingerprint bind a calculation draft."""

    model_config = ConfigDict(extra="forbid")
    schema_version: Literal[1] = 1
    profile_id: ProfileId
    revision: int = Field(ge=1)
    name: str = Field(min_length=1, max_length=120)
    transport: Literal["manual", "modbus_tcp", "modbus_rtu", "ble_gateway"]
    plc_id: ProfileId | None = Field(default=None, exclude_if=lambda value: value is None)
    ble_binding: BLEGatewayBinding | None = Field(default=None, exclude_if=lambda value: value is None)
    modbus_read: ModbusReadBinding | None = Field(default=None, exclude_if=lambda value: value is None)
    wired_endpoint: TCPEndpoint | RTUEndpoint | None = Field(default=None, exclude_if=lambda value: value is None)
    live_instrumentation: LiveInstrumentation | None = Field(default=None, exclude_if=lambda value: value is None)
    chemistry_module: ChemistryModuleDeclaration | None = Field(default=None, exclude_if=lambda value: value is None)
    ph_reagent_channels: dict[Literal["acid", "base"], Channel] = Field(
        default_factory=dict, exclude_if=lambda value: not value
    )
    pump_nameplates: dict[Channel, PumpNameplate] = Field(default_factory=dict, exclude_if=lambda value: not value)
    ph_reagents: dict[Literal["acid", "base"], PHReagentDeclaration] = Field(
        default_factory=dict, exclude_if=lambda value: not value
    )
    pump_curves: dict[Channel, PumpSetpointCurve] = Field(default_factory=dict, exclude_if=lambda value: not value)
    pumps: dict[Channel, PumpCalibration] = Field(default_factory=dict, max_length=13)
    flowmeters: dict[MeterChannel, FlowmeterCalibration] = Field(default_factory=dict, max_length=14)
    simultaneous_max_flow_l_per_h: FiniteFloat | None = Field(default=None, gt=0)

    @model_validator(mode="after")
    def check_ble_binding(self):
        if self.ble_binding is not None and self.transport != "ble_gateway":
            if self.transport not in ("modbus_tcp", "modbus_rtu"):
                raise ValueError("BLE binding requires an industrial transport")
            if self.plc_id is None or self.ble_binding.public_key_hex is None or self.modbus_read is None:
                raise ValueError("Shared PLC access requires a declared PLC ID, signed BLE and Modbus mapping")
        if self.modbus_read is not None:
            if self.transport not in ("modbus_tcp", "modbus_rtu"):
                raise ValueError("Modbus binding requires Modbus transport")
            if set(self.modbus_read.meters) != set(self.flowmeters):
                raise ValueError("Modbus mappings must match declared flowmeters")
            occupied = {3: set(), 4: set()}
            for mapping in self.modbus_read.meters.values():
                words = set(range(mapping.address, mapping.address + mapping.quantity))
                if occupied[mapping.function] & words:
                    raise ValueError("Modbus flowmeter register ranges overlap")
                occupied[mapping.function].update(words)
            if any(meter.raw_unit != "register" for meter in self.flowmeters.values()):
                raise ValueError("Modbus mappings require register calibration units")
        if self.wired_endpoint is not None:
            transport = "modbus_rtu" if isinstance(self.wired_endpoint, RTUEndpoint) else "modbus_tcp"
            if (
                self.transport != transport
                or self.modbus_read is None
                or self.modbus_read.unit_id != self.wired_endpoint.unit_id
            ):
                raise ValueError("Wired endpoint must match declared transport and unit")
        if self.live_instrumentation is not None:
            self.live_instrumentation.validate_profile(self)
        if not self.pump_nameplates.keys() <= self.pumps.keys():
            raise ValueError("Pump nameplate requires a declared calibrated pump")
        reagents = self.ph_reagent_channels
        if not self.ph_reagents.keys() <= reagents.keys():
            raise ValueError("Reagent declaration requires a reserved pump channel")
        for role, reagent in self.ph_reagents.items():
            acids = {"HNO3", "H2SO4", "H3PO4", "C6H8O7"}
            bases = {"KOH", "NaOH"}
            if (role == "acid" and reagent.chemical in bases) or (role == "base" and reagent.chemical in acids):
                raise ValueError("Reagent chemical contradicts reserved acid/base role")
            reagent.diagnostic()
        module = self.chemistry_module
        if module is not None and module.acid_sensor_max_skew_s is not None:
            required = {"ph", "ph_inlet", "temperature", "temperature_inlet"}
            acid_channel = reagents.get("acid")
            if acid_channel is None or "main" not in self.flowmeters:
                raise ValueError("Acid observation policy requires dedicated acid and main flowmeters")
            if any(
                self.flowmeters.get(name) is None
                or self.flowmeters[name].meter_id is None
                or self.flowmeters[name].pulses_per_liter is None
                for name in ("main", acid_channel)
            ):
                raise ValueError("Acid observation policy requires identified meters and calibrated counters")
            if self.transport in ("modbus_tcp", "modbus_rtu"):
                live = self.live_instrumentation
                if (
                    self.wired_endpoint is None
                    or live is None
                    or not live.timestamped
                    or not required <= live.process.keys()
                    or not {"main", acid_channel} <= live.counters.keys()
                ):
                    raise ValueError("Acid observation policy requires timestamped PLC sensor and counter mappings")
            elif self.transport == "ble_gateway":
                binding = self.ble_binding
                if binding is None or binding.public_key_hex is None or not required <= set(binding.process_sensors):
                    raise ValueError("Acid observation policy requires all four signed gateway sensors")
        if reagents:
            reserved = set(reagents.values())
            if len(reserved) != len(reagents) or "direct" in reserved:
                raise ValueError("Acid and base require distinct dedicated concentrate channels")
            if not reserved <= self.pumps.keys() or not reserved <= self.flowmeters.keys():
                raise ValueError("Every pH reagent channel requires its own calibrated pump and flowmeter")
            if not reserved <= self.pump_curves.keys():
                raise ValueError("Every pH reagent channel requires its own pump curve")
            if any(self.flowmeters[channel].pulses_per_liter is None for channel in reserved):
                raise ValueError("Every pH reagent channel requires cumulative volume calibration")
        meter_ids = [meter.meter_id for meter in self.flowmeters.values() if meter.meter_id is not None]
        if len(meter_ids) != len(set(meter_ids)):
            raise ValueError("Declared meter IDs must be unique within an equipment profile")
        for channel, curve in self.pump_curves.items():
            pump = self.pumps.get(channel)
            if pump is None or curve.pressure_bar != pump.calibrated_pressure_bar:
                raise ValueError("Pump curve requires matching pump calibration and pressure")
            if (
                curve.points[0].flow_l_per_h < pump.min_flow_l_per_h
                or curve.points[-1].flow_l_per_h > pump.max_flow_l_per_h
            ):
                raise ValueError("Pump curve exceeds declared pump range")
        return self

    def descriptor(self) -> dict:
        profile = self.model_dump(mode="json")
        return {"profile": profile, "fingerprint": snapshot_fingerprint(profile), "hardware_command": False}


class FlowmeterSample(BaseModel):
    model_config = ConfigDict(extra="forbid")
    profile: EquipmentProfile
    channel: MeterChannel
    raw: FiniteFloat = Field(strict=True)
    pulse_count: int | None = Field(default=None, strict=True, ge=0, le=2**53 - 1)

    def convert(self) -> dict:
        if self.channel not in self.profile.flowmeters:
            raise ValueError("Flowmeter channel is not declared")
        result = self.profile.flowmeters[self.channel].convert(self.raw, self.pulse_count)
        return {**result, "channel": self.channel, "profile_fingerprint": self.profile.descriptor()["fingerprint"]}
