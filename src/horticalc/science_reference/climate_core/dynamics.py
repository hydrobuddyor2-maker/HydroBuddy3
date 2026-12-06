"""Conditional two-opening ventilation and lumped climate balance, no hardware commands."""
from math import asin, degrees, expm1, isfinite, radians, sin, sqrt
from typing import Literal

from pydantic import Field, model_validator

from .climate import _svp
from .climate_monitor import climate_reading
from .engineering import humidity_ratio
from .light_planning import StrictModel

VENT_SOURCE = "https://handbook.ashrae.org/handbooks/F25/SI/F25_Ch16/F25_Ch16_si.aspx"
GREENHOUSE_SOURCE = "https://www.mdpi.com/2073-4395/9/11/736"
G = 9.80665


class Opening(StrictModel):
    length_m: float = Field(gt=0, le=10000)
    width_m: float = Field(gt=0, le=100)
    count: int = Field(ge=1, le=10000)
    discharge_coefficient: float = Field(gt=0, le=1)
    max_open_percent: float = Field(ge=0, le=100)
    geometry: Literal["rollup", "hinged"]
    max_angle_deg: float | None = Field(default=None, gt=0, le=90)

    @model_validator(mode="after")
    def check(self):
        if (self.geometry == "hinged") != (self.max_angle_deg is not None):
            raise ValueError("Hinged openings require a measured maximum angle")
        return self

    def throat(self, fraction):
        # Percent of specified allowable travel; hinged geometry uses projected rectangular throat,
        # not end triangles. The measured discharge coefficient includes screen/geometry losses.
        travel = self.max_open_percent * fraction / 100
        geometric = travel if self.geometry == "rollup" else sin(radians(self.max_angle_deg * travel))
        return self.count * self.length_m * self.width_m * geometric

    def position(self, fraction):
        percent = self.max_open_percent * fraction
        return {"travel_percent":percent,"angle_deg":self.max_angle_deg*percent/100 if self.geometry=="hinged" else None,
                "projected_area_m2":self.throat(fraction)}


class VentilationPlan(StrictModel):
    volume_m3: float = Field(gt=0, le=1e8)
    indoor_temp_c: float = Field(ge=-40, le=70)
    outdoor_temp_c: float = Field(ge=-40, le=70)
    wind_m_s: float = Field(ge=0, le=75)
    lower_minus_upper_wind_cp: float = Field(ge=-3, le=3)
    vertical_separation_m: float = Field(ge=0, le=100)
    lower_opening: Opening
    upper_opening: Opening
    desired_airflow_m3_h: float = Field(ge=0, le=1e10)
    coefficients_reference: str = Field(min_length=8, max_length=500)


def vent_plan(r):
    # Signed pressure drives flow; wind and stack may oppose rather than always add.
    mean_k = (r.indoor_temp_c+r.outdoor_temp_c)/2+273.15
    stack = 2*G*r.vertical_separation_m*(r.indoor_temp_c-r.outdoor_temp_c)/mean_k
    wind = r.lower_minus_upper_wind_cp*r.wind_m_s**2
    driving = stack+wind
    velocity = sqrt(abs(driving))

    def flow(fraction):
        a = r.lower_opening.throat(fraction)*r.lower_opening.discharge_coefficient
        b = r.upper_opening.throat(fraction)*r.upper_opening.discharge_coefficient
        return 3600*velocity*a*b/sqrt(a*a+b*b) if a and b else 0.0

    maximum = flow(1)
    feasible = r.desired_airflow_m3_h <= maximum
    fraction = 0.0
    if r.desired_airflow_m3_h > 0 and feasible:
        lo,hi = 0.0,1.0
        for _ in range(60):
            mid=(lo+hi)/2
            if flow(mid)<r.desired_airflow_m3_h:
                lo=mid
            else:
                hi=mid
        fraction=hi
    elif r.desired_airflow_m3_h > 0:
        fraction=1.0
    delivered=flow(fraction)
    return {"lower_opening":r.lower_opening.position(fraction),"upper_opening":r.upper_opening.position(fraction),
            "airflow_m3_h":delivered,"ach":delivered/r.volume_m3,"maximum_airflow_m3_h":maximum,
            "required_airflow_m3_h":r.desired_airflow_m3_h,"unmet_airflow_m3_h":max(0,r.desired_airflow_m3_h-delivered),
            "feasible":feasible,"flow_direction":"lower_to_upper" if driving>0 else "upper_to_lower" if driving<0 else "none",
            "stack_velocity_squared_signed":stack,"wind_velocity_squared_signed":wind,
            "sources":[VENT_SOURCE,GREENHOUSE_SOURCE],"coefficient_reference":r.coefficients_reference,
            "model":"two openings in series; projected throat; fixed relative travel; steady signed wind and stack pressure",
            "field_use_approved":False,"automatic_actuator_commands":[]}


class ClimateForcing(StrictModel):
    duration_minutes: int = Field(ge=1, le=1440)
    outside_temp_c: float = Field(ge=-40, le=70)
    outside_rh_percent: float = Field(ge=0, le=100)
    airflow_m3_h: float = Field(ge=0, le=1e9)
    net_sensible_gain_kw: float = Field(ge=-1e6, le=1e6)
    net_water_vapor_kg_h: float = Field(ge=-1e6, le=1e6)


class ClimateScenario(StrictModel):
    volume_m3: float = Field(gt=0, le=1e8)
    thermal_capacity_kwh_k: float = Field(gt=0, le=1e9)
    envelope_ua_kw_k: float = Field(ge=0, le=1e6)
    pressure_kpa: float = Field(gt=45, le=110)
    indoor_temp_c: float = Field(ge=-40, le=70)
    indoor_rh_percent: float = Field(ge=0, le=100)
    leaf_air_offset_c: float | None = Field(default=None, ge=-20, le=20)
    steps: list[ClimateForcing] = Field(min_length=1, max_length=144)
    calibration_reference: str = Field(min_length=8, max_length=500)

    @model_validator(mode="after")
    def check(self):
        if sum(s.duration_minutes for s in self.steps)>1440:
            raise ValueError("Maximum scenario duration is 24 hours")
        return self


def _advance(state, outside, gain, exchange, capacity, hours):
    # Same exact balance, evaluated without subtracting two large equilibrium
    # terms when the exchange tends to zero.
    x = exchange * hours / capacity
    if x == 0:
        return state + gain * hours / capacity
    fraction = -expm1(-x)
    gain_term = (gain * hours / capacity) * (fraction / x) if x < 1 else gain / exchange * fraction
    return state + (outside - state) * fraction + gain_term


def simulate(r):
    # Constant dry-air mass at the initial measured state; effective heat capacity is calibrated.
    temp=r.indoor_temp_c
    w=humidity_ratio(temp,r.indoor_rh_percent,r.pressure_kpa)
    dry_density=(r.pressure_kpa-_svp(temp)*r.indoor_rh_percent/100)*1000/(287.05*(temp+273.15))
    mass=dry_density*r.volume_m3
    elapsed=0
    rows=[]
    stop=None
    for step in r.steps:
        outside_w=humidity_ratio(step.outside_temp_c,step.outside_rh_percent,r.pressure_kpa)
        flow_kg_h=step.airflow_m3_h*dry_density
        conductance=r.envelope_ua_kw_k+flow_kg_h*1006/3600000
        # Exact solution with piecewise constant inputs; output every minute to detect model limits.
        start_temp,start_w=temp,w
        for minute in range(1,step.duration_minutes+1):
            hours=minute/60
            temp=_advance(start_temp,step.outside_temp_c,step.net_sensible_gain_kw,conductance,r.thermal_capacity_kwh_k,hours)
            w=_advance(start_w,outside_w,step.net_water_vapor_kg_h,flow_kg_h,mass,hours)
            leaf=None if r.leaf_air_offset_c is None else temp+r.leaf_air_offset_c
            if not -40<=temp<=70 or not isfinite(w) or w<0 or (leaf is not None and not -40<=leaf<=70):
                stop={"minute":elapsed+minute,"reason":"state_outside_model_domain"}
                break
            vapor=r.pressure_kpa*w/(.621945+w)
            rh=100*vapor/_svp(temp)
            if rh>100+1e-8:
                stop={"minute":elapsed+minute,"reason":"condensation_model_required"}
                break
            rh=min(100.0,rh)
            if minute==step.duration_minutes or (elapsed+minute)%15==0:
                rows.append({"minute":elapsed+minute,"air_temp_c":temp,"rh_percent":rh,
                             "leaf_temp_c":leaf,**climate_reading(temp,rh,leaf)})
        if stop:
            break
        elapsed+=step.duration_minutes
    return {"series":rows,"completed_minutes":elapsed if stop is None else stop["minute"]-1,
            "termination":stop,"kind":"conditional_piecewise_lumped_heat_and_moisture_balance",
            "reference":r.calibration_reference,"sources":[VENT_SOURCE,GREENHOUSE_SOURCE],
            "assumptions":["constant dry-air mass and effective thermal capacity","piecewise constant weather, flow and net gains",
                           "leaf offset fixed only when supplied","no condensation sink, stops at supersaturation"],
            "field_use_approved":False,"automatic_actuator_commands":[]}
