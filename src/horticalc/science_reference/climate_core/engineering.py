"""Conditional steady-state greenhouse engineering balances, with explicit measured inputs."""
from math import sqrt
from pydantic import Field, model_validator
from .climate import _svp
from .climate_monitor import climate_reading
from .light_planning import StrictModel

SOURCES = {
    "heat":"https://www.dpird.nsw.gov.au/agriculture/horticulture/greenhouse/structures-and-technology/heating",
    "pad":"https://ask.ifas.ufl.edu/publication/ae069",
    "vent":"https://build.openmodelica.org/Documentation/Greenhouses.Flows.HeatAndVapourTransfer.VentilationRates.NaturalVentilationRate_2.html",
    "screen":"https://doi.org/10.3390/s16050690",
    "co2":"https://www.ontario.ca/page/supplemental-carbon-dioxide-greenhouses",
    "water":"https://doi.org/10.3390/horticulturae5010007",
}
R_DRY = 287.05
CP = 1006.0

class GreenhouseBalance(StrictModel):
    volume_m3: float = Field(gt=0, le=1e8)
    floor_area_m2: float = Field(gt=0, le=1e7)
    indoor_temp_c: float = Field(ge=-40, le=70)
    indoor_rh_percent: float = Field(ge=0, le=100)
    outdoor_temp_c: float = Field(ge=-40, le=70)
    outdoor_rh_percent: float = Field(ge=0, le=100)
    pressure_kpa: float = Field(gt=45, le=110)
    leaf_temp_c: float | None = Field(default=None, ge=-40, le=70)
    target_temp_c: float = Field(ge=-20, le=50)
    target_rh_percent: float = Field(ge=1, le=99)
    envelope_ua_w_k: float = Field(ge=0, le=1e9)
    net_sensible_gain_kw: float = Field(ge=-1e6, le=1e6)
    background_airflow_m3_h: float = Field(ge=0, le=1e9)
    moisture_generation_kg_h: float = Field(ge=0, le=1e6)
    dehumidifier_kg_h: float = Field(ge=0, le=1e6)
    # Measured volumetric airflow at a known position and the stated weather conditions.
    calibrated_vent_airflow_full_m3_h: float | None = Field(default=None, gt=0, le=1e9)
    vent_calibration_reference: str | None = Field(default=None, min_length=8, max_length=500)
    max_allowed_open_percent: float | None = Field(default=None, ge=0, le=100)
    fan_capacity_m3_h: float | None = Field(default=None, ge=0, le=1e9)
    pad_efficiency_percent: float | None = Field(default=None, ge=0, le=100)
    outdoor_wetbulb_c: float | None = Field(default=None, ge=-40, le=70)
    heating_efficiency_percent: float | None = Field(default=None, gt=0, le=100)
    fuel_lhv_kwh_per_unit: float | None = Field(default=None, gt=0, le=1e5)
    fuel_price_per_unit: float | None = Field(default=None, ge=0, le=1e9)
    operating_hours: float | None = Field(default=None, ge=0, le=24)
    target_co2_ppm: float | None = Field(default=None, ge=0, le=1500)
    outdoor_co2_ppm: float | None = Field(default=None, ge=0, le=1500)
    net_crop_co2_uptake_kg_h: float | None = Field(default=None, ge=0, le=1e6)

    @model_validator(mode="after")
    def check(self):
        vent = (self.calibrated_vent_airflow_full_m3_h,self.vent_calibration_reference,self.max_allowed_open_percent)
        if any(v is not None for v in vent) and (any(v is None for v in vent) or len(self.vent_calibration_reference.strip())<8):
            raise ValueError("Vent scenario requires measured capacity, reference and safe maximum opening")
        if self.outdoor_wetbulb_c is not None and self.outdoor_wetbulb_c > self.outdoor_temp_c:
            raise ValueError("Wet bulb cannot exceed dry bulb")
        if (self.outdoor_wetbulb_c is None) != (self.pad_efficiency_percent is None):
            raise ValueError("Pad requires measured wet bulb and efficiency")
        if self.pad_efficiency_percent is not None and self.fan_capacity_m3_h is None:
            raise ValueError("Pad requires measured operating airflow")
        co2 = (self.target_co2_ppm,self.outdoor_co2_ppm,self.net_crop_co2_uptake_kg_h)
        if any(v is not None for v in co2) and any(v is None for v in co2):
            raise ValueError("CO2 balance requires all three inputs")
        return self

def humidity_ratio(t,rh,p):
    e = _svp(t)*rh/100
    if e >= p:
        raise ValueError("Vapor pressure exceeds atmospheric pressure")
    return .621945*e/(p-e)

def greenhouse_balance(r: GreenhouseBalance):
    target_w = humidity_ratio(r.target_temp_c,r.target_rh_percent,r.pressure_kpa)
    outside_w = humidity_ratio(r.outdoor_temp_c,r.outdoor_rh_percent,r.pressure_kpa)
    rho_dry = (r.pressure_kpa-_svp(r.target_temp_c)*r.target_rh_percent/100)*1000/(R_DRY*(r.target_temp_c+273.15))
    delta_w = target_w-outside_w
    removal = r.background_airflow_m3_h*rho_dry*delta_w
    residual = r.moisture_generation_kg_h-r.dehumidifier_kg_h-removal
    # Positive residual is moisture that still needs removal. Negative means humidification.
    needed = max(0,residual)/(rho_dry*delta_w) if delta_w>0 else 0.0 if residual<=0 else None
    vent_percent = None
    vent_feasible = None
    if needed is not None and r.calibrated_vent_airflow_full_m3_h is not None:
        # Only a linear measured-capacity scenario, not an actuator angle or universal greenhouse model.
        vent_percent = 100*needed/r.calibrated_vent_airflow_full_m3_h
        vent_feasible = vent_percent <= r.max_allowed_open_percent
    delta_t = r.target_temp_c-r.outdoor_temp_c
    conduction = r.envelope_ua_w_k*delta_t/1000
    q_base = r.background_airflow_m3_h*rho_dry*CP*delta_t/3600000
    # Base-load scenario; the extra vent load is reported separately.
    heat_net = conduction+q_base-r.net_sensible_gain_kw
    heat = max(0,heat_net)
    cool = max(0,-heat_net)
    fuel_rate = heat/(r.heating_efficiency_percent/100)/r.fuel_lhv_kwh_per_unit if r.heating_efficiency_percent and r.fuel_lhv_kwh_per_unit else None
    pad_t = r.outdoor_temp_c-(r.outdoor_temp_c-r.outdoor_wetbulb_c)*r.pad_efficiency_percent/100 if r.pad_efficiency_percent is not None else None
    pad_sensible = r.fan_capacity_m3_h*rho_dry*CP*(r.outdoor_temp_c-pad_t)/3600000 if pad_t is not None else None
    co2_loss = None
    co2_need = None
    if r.target_co2_ppm is not None:
        mol_per_m3 = r.pressure_kpa*1000/(8.314462618*(r.target_temp_c+273.15))
        co2_loss = r.background_airflow_m3_h*mol_per_m3*(r.target_co2_ppm-r.outdoor_co2_ppm)*1e-6*.0440095
        co2_need = max(0,co2_loss+r.net_crop_co2_uptake_kg_h)
    return {
        "physics":climate_reading(r.indoor_temp_c,r.indoor_rh_percent,r.leaf_temp_c),
        "target_humidity_ratio_kg_kg":target_w,"outdoor_humidity_ratio_kg_kg":outside_w,
        "background_ach":r.background_airflow_m3_h/r.volume_m3,
        "background_net_moisture_removal_kg_h":removal,
        "additional_dehumidification_kg_h":max(0,residual),
        "humidification_at_base_airflow_kg_h":max(0,-residual),
        "extra_drying_airflow_m3_h":needed,
        "extra_drying_ach":needed/r.volume_m3 if needed is not None else None,
        "vent_linear_capacity_fraction_percent":vent_percent,
        "within_declared_opening_limit":vent_feasible,
        "vent_model":"linear capacity scenario at matching measured weather, not calibrated actuator geometry",
        "conduction_heat_loss_kw":conduction,"background_vent_sensible_heat_loss_kw":q_base,
        "extra_drying_vent_sensible_load_kw":needed*rho_dry*CP*delta_t/3600000 if needed is not None else None,
        "base_sensible_heating_kw":heat,"base_sensible_cooling_kw":cool,
        "base_heating_kcal_h":heat*3600/4.184,
        "base_heating_kwh":heat*r.operating_hours if r.operating_hours is not None else None,
        "fuel_units_per_hour":fuel_rate,
        "fuel_cost_for_hours":fuel_rate*r.operating_hours*r.fuel_price_per_unit if fuel_rate is not None and r.operating_hours is not None and r.fuel_price_per_unit is not None else None,
        "pad_supply_temperature_c":pad_t,"pad_air_sensible_temperature_reduction_kw":pad_sensible,
        "co2_background_exchange_kg_h":co2_loss,"co2_balance_supply_kg_h":co2_need,
        "sources":SOURCES,"limitations":["steady state conditional scenario, not dynamic forecast",
        "heat is sensible only; latent, floor, radiation and gains must be supplied or evaluated separately",
        "ventilation and pad flows depend on measured equipment and actual weather",
        "CO2 result is a mass balance, not an exposure or injection authorization"],
        "field_use_approved":False,"automatic_actuator_commands":[]
    }
