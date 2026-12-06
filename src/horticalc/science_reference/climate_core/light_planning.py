"""PAR photon accounting for declared interval averages, not an inferred spectrum."""
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, model_validator

APOGEE = "https://www.apogeeinstruments.com/conversion-ppfd-to-lux/"
VTECH = "https://www.pubs.ext.vt.edu/content/pubs_ext_vt_edu/en/SPES/spes-720/spes-720.html"
CAPSICUM = "https://doi.org/10.3389/fenrg.2024.1360536"
# Apogee PPFD-to-lux table. Invert the same coefficient for a consistent round trip.
LUX_PER_PPFD = {"sunlight":54, "cool_white_fluorescent":74, "hps_mogul":82,
                "hps_double_ended":77, "metal_halide":71, "cmh_4200k":65, "cmh_3100k":59}
CROPS = {
    key: {"min":lo, "max":hi, "source":VTECH, "scope":"general extension crop guidance"}
    for key, lo, hi in (("seedlings",5,10), ("lettuce",12,17), ("spinach",14,20),
                       ("basil",15,25), ("tomato",20,30), ("cucumber",20,30), ("zucchini",20,30))
}
for key in ("pepper","eggplant"):
    CROPS[key] = {"min":20,"max":30,"source":CAPSICUM,"scope":"published greenhouse crop range, not cultivar or stage calibration"}

class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)

class LightInterval(StrictModel):
    start_minute: int = Field(ge=0, lt=1440)
    end_minute: int = Field(gt=0, le=1440)
    value: float = Field(ge=0, le=500000)
    unit: Literal["ppfd","lux"]
    spectrum: str | None = None
    measured_lux_per_ppfd: float | None = Field(default=None, gt=0, le=10000)
    calibration_reference: str | None = Field(default=None, min_length=8, max_length=500)

    @model_validator(mode="after")
    def check(self):
        if self.end_minute <= self.start_minute:
            raise ValueError("Interval end must be after start")
        if self.unit == "ppfd":
            if self.value > 10000 or self.spectrum is not None or self.measured_lux_per_ppfd is not None or self.calibration_reference is not None:
                raise ValueError("PPFD needs no spectral conversion; range 0..10000")
        elif self.spectrum == "calibrated":
            if self.measured_lux_per_ppfd is None or not self.calibration_reference or len(self.calibration_reference.strip()) < 8:
                raise ValueError("A measured spectral factor and calibration reference are required")
        elif self.spectrum not in LUX_PER_PPFD or self.measured_lux_per_ppfd is not None or self.calibration_reference is not None:
            raise ValueError("Lux requires a listed source or a measured spectral calibration")
        return self

class LightPlan(StrictModel):
    intervals: list[LightInterval] = Field(min_length=1, max_length=1440)
    measurement_location: Literal["canopy","outdoor"]
    crop: str | None = None
    target_dli: float | None = Field(default=None, gt=0, le=100)
    target_reference: str | None = Field(default=None, min_length=8, max_length=500)
    greenhouse_transmission_percent: float | None = Field(default=None, gt=0, le=100)
    supplemental_ppfd: float | None = Field(default=None, gt=0, le=10000)
    available_lighting_hours: float | None = Field(default=None, ge=0, le=24)

    @model_validator(mode="after")
    def check(self):
        if self.crop is not None and self.crop not in CROPS:
            raise ValueError("Unknown crop light reference")
        if self.target_dli is not None and (not self.target_reference or len(self.target_reference.strip()) < 8):
            raise ValueError("A documented DLI target is required")
        if self.target_dli is None and self.target_reference is not None:
            raise ValueError("Target reference needs target DLI")
        if self.measurement_location == "outdoor" and self.greenhouse_transmission_percent is None:
            raise ValueError("Outdoor light requires measured greenhouse PAR transmission")
        if self.measurement_location == "canopy" and self.greenhouse_transmission_percent is not None:
            raise ValueError("Canopy light must not be reduced by glazing a second time")
        if self.available_lighting_hours is not None and self.supplemental_ppfd is None:
            raise ValueError("Available lighting hours require lamp PPFD")
        return self

def light_capabilities():
    return {"lux_per_ppfd":LUX_PER_PPFD, "conversion_source":APOGEE, "crop_ranges":CROPS,
            "units":{"ppfd":"umol/m2/s","dli":"mol/m2/day"},
            "interval_basis":"user supplied interval mean; missing intervals are unknown"}

def calculate_light(plan: LightPlan):
    rows = []
    coverage = total = 0.0
    prev_end = 0
    transmission = (plan.greenhouse_transmission_percent or 100)/100
    for row in sorted(plan.intervals, key=lambda x:x.start_minute):
        if row.start_minute < prev_end:
            raise ValueError("Overlapping light intervals")
        prev_end = row.end_minute
        factor = None
        if row.unit == "lux":
            factor = row.measured_lux_per_ppfd if row.spectrum == "calibrated" else LUX_PER_PPFD[row.spectrum]
        ppfd = row.value if factor is None else row.value/factor
        if ppfd > 10000:
            raise ValueError("Converted PPFD outside 0..10000")
        minutes = row.end_minute-row.start_minute
        canopy = ppfd*transmission
        integrated = canopy*minutes*60/1e6
        total += integrated
        coverage += minutes
        rows.append({"start_minute":row.start_minute,"end_minute":row.end_minute,
                     "input_value":row.value,"unit":row.unit,"spectrum":row.spectrum,
                     "lux_per_ppfd":factor,"conversion_reference":row.calibration_reference if row.spectrum=="calibrated" else APOGEE if factor else None,
                     "input_ppfd":ppfd,"canopy_ppfd":canopy,"integrated_mol_m2":integrated})
    full = coverage == 1440
    target = plan.target_dli
    reference = CROPS.get(plan.crop)
    # A range does not select a single target for the user.
    deficit = max(0.0,target-total) if full and target is not None else None
    shade = max(0.0,100*(1-target/total)) if full and target is not None and total>0 else None
    hours = deficit/(plan.supplemental_ppfd*0.0036) if deficit is not None and plan.supplemental_ppfd is not None else None
    remaining = max(0.0,deficit-plan.supplemental_ppfd*0.0036*plan.available_lighting_hours) if hours is not None and plan.available_lighting_hours is not None else None
    status = None
    if full and reference:
        status = "below" if total < reference["min"] else "above" if total > reference["max"] else "within"
    return {"intervals":rows,"coverage_percent":coverage/14.4,"missing_minutes":1440-coverage,
            "integrated_partial_mol_m2":total,"dli_mol_m2_day":total if full else None,
            "mean_ppfd_over_recorded_intervals":total*1e6/(coverage*60),
            "crop_reference":reference,"crop_reference_status":status,"target_dli":target,
            "target_reference":plan.target_reference,
            "target_met_percent":100*total/target if full and target is not None else None,
            "deficit_mol_m2_day":deficit,"optical_shade_required_percent":shade,
            "supplemental_hours_required":hours,"remaining_deficit_at_available_hours":remaining,
            "within_available_lighting_hours":hours <= plan.available_lighting_hours if hours is not None and plan.available_lighting_hours is not None else None,
            "conversion_is_spectral_estimate":any(row.unit=="lux" for row in plan.intervals),
            "method":"interval mean PPFD times seconds / 1e6; no extrapolation of gaps",
            "source":VTECH,"field_use_approved":False,"automatic_actuator_commands":[]}
