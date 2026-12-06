"""Measured heat loss comparison for open and closed thermal screens."""
from pydantic import Field, model_validator

from .light_planning import StrictModel


class ThermalScreen(StrictModel):
    indoor_temp_c: float = Field(ge=-40, le=70)
    outdoor_temp_c: float = Field(ge=-40, le=70)
    open_ua_w_k: float = Field(gt=0, le=1e9)
    closed_ua_w_k: float = Field(gt=0, le=1e9)
    other_heat_loss_kw: float = Field(ge=0, le=1e6)
    heating_capacity_kw: float = Field(ge=0, le=1e6)
    operating_hours: float = Field(ge=0, le=24)
    heating_efficiency_percent: float = Field(gt=0, le=100)
    energy_price_per_kwh: float | None = Field(default=None, ge=0, le=1e9)
    measured_reference: str = Field(min_length=8, max_length=500)

    @model_validator(mode="after")
    def check(self):
        if self.closed_ua_w_k > self.open_ua_w_k:
            raise ValueError("Closed-screen UA cannot exceed open-screen UA for this saving model")
        if self.indoor_temp_c <= self.outdoor_temp_c:
            raise ValueError("Heating comparison requires indoor temperature above outdoor temperature")
        return self


def thermal_screen(r):
    delta = r.indoor_temp_c-r.outdoor_temp_c
    open_heat = r.open_ua_w_k*delta/1000+r.other_heat_loss_kw
    closed_heat = r.closed_ua_w_k*delta/1000+r.other_heat_loss_kw
    saved = open_heat-closed_heat
    fuel_energy = saved*r.operating_hours/(r.heating_efficiency_percent/100)
    return {
        "open_heating_kw":open_heat,"closed_heating_kw":closed_heat,
        "saved_heating_kw":saved,"saved_heating_percent":100*saved/open_heat,
        "saved_delivered_kwh":saved*r.operating_hours,"saved_input_kwh":fuel_energy,
        "saved_cost":fuel_energy*r.energy_price_per_kwh if r.energy_price_per_kwh is not None else None,
        "open_capacity_deficit_kw":max(0,open_heat-r.heating_capacity_kw),
        "closed_capacity_deficit_kw":max(0,closed_heat-r.heating_capacity_kw),
        "capacity_status":"open_sufficient" if open_heat<=r.heating_capacity_kw else
            "closed_sufficient" if closed_heat<=r.heating_capacity_kw else "both_insufficient",
        "source":"https://www.mdpi.com/1996-1073/11/3/578",
        "reference":r.measured_reference,
        "assumption":"equal other heat losses and measured UA for each screen configuration; no partial-position extrapolation",
        "automatic_actuator_commands":[],"field_use_approved":False,
    }
