"""Manual climate snapshot. No device, network, nutrition or actuator integration."""
from datetime import datetime
from pydantic import BaseModel, ConfigDict, Field, model_validator
from .climate_monitor import climate_reading
from .vpd_chart import build_vpd_chart
from .manual_advice import moisture_advice
from .expert import diagnose

class ManualClimateReading(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)
    timestamp: str = Field(min_length=1, max_length=50)
    zone_id: str = Field(min_length=1, max_length=80)
    station_id: str | None = Field(default=None, min_length=1, max_length=80)
    air_temp_c: float = Field(ge=-40, le=70)
    rh_percent: float = Field(ge=0, le=100)
    leaf_temp_c: float | None = Field(default=None, ge=-40, le=70)
    ppfd_umol_m2_s: float | None = Field(default=None, ge=0, le=10000)
    illuminance_lux: float | None = Field(default=None, ge=0, le=300000)
    co2_ppm: float | None = Field(default=None, ge=0, le=10000)
    outside_temp_c: float | None = Field(default=None, ge=-60, le=70)
    outside_rh_percent: float | None = Field(default=None, ge=0, le=100)
    outside_radiation_w_m2: float | None = Field(default=None, ge=0, le=2000)
    wind_m_s: float | None = Field(default=None, ge=0, le=150)
    rootzone_temp_c: float | None = Field(default=None, ge=-40, le=70)
    rootzone_vwc_percent: float | None = Field(default=None, ge=0, le=100)
    crop: str | None = Field(default=None, max_length=80)
    period: str | None = Field(default=None, max_length=10)
    heating_on: bool | None = None
    ventilation_on: bool | None = None
    cooling_on: bool | None = None
    shading_on: bool | None = None
    supplemental_light_on: bool | None = None

    leaf_vpd_target_min_kpa: float | None = Field(default=None, ge=0, le=10)
    leaf_vpd_target_max_kpa: float | None = Field(default=None, ge=0, le=10)
    leaf_vpd_target_reference: str | None = Field(default=None, min_length=8, max_length=500)

    @model_validator(mode="after")
    def check(self):
        if (self.crop is None) != (self.period is None):
            raise ValueError("Crop and day/night period must be selected together")
        if self.crop is not None:
            from .reference_bank import profile
            profile(self.crop)
            if self.period not in ("day", "night"):
                raise ValueError("Select day or night")
        if self.station_id is not None and not self.station_id.strip():
            raise ValueError("Station cannot be blank")
        if not self.zone_id.strip():
            raise ValueError("Zone required")
        t = datetime.fromisoformat(self.timestamp.replace("Z", "+00:00"))
        if t.utcoffset() is None:
            raise ValueError("Timestamp must include UTC offset")
        target = (self.leaf_vpd_target_min_kpa, self.leaf_vpd_target_max_kpa, self.leaf_vpd_target_reference)
        if any(v is not None for v in target):
            if any(v is None for v in target) or self.leaf_temp_c is None:
                raise ValueError("Leaf VPD target needs measured leaf temperature, both bounds and reference")
            if self.leaf_vpd_target_min_kpa >= self.leaf_vpd_target_max_kpa or len(self.leaf_vpd_target_reference.strip()) < 8:
                raise ValueError("Invalid or undocumented target")
        return self

def analyze_manual(r: ManualClimateReading) -> dict:
    data = r.model_dump()
    missing = [key for key, value in data.items() if value is None]
    physics = climate_reading(r.air_temp_c, r.rh_percent, r.leaf_temp_c)
    target = None if r.leaf_vpd_target_min_kpa is None else (r.leaf_vpd_target_min_kpa, r.leaf_vpd_target_max_kpa)
    chart = build_vpd_chart(r.air_temp_c, r.rh_percent, r.leaf_temp_c, target)
    return {
        "decision_support": moisture_advice(r, physics, target),
        "vpd_chart": chart,
        "expert": diagnose(r, physics, chart["conditional_target_rh"]),
        "source": "manual_entry", "reading": data, "physics": physics,
        "missing_optional_fields": missing,
        "inside_minus_outside_temp_c": (r.air_temp_c-r.outside_temp_c if r.outside_temp_c is not None else None),
        "dli_mol_m2_day": None, "forecast": None,
        "limitations": ["DLI requires time-integrated PPFD; lux is not converted without spectral evidence",
                         "Forecast requires adequate timestamped history; this snapshot alone is insufficient",
                         "Outside measurements and equipment states are recorded, not a calibrated simulation"],
        "stored": False, "field_use_approved": False, "automatic_actuator_commands": [],
    }
