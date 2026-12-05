"""HydroBuddy tissue-to-solution conversion, ported from hb_tissue_analysis.pas.

Source: 74ea5fe794bfa1595cf661dc75c3917427201153; tissue and commercial formulas use elemental assays.
No nutrient solver, actuator, or automatic prescription is implemented here.
"""

import json
from math import isfinite
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, model_validator

MACRO = ("N", "P", "K", "Mg", "Ca", "S", "Si")
TRACE = ("Fe", "Mn", "Zn", "B", "Cu", "Mo", "Na", "Cl")
ELEMENTS = MACRO + TRACE
COMMERCIAL = ("N_NO3", "N_NH4", "P", "K", "Mg", "Ca", "S", "Fe", "Mn", "Zn", "B", "Cu", "Si", "Mo", "Na", "Cl")
US_GALLON_L = 3.785411784


def reference_profiles() -> dict:
    return json.loads(Path(__file__).with_name("tissue_profiles.json").read_text(encoding="utf-8"))


def _validate_assays(values: dict[str, float | None], keys: tuple[str, ...], percentages: tuple[str, ...]) -> None:
    if set(values) - set(keys):
        raise ValueError("Unknown element")
    if not any(value is not None for value in values.values()):
        raise ValueError("At least one known assay is required")
    for key, value in values.items():
        limit = 100 if key in percentages else 1_000_000
        if value is not None and (not isfinite(value) or not 0 <= value <= limit):
            raise ValueError(f"Invalid elemental assay: {key}")
    fraction = sum(
        value / (100 if key in percentages else 1_000_000) for key, value in values.items() if value is not None
    )
    if fraction > 1.000000000001:
        raise ValueError("Elemental mass fractions exceed 100%")


class TissueRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)
    composition: dict[str, float | None]
    wue_g_dry_per_l: float = Field(gt=0)

    @model_validator(mode="after")
    def validate_assays(self):
        _validate_assays(self.composition, ELEMENTS, MACRO)
        return self


class CommercialRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)
    assay_percent: dict[str, float | None]
    dose: float = Field(ge=0)
    volume_l: float = Field(gt=0)
    dose_unit: str
    assay_basis: str
    density_g_ml: float | None = Field(default=None, gt=0)

    @model_validator(mode="after")
    def validate_assays(self):
        _validate_assays(self.assay_percent, COMMERCIAL, COMMERCIAL)
        if self.dose_unit not in {"g", "mL"} or self.assay_basis not in {"w/w", "w/v"}:
            raise ValueError("Explicit supported dose unit and elemental assay basis required")
        if self.dose_unit == "g" and self.assay_basis != "w/w":
            raise ValueError("Volume-based assay requires a volume dose")
        if self.dose_unit == "mL" and self.assay_basis == "w/w" and self.density_g_ml is None:
            raise ValueError("Liquid mass-percent assay requires measured density")
        if self.density_g_ml is not None and (self.dose_unit != "mL" or self.assay_basis != "w/w"):
            raise ValueError("Density is only used for liquid mass-percent assays")
        return self


def _result(values: dict[str, float | None], method: str) -> dict:
    if any(value is not None and not isfinite(value) for value in values.values()):
        raise ValueError("Calculation exceeds finite numeric range")
    return {
        "method": method,
        "targets_mg_per_l": values,
        "unknown_elements": [key for key, value in values.items() if value is None],
        "field_use_approved": False,
        "automatic_actuator_commands": [],
    }


def calculate_tissue(request: TissueRequest) -> dict:
    """Original HydroBuddy WUE conversion, without early rounding or guessed N forms."""
    values = {}
    for key in ELEMENTS:
        value = request.composition.get(key)
        target_key = "N_total" if key == "N" else key
        values[target_key] = (
            None if value is None else value * (10 if key in MACRO else 0.001) * request.wue_g_dry_per_l
        )
    return _result(values, "hydrobuddy-tissue-wue-dry-mass")


def calculate_commercial(request: CommercialRequest) -> dict:
    """Original percentage/dose conversion with explicit liquid density/basis."""
    mass_or_volume = request.dose * (request.density_g_ml or 1)
    values = {
        key: None
        if request.assay_percent.get(key) is None
        else request.assay_percent[key] * 10 * (mass_or_volume / request.volume_l)
        for key in COMMERCIAL
    }
    nitrate, ammonium = values["N_NO3"], values["N_NH4"]
    # Urea is not a field in the original commercial form. Never infer total N.
    result = _result(values, "hydrobuddy-commercial-elemental-assay")
    result["reported_n_forms_mg_per_l"] = None if nitrate is None or ammonium is None else nitrate + ammonium
    return result
