"""Recipe scaling and composition-based stock preparation suggestions."""

from __future__ import annotations

import hashlib
import json
import math
from itertools import combinations
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, FiniteFloat, field_validator, model_validator

from . import stock_solubility
from .chemistry import ALLOWED_TARGET_KEYS
from .core import compute_solution, normalize_water_profile
from .data_io import Fertilizer
from .injection_equipment import EquipmentProfile
from .material_quality import (
    assay_fingerprint,
    audit_material,
    catalogue_reference_material,
    material_family,
    new_custom_catalogue_id,
    validate_assay_mass,
)
from .measured_water import shrink_bracket
from .solution_chemistry import source_water_chemistry
from .solution_equilibrium import DeliveryError, solve
from .solution_temperature import temperature_supported
from .solver_history import snapshot_fingerprint
from .stock_chemistry import (
    InventoryChemistryEvidence,
    StockChemistryPoint,
    assess_recipe_inventory,
    assess_stock_points,
    derive_complete_mix_evidence,
)
from .stock_solubility import screen_stock_solubility, screen_stock_temperature_range
from .validation import non_negative_float, positive_float
from .water_evidence import WaterValue, parse_water_value, validate_water_values

PREPARATION_TEMPERATURE_C = 25.0
TankId = Literal["A", "B", "C", "D", "E", "F", "G", "H", "I", "J", "K", "L"]
Assignment = TankId | Literal["separate"] | None
MaterialName = Annotated[str, Field(min_length=1, max_length=200)]


class PumpOperatingPoint(BaseModel):
    """Declared flow range at the calibrated operating pressure, not a pump curve."""

    model_config = ConfigDict(extra="forbid")
    min_flow_l_per_h: FiniteFloat = Field(ge=0)
    max_flow_l_per_h: FiniteFloat = Field(gt=0)
    calibrated_pressure_bar: FiniteFloat = Field(ge=0)
    operating_pressure_bar: FiniteFloat = Field(ge=0)
    available_liters: FiniteFloat | None = Field(default=None, ge=0)

    @model_validator(mode="after")
    def validate_flow_range(self):
        if self.min_flow_l_per_h > self.max_flow_l_per_h:
            raise ValueError("Pump minimum flow exceeds maximum flow")
        return self


class InjectionSettings(BaseModel):
    """Optional delivery planning inputs, never persisted as a recipe modification."""

    model_config = ConfigDict(extra="forbid")
    flow_basis: Literal["carrier", "final"]
    flow_l_per_h: FiniteFloat = Field(gt=0)
    pumps: dict[TankId | Literal["direct"], PumpOperatingPoint] = Field(default_factory=dict, max_length=13)
    simultaneous_max_flow_l_per_h: FiniteFloat | None = Field(default=None, gt=0)
    equipment_profile: EquipmentProfile | None = None


class StockWater(BaseModel):
    model_config = ConfigDict(extra="forbid")
    mg_per_l: dict[str, WaterValue] = Field(default_factory=dict, max_length=256)
    ro_mg_per_l: dict[str, WaterValue] | None = Field(
        default=None, max_length=256, exclude_if=lambda value: value is None
    )
    osmosis_percent: FiniteFloat = Field(default=0, ge=0, le=100)

    @field_validator("mg_per_l", "ro_mg_per_l")
    @classmethod
    def validate_water(cls, values: dict[str, WaterValue] | None) -> dict[str, WaterValue] | None:
        return None if values is None else validate_water_values(values)


class TemperatureRange(BaseModel):
    """User-entered liquid temperatures; no ambient-to-liquid prediction."""

    model_config = ConfigDict(extra="forbid")
    temperature_c: FiniteFloat | None = Field(default=None, exclude_if=lambda value: value is None)
    temperature_min_c: FiniteFloat | None = Field(default=None, exclude_if=lambda value: value is None)
    temperature_max_c: FiniteFloat | None = Field(default=None, exclude_if=lambda value: value is None)
    chemistry_evidence: InventoryChemistryEvidence | None = Field(default=None, exclude_if=lambda value: value is None)

    @model_validator(mode="after")
    def validate_temperature_order(self):
        values = (self.temperature_min_c, self.temperature_c, self.temperature_max_c)
        known = [value for value in values if value is not None]
        if known != sorted(known):
            raise ValueError("Temperature must satisfy minimum <= current <= maximum")
        return self


class PreparedStock(BaseModel):
    """Declared existing stock: canonical product g/L or mL/L, not elemental ppm."""

    model_config = ConfigDict(extra="forbid")
    available_liters: FiniteFloat = Field(ge=0)
    actual_liters: FiniteFloat | None = Field(default=None, ge=0, exclude_if=lambda value: value is None)
    amounts_per_l: dict[MaterialName, Annotated[FiniteFloat, Field(gt=0)]] = Field(min_length=1, max_length=1000)


class StockTank(TemperatureRange):
    role: Literal["fertilizer", "micronutrient", "acid", "organic", "other", "inactive"] = Field(
        default="fertilizer", exclude_if=lambda value: value == "fertilizer"
    )
    prepared: PreparedStock | None = Field(default=None, exclude_if=lambda value: value is None)
    liters: FiniteFloat = Field(default=1, gt=0)
    factor: FiniteFloat = Field(default=100, gt=1)
    injection_flow_l_per_h: FiniteFloat | None = Field(default=None, gt=0, exclude_if=lambda value: value is None)
    preparation_water_mass_kg: FiniteFloat | None = Field(default=None, gt=0, exclude_if=lambda value: value is None)
    preparation_water_liters: FiniteFloat | None = Field(default=None, gt=0, exclude_if=lambda value: value is None)

    @model_validator(mode="after")
    def validate_preparation_water_measurements(self):
        if self.prepared is not None and self.prepared.available_liters > self.liters:
            raise ValueError("Available stock exceeds configured tank volume")
        if self.prepared is not None and self.prepared.actual_liters is not None:
            if self.prepared.actual_liters > self.liters:
                raise ValueError("Actual stock exceeds configured tank volume")
            if self.prepared.available_liters > self.prepared.actual_liters:
                raise ValueError("Available stock exceeds actual stock volume")
        if self.preparation_water_mass_kg is not None and self.preparation_water_liters is not None:
            density = self.preparation_water_mass_kg / self.preparation_water_liters
            # Broad input consistency guard for the mineral-free stock-water assumption.
            # Pure water at 15–40 C is about 0.9922–0.9991 kg/L (OpenStax Chemistry 2e, Appendix E).
            # This 5% band allows ordinary measuring/rounding error; it is not a density model.
            if not 0.95 <= density <= 1.05:
                raise ValueError("Preparation water mass and volume disagree; check kg and L (expected 0.95–1.05 kg/L)")
        return self


class AcidProduct(BaseModel):
    """Declared water pretreatment at an explicit residual alkalinity endpoint."""

    model_config = ConfigDict(extra="forbid")
    chemical: Literal["HNO3", "H2SO4", "H3PO4"]
    concentration_wt_percent: FiniteFloat = Field(gt=0, le=100)
    density_g_ml: FiniteFloat = Field(gt=0)

    def assay(self, mm):
        form, ion, mass = {
            "HNO3": ("NO3", "N", 63.012),
            "H2SO4": ("SO4", "SO4", 98.079),
            "H3PO4": ("P2O5", "P2O5", 2 * 97.994),
        }[self.chemical]
        return {form: self.concentration_wt_percent / 100 * mm[ion] / mass}

    @property
    def family_id(self):
        return {"HNO3": "nitric_acid", "H2SO4": "sulfuric_acid", "H3PO4": "phosphoric_acid"}[self.chemical]

    def matching_product(self, fertilizers, mm):
        ((form, expected),) = self.assay(mm).items()
        for product in fertilizers.values():
            if (
                (
                    product.catalogue_id in {"fert-0026", "fert-0027", "fert-0028", "fert-0029"}
                    or (product.family_id == self.family_id and product.solver_max_dose_per_l == 0)
                )
                and product.liquid
                and self.density_g_ml is not None
                and math.isclose(product.weight_factor, self.density_g_ml, rel_tol=1e-6)
                and math.isclose(product.comp.get(form, 0), expected, rel_tol=1e-4)
                and not any(value for key, value in product.comp.items() if key != form)
            ):
                return product.name
        return None

    def catalogue_material(self, mm):
        """Nominal declared aqueous acid assay, not independent chemical identity evidence."""
        if self.density_g_ml is None:
            raise ValueError("Product density is required for a liquid catalogue entry")
        comp = self.assay(mm)
        validate_assay_mass(comp, mm)
        return Fertilizer(
            name=f"{self.chemical} {self.concentration_wt_percent!r}% ({self.density_g_ml!r} g/mL)",
            liquid=True,
            weight_factor=self.density_g_ml,
            comp=comp,
            solver_max_dose_per_l=0,
            family_id=self.family_id,
            label_source="User-declared acid identity, mass concentration and liquid density; nominal assay",
            catalogue_id=new_custom_catalogue_id(),
        )

    def product_report(self, mm, moles, delivered_fraction, final_liters):
        element, molar_mass = {"HNO3": ("N", 63.012), "H2SO4": ("S", 98.079), "H3PO4": ("P", 97.994)}[self.chemical]
        active_g = moles * molar_mass
        product_g = active_g / (self.concentration_wt_percent / 100)
        product_ml = product_g / self.density_g_ml if self.density_g_ml is not None else None
        if not math.isfinite(product_g) or (product_ml is not None and not math.isfinite(product_ml)):
            raise DeliveryError("acid_product_out_of_numeric_range", "Acid product amount is outside numeric range")
        return {
            "chemical": self.chemical,
            "product_declaration": {
                "chemical": self.chemical,
                "concentration_wt_percent": self.concentration_wt_percent,
                "density_g_ml": self.density_g_ml,
            },
            "estimated_product_g": product_g,
            "estimated_product_ml": product_ml,
            "delivered_product_ml": product_ml * delivered_fraction if product_ml is not None else None,
            "element": element,
            "estimated_final_mg_l": moles * mm[element] * 1000 * delivered_fraction / final_liters,
        }


class WaterAcidAdvice(AcidProduct):
    water_liters: FiniteFloat = Field(gt=0)
    alkalinity_meq_l: FiniteFloat = Field(ge=0)
    residual_meq_l: FiniteFloat = Field(ge=0)

    def estimate(self, mm, delivered_fraction, final_liters):
        equivalents = 2 if self.chemical == "H2SO4" else 1
        moles = max(0, self.alkalinity_meq_l - self.residual_meq_l) * self.water_liters / (1000 * equivalents)
        return {
            **self.product_report(mm, moles, delivered_fraction, final_liters),
            "basis": "water_pretreatment_residual_alkalinity",
        }


class SupplementalAcidProduct(BaseModel):
    """Nominal product for manual fixed-dose accounting, not an ionic identity certificate."""

    model_config = ConfigDict(extra="forbid")
    chemical: Literal["C6H8O7", "urea_sulfuric"]
    concentration_wt_percent: FiniteFloat | None = Field(default=None, gt=0, le=100)
    citric_form: Literal["anhydrous", "monohydrate", "solution"] | None = None
    density_g_ml: FiniteFloat | None = Field(default=None, gt=0)
    nitrogen_wt_percent: FiniteFloat | None = Field(default=None, gt=0, le=100)
    sulfur_wt_percent: FiniteFloat | None = Field(default=None, gt=0, le=100)

    @property
    def liquid(self):
        return self.chemical == "urea_sulfuric" or self.citric_form == "solution"

    @model_validator(mode="after")
    def validate_product(self):
        if self.chemical == "C6H8O7":
            if self.citric_form is None or self.concentration_wt_percent is None:
                raise ValueError("Citric product form and mass percentage required")
            if self.nitrogen_wt_percent is not None or self.sulfur_wt_percent is not None:
                raise ValueError("Citric acid does not declare nitrogen or sulfur")
        else:
            if self.nitrogen_wt_percent is None or self.sulfur_wt_percent is None:
                raise ValueError("Urea-sulfuric nitrogen and sulfur mass percentages required")
            if self.nitrogen_wt_percent / 100 * 60.056 / 28.014 + self.sulfur_wt_percent / 100 * 98.079 / 32.06 > 1:
                raise ValueError("Urea nitrogen and sulfuric sulfur exceed product mass")
        if self.liquid != (self.density_g_ml is not None):
            raise ValueError("Liquid products require density; solids use mass")
        return self

    @property
    def family_id(self):
        return "citric_acid" if self.chemical == "C6H8O7" else "urea_sulfuric"

    def material_name(self):
        if self.chemical == "C6H8O7":
            name = f"C6H8O7 {self.citric_form} {self.concentration_wt_percent!r}%"
        else:
            name = f"Urea-sulfuric N {self.nitrogen_wt_percent!r}% S {self.sulfur_wt_percent!r}%"
        return f"{name} ({self.density_g_ml!r} g/mL)" if self.liquid else name

    def assay(self, mm):
        if self.chemical == "C6H8O7":
            return {"NO3": 0.0, "NH4": 0.0, "UREA": 0.0, "P2O5": 0.0, "SO4": 0.0}
        return {"UREA": self.nitrogen_wt_percent / 100, "SO4": self.sulfur_wt_percent / 100 * mm["SO4"] / mm["S"]}

    def matching_product(self, fertilizers, mm):
        name = self.material_name()
        material = fertilizers.get(name)
        if material is None:
            return None
        expected = {key: value for key, value in self.assay(mm).items() if value}
        actual = {key: value for key, value in material.comp.items() if value}
        if (
            material.family_id == self.family_id
            and material.solver_max_dose_per_l == 0
            and material.liquid == self.liquid
            and math.isclose(material.weight_factor, self.density_g_ml or 1, rel_tol=1e-8)
            and actual.keys() == expected.keys()
            and all(math.isclose(actual[key], value, rel_tol=1e-8) for key, value in expected.items())
        ):
            return name
        return None

    def catalogue_material(self, mm):
        comp = self.assay(mm)
        validate_assay_mass(comp, mm)
        return Fertilizer(
            name=self.material_name(),
            liquid=self.liquid,
            weight_factor=self.density_g_ml or 1,
            comp=comp,
            solver_max_dose_per_l=0,
            family_id=self.family_id,
            label_source="User-confirmed nominal acid product; full ionic identity and compatibility not certified",
            catalogue_id=new_custom_catalogue_id(),
        )


class UreaSulfuricEndpoint(BaseModel):
    """Declared product-specific endpoint dose for the same source water and target."""

    model_config = ConfigDict(extra="forbid")
    product_g_per_l_water: FiniteFloat = Field(ge=0)
    nitrogen_wt_percent: FiniteFloat = Field(gt=0, le=100)
    sulfur_wt_percent: FiniteFloat = Field(gt=0, le=100)
    inlet_ph: FiniteFloat = Field(ge=0, le=14)
    target_ph: FiniteFloat = Field(gt=0, lt=14)
    temperature_c: FiniteFloat
    alkalinity_mg_l_as_caco3: FiniteFloat = Field(ge=0)

    @model_validator(mode="after")
    def validate_assay(self):
        if self.nitrogen_wt_percent / 100 * 60.056 / 28.014 + self.sulfur_wt_percent / 100 * 98.079 / 32.06 > 1:
            raise ValueError("Urea nitrogen and sulfuric sulfur exceed product mass")
        if self.target_ph > self.inlet_ph:
            raise ValueError("Acid endpoint cannot raise pH")
        return self


class IrrigationAcidAdvice(AcidProduct):
    chemical: Literal["HNO3", "H2SO4", "H3PO4", "C6H8O7", "urea_sulfuric"]
    concentration_wt_percent: FiniteFloat | None = Field(
        default=None, gt=0, le=100, exclude_if=lambda value: value is None
    )
    citric_form: Literal["anhydrous", "monohydrate", "solution"] | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    urea_sulfuric_endpoint: UreaSulfuricEndpoint | None = Field(default=None, exclude_if=lambda value: value is None)
    density_g_ml: FiniteFloat | None = Field(default=None, gt=0, exclude_if=lambda value: value is None)
    target_ph: FiniteFloat = Field(gt=0, lt=14)
    water_temperature_c: FiniteFloat | None = Field(default=None, exclude_if=lambda value: value is None)
    water_temperature_source: Literal["approximate", "measured"] | None = Field(
        default=None, exclude_if=lambda value: value is None
    )

    @model_validator(mode="after")
    def validate_temperature_source(self):
        if self.water_temperature_source is not None and self.water_temperature_c is None:
            raise ValueError("Temperature source requires a declared water temperature")
        if self.chemical != "urea_sulfuric" and self.concentration_wt_percent is None:
            raise ValueError("Acid mass percentage is required")
        if self.chemical == "C6H8O7" and self.citric_form is None:
            raise ValueError("Citric product form is required")
        if self.chemical == "C6H8O7" and self.citric_form != "solution" and self.density_g_ml is not None:
            raise ValueError("Solid citric acid is measured by mass, not liquid volume")
        return self

    def supplemental_product(self):
        if self.chemical == "C6H8O7":
            if self.citric_form == "solution" and self.density_g_ml is None:
                return None
            return SupplementalAcidProduct(
                chemical=self.chemical,
                citric_form=self.citric_form,
                concentration_wt_percent=self.concentration_wt_percent,
                density_g_ml=self.density_g_ml,
            )
        if self.chemical == "urea_sulfuric" and self.urea_sulfuric_endpoint and self.density_g_ml is not None:
            return SupplementalAcidProduct(
                chemical=self.chemical,
                density_g_ml=self.density_g_ml,
                nitrogen_wt_percent=self.urea_sulfuric_endpoint.nitrogen_wt_percent,
                sulfur_wt_percent=self.urea_sulfuric_endpoint.sulfur_wt_percent,
            )
        return None

    def matching_product(self, fertilizers, mm):
        if self.chemical in {"C6H8O7", "urea_sulfuric"}:
            product = self.supplemental_product()
            return product.matching_product(fertilizers, mm) if product else None
        return super().matching_product(fertilizers, mm)

    def transfer_report(self, product_g, product_ml, fraction=1):
        product = self.supplemental_product()
        if product is None:
            return {"delivered_product_ml": None, "transfer_available": False}
        amount = product_ml if product.liquid else product_g
        return {
            "product_declaration": product.model_dump(exclude_none=True),
            "delivered_product_ml": amount * fraction if product.liquid else None,
            "delivered_recipe_amount": amount * fraction,
            "delivered_recipe_unit": "mL" if product.liquid else "g",
            "transfer_available": True,
        }

    def product_report(self, mm, moles, delivered_fraction, final_liters):
        if self.chemical != "C6H8O7":
            return super().product_report(mm, moles, delivered_fraction, final_liters)
        formula_mass = 210.139 if self.citric_form == "monohydrate" else 192.124
        product_g = moles * formula_mass / (self.concentration_wt_percent / 100)
        product_ml = product_g / self.density_g_ml if self.density_g_ml is not None else None
        if not math.isfinite(product_g) or (product_ml is not None and not math.isfinite(product_ml)):
            raise DeliveryError("acid_product_out_of_numeric_range", "Acid product amount is outside numeric range")
        return {
            "chemical": self.chemical,
            "citric_form": self.citric_form,
            "estimated_product_g": product_g,
            "estimated_product_ml": product_ml,
            **self.transfer_report(product_g, product_ml, delivered_fraction),
            "element": "C",
            "estimated_final_mg_l": moles * 6 * mm["C"] * 1000 * delivered_fraction / final_liters,
            "nutrient_additions_mg_l": {"N_total": 0.0, "P": 0.0, "S": 0.0},
        }

    def _urea_endpoint_dose(self, source, temperature, mm):
        endpoint = self.urea_sulfuric_endpoint
        if endpoint is None:
            raise DeliveryError("urea_sulfuric_endpoint_required", "Product-specific acid endpoint data required")
        if self.target_ph == source["measured_ph"]:
            return 0.0
        alk = source.get("alkalinity_eq_per_kg_water")
        if (
            source.get("alkalinity_basis") != "total_alkalinity"
            or alk is None
            or not math.isclose(
                alk * source["derived_evidence"]["solvent_kg_per_l"] * 500 * mm["CaCO3"],
                endpoint.alkalinity_mg_l_as_caco3,
                rel_tol=1e-4,
                abs_tol=0.01,
            )
            or not math.isclose(endpoint.inlet_ph, source["measured_ph"], abs_tol=1e-6)
            or not math.isclose(endpoint.target_ph, self.target_ph, abs_tol=1e-6)
            or not math.isclose(endpoint.temperature_c, temperature, abs_tol=1e-6)
            or endpoint.product_g_per_l_water <= 0
        ):
            raise DeliveryError("urea_sulfuric_endpoint_mismatch", "Endpoint evidence does not match source and target")
        return endpoint.product_g_per_l_water

    def _urea_report(self, source, temperature, carrier_liters, final_liters, carrier_pool_liters, mm):
        dose = self._urea_endpoint_dose(source, temperature, mm)
        treated = carrier_liters
        if carrier_pool_liters is not None and self.density_g_ml is not None:
            treated = carrier_pool_liters / (1 + dose / self.density_g_ml / 1000)
        product_g = dose * treated
        product_ml = product_g / self.density_g_ml if self.density_g_ml is not None else None
        if not math.isfinite(product_g) or (product_ml is not None and not math.isfinite(product_ml)):
            raise DeliveryError("acid_product_out_of_numeric_range", "Acid product amount is outside numeric range")
        endpoint = self.urea_sulfuric_endpoint
        n = product_g * endpoint.nitrogen_wt_percent * 10 / final_liters
        sulfur = product_g * endpoint.sulfur_wt_percent * 10 / final_liters
        return treated, {
            "chemical": self.chemical,
            "estimated_product_g": product_g,
            "estimated_product_ml": product_ml,
            **self.transfer_report(product_g, product_ml),
            "element": "N",
            "estimated_final_mg_l": n,
            "nutrient_additions_mg_l": {"N_UREA": n, "N_total": n, "S": sulfur},
        }

    def plan(
        self,
        water,
        state,
        fertilizers,
        mm,
        carrier_liters,
        final_liters,
        *,
        nutrient_targets=None,
        final=None,
        carrier_pool_liters=None,
        temperature_policy="research_range",
    ):
        evidence = state.chemistry_evidence.model_dump() if state and state.chemistry_evidence else {}
        declared_temperature = self.water_temperature_c
        temperature_source = self.water_temperature_source or "approximate"
        if declared_temperature is None:
            declared_temperature = state.temperature_c if state and temperature_policy != "fixed_25" else None
            temperature_source = "carrier_declared" if declared_temperature is not None else "reference"
        temperature = 25.0 if declared_temperature is None else declared_temperature
        report = {
            "basis": (
                "carrier_water_before_fertilizers_closed_at_25c"
                if temperature == 25
                else "carrier_water_before_fertilizers_closed_temperature_estimate"
            )
            if self.chemical != "urea_sulfuric"
            else "product_specific_water_endpoint_before_fertilizers",
            "model_temperature_c": temperature,
            "temperature_assumed": declared_temperature is None,
            "temperature_source": temperature_source,
            "chemical": self.chemical,
            "carrier_liters": carrier_liters,
            "final_liters": final_liters,
            "target_ph": self.target_ph,
            "measured_inlet_ph": evidence.get("measured_ph"),
            "hardware_command": False,
        }
        if not temperature_supported(temperature):
            return {**report, "status": "unavailable", "reason": "temperature_out_of_model_range"}
        calc = compute_solution(
            {"liters": carrier_liters, "fertilizers": []},
            fertilizers,
            mm,
            water.mg_per_l,
            osmosis_percent=water.osmosis_percent,
            ro_water_mg_l=water.ro_mg_per_l,
        )
        source = source_water_chemistry(
            calc, mm, evidence, temperature_c=temperature, allow_bicarbonate_approximation=True
        )
        if source.get("status") != "calculated":
            return {
                **report,
                "status": "unavailable",
                "reason": source.get("reason") or source.get("missing") or source["status"],
            }
        if self.target_ph > source["measured_ph"]:
            return {**report, "status": "unavailable", "reason": "acid_cannot_raise_ph"}
        solvent_per_liter = source["derived_evidence"]["solvent_kg_per_l"]
        treated_liters = carrier_liters
        try:
            if self.chemical == "urea_sulfuric":
                treated_liters, product = self._urea_report(
                    source, temperature, carrier_liters, final_liters, carrier_pool_liters, mm
                )
                solvent_mass = treated_liters * solvent_per_liter
                moles = 0.0  # Endpoint dose is expressed as product mass, not inferred acid moles.
            else:
                molal = self.acid_molal(source, temperature, self.chemical)
                if carrier_pool_liters is not None and self.density_g_ml is not None:
                    unit_dose = self.product_report(mm, molal * solvent_per_liter, 1, 1)["estimated_product_ml"]
                    treated_liters = carrier_pool_liters / (1 + unit_dose / 1000)
                solvent_mass = treated_liters * solvent_per_liter
                moles = molal * solvent_mass
                product = self.product_report(mm, moles, 1, final_liters)
        except DeliveryError as exc:
            return {**report, "status": "unavailable", "reason": exc.code}
        except (OverflowError, ZeroDivisionError):
            return {**report, "status": "unavailable", "reason": "acid_product_out_of_numeric_range"}
        report = {
            **report,
            **product,
            "status": "estimated",
            "estimated_product_liters": (
                product["estimated_product_ml"] / 1000 if product["estimated_product_ml"] is not None else None
            ),
            "estimated_treated_water_liters": treated_liters,
            "volume_basis": (
                "solid_displacement_not_modelled"
                if self.chemical == "C6H8O7" and self.citric_form != "solution"
                else "additive_volume_estimate"
            ),
            "acid_demand_basis": "product_specific_endpoint" if self.chemical == "urea_sulfuric" else "equilibrium",
            "alkalinity_basis": source["alkalinity_basis"],
            "water_alkalinity_mg_l_as_caco3": (
                source["alkalinity_eq_per_kg_water"] * solvent_per_liter * 500 * mm["CaCO3"]
                if source["alkalinity_eq_per_kg_water"] is not None
                else None
            ),
            "density_g_ml": self.density_g_ml,
            "matched_solver_product": self.matching_product(fertilizers, mm),
            "unknown_water_components": source["unknown_water_components"],
        }
        if nutrient_targets and final is not None:
            report["nutrient_comparison"] = self.compare_nutrients(
                source,
                temperature,
                solvent_mass,
                final_liters,
                mm,
                nutrient_targets,
                final,
                moles,
                water_scale=treated_liters / carrier_liters,
            )
        return report

    def acid_molal(self, source, temperature, chemical):
        """Use one equilibrium calculation for selected and alternative acid chemistry."""
        if self.target_ph == source["measured_ph"]:
            return 0.0
        basis = {"HNO3": "NO3-", "H2SO4": "SO4-2", "H3PO4": "PO4-3", "C6H8O7": "Citrate-3"}[chemical]
        totals = source["model_totals_mol_per_kg_water"]

        def gap(molal):
            amended = {**totals, basis: totals.get(basis, 0) + molal}
            return (
                source["residual_charge_eq"] - solve(amended, self.target_ph, temperature_c=temperature).charge_balance
            )

        lo, hi = 0.0, 1e-6
        low_gap = gap(lo)
        if low_gap > 0:
            raise DeliveryError("inconsistent_charge", "Initial water inventory requires review")
        while (high_gap := gap(hi)) < 0:
            hi *= 2
            if hi > 0.1:
                raise DeliveryError("outside_model_domain", "Acid demand exceeds the dilute model")
        lo, hi = shrink_bracket(gap, lo, low_gap, hi, high_gap, width=1e-12)
        return (lo + hi) / 2

    def compare_nutrients(
        self, source, temperature, solvent_mass, final_liters, mm, targets, final, selected_moles, *, water_scale=1.0
    ):
        """Compare nutrient budgets for the same treated water mass before fertilizer re-optimization."""
        rows = []

        def nutrient_rows(additions):
            nutrients = {}
            for key, addition in additions.items():
                target = targets.get(key)
                water = final["water_elements_mg_per_l"].get(key, 0.0) * water_scale
                known = final["water_elements_verified_mg_per_l"].get(key) is not None
                total = water + addition
                excess = None if target is None else max(0.0, total - target)
                nutrients[key] = {
                    "target_mg_per_l": target,
                    "water_known_mg_per_l": water,
                    "water_complete": known,
                    "acid_mg_per_l": addition,
                    "water_plus_acid_known_mg_per_l": total,
                    "excess_mg_per_l": excess if known or excess else None,
                    "remaining_need_mg_per_l": max(0.0, target - total) if known and target is not None else None,
                }
            return nutrients

        def status(nutrients, *, review=False):
            exceeds = any(
                (row["excess_mg_per_l"] or 0) > 1e-9 * max(1.0, row["target_mg_per_l"] or 0)
                for row in nutrients.values()
            )
            declared = [row for row in nutrients.values() if row["target_mg_per_l"] is not None]
            complete = bool(declared) and all(row["water_complete"] for row in declared)
            return "excess" if exceeds else "within_targets" if complete and not review else "needs_review"

        for chemical, element, keys, mass in (
            ("HNO3", "N", ("N_NO3", "N_total"), 63.012),
            ("H2SO4", "S", ("S",), 98.079),
            ("H3PO4", "P", ("P",), 97.994),
        ):
            try:
                moles = (
                    selected_moles
                    if chemical == self.chemical
                    else self.acid_molal(source, temperature, chemical) * solvent_mass
                )
            except DeliveryError as exc:
                rows.append({"chemical": chemical, "status": "unavailable", "reason": exc.code})
                continue
            addition = moles * mm[element] * 1000 / final_liters
            nutrients = nutrient_rows(dict.fromkeys(keys, addition))
            rows.append(
                {
                    "chemical": chemical,
                    "status": status(nutrients),
                    "nutrients": nutrients,
                    "pure_acid_g": moles * mass,
                }
            )
        # Citrate adds no N/P/S, but its ligand and compatibility still require review.
        try:
            citrate_moles = (
                selected_moles
                if self.chemical == "C6H8O7"
                else self.acid_molal(source, temperature, "C6H8O7") * solvent_mass
            )
            nutrients = nutrient_rows(dict.fromkeys(("N_NO3", "N_total", "N_UREA", "P", "S"), 0.0))
            rows.append(
                {
                    "chemical": "C6H8O7",
                    "status": status(nutrients, review=True),
                    "nutrients": nutrients,
                    "pure_anhydrous_g": citrate_moles * 192.124,
                    "organic_carbon_mg_per_l": citrate_moles * 6 * mm["C"] * 1000 / final_liters,
                    "reason": "organic_ligand_compatibility_review",
                }
            )
        except DeliveryError as exc:
            rows.append({"chemical": "C6H8O7", "status": "unavailable", "reason": exc.code})
        try:
            dose = self._urea_endpoint_dose(source, temperature, mm)
            endpoint = self.urea_sulfuric_endpoint
            product_g = dose * solvent_mass / source["derived_evidence"]["solvent_kg_per_l"]
            additions = {
                "N_UREA": product_g * endpoint.nitrogen_wt_percent * 10 / final_liters,
                "N_total": product_g * endpoint.nitrogen_wt_percent * 10 / final_liters,
                "S": product_g * endpoint.sulfur_wt_percent * 10 / final_liters,
            }
            nutrients = nutrient_rows(additions)
            rows.append(
                {
                    "chemical": "urea_sulfuric",
                    "status": status(nutrients, review=True),
                    "nutrients": nutrients,
                    "estimated_product_g": product_g,
                    "reason": "product_specific_endpoint",
                }
            )
        except DeliveryError as exc:
            rows.append({"chemical": "urea_sulfuric", "status": "unavailable", "reason": exc.code})
        return {
            "basis": "known_water_plus_acid_before_fertilizer_reoptimization",
            "comparison_water_liters": solvent_mass / source["derived_evidence"]["solvent_kg_per_l"],
            "water_budget": nutrient_rows(dict.fromkeys(sorted(targets), 0.0)),
            "candidates": rows,
            "preferred_candidates": [row["chemical"] for row in rows if row["status"] == "within_targets"],
        }


class PreparationECMeasurements(BaseModel):
    """Optional operator-entered EC, explicitly referenced to 25 °C."""

    model_config = ConfigDict(extra="forbid")
    preparation_fingerprint: str = Field(pattern=r"^[a-f0-9]{64}$")
    values_mS_cm_at_25: dict[TankId | Literal["final"], Annotated[FiniteFloat, Field(ge=0)]] = Field(
        min_length=1, max_length=13
    )


class StockSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    schema_version: Literal[2] = 2
    # Saved UI screening preference only; never authorizes physical execution.
    chemistry_screen_enabled: bool = Field(default=True, exclude_if=lambda value: value)
    temperature_policy: Literal["fixed_25", "research_range"] = Field(
        default="fixed_25", exclude_if=lambda value: value == "fixed_25"
    )
    mode: Literal["direct", "ab", "multi"] | None = Field(default=None, exclude_if=lambda value: value is None)
    final_flow_l_per_h: FiniteFloat | None = Field(default=None, gt=0, exclude_if=lambda value: value is None)
    tanks: dict[TankId, StockTank] = Field(default_factory=lambda: {"A": StockTank(), "B": StockTank()}, max_length=12)
    assignments: dict[MaterialName, Assignment] = Field(default_factory=dict, max_length=1000)
    chemistry_points: dict[str, StockChemistryPoint] | None = Field(
        default=None, max_length=16, exclude_if=lambda value: value is None
    )
    carrier_temperature: TemperatureRange | None = Field(default=None, exclude_if=lambda value: value is None)
    final_temperature: TemperatureRange | None = Field(default=None, exclude_if=lambda value: value is None)
    irrigation_acid: IrrigationAcidAdvice | None = Field(default=None, exclude_if=lambda value: value is None)
    acid_targets_mg_l: dict[str, Annotated[FiniteFloat, Field(ge=0)]] = Field(
        default_factory=dict, max_length=32, exclude_if=lambda value: not value
    )

    @field_validator("acid_targets_mg_l")
    @classmethod
    def validate_acid_targets(cls, values):
        if set(values) - ALLOWED_TARGET_KEYS:
            raise ValueError("Unknown acid nutrient target")
        return values

    water_acid_advice: dict[TankId | Literal["direct"], WaterAcidAdvice] = Field(
        default_factory=dict, exclude_if=lambda value: not value
    )
    manual_ec_measurements: PreparationECMeasurements | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    source_water: StockWater | None = None
    material_fingerprints: dict[MaterialName, str] = Field(default_factory=dict, max_length=1000)

    @model_validator(mode="before")
    @classmethod
    def industrial_defaults(cls, data):
        if isinstance(data, dict) and data.get("mode") in ("ab", "multi") and "tanks" not in data:
            return {**data, "tanks": {"A": {"liters": 1000}, "B": {"liters": 1000}}}
        return data

    @model_validator(mode="after")
    def validate_mode(self):
        count = len(self.tanks)
        if self.mode == "ab" and set(self.tanks) != {"A", "B"}:
            raise ValueError("A/B mode requires tanks A and B")
        if self.mode == "multi" and not 2 <= count <= 12:
            raise ValueError("Multi-tank mode requires 2 to 12 tanks")
        if self.mode is None and (count == 0 or not set(self.tanks) <= {"A", "B", "C"}):
            raise ValueError("Saved legacy layouts require tanks A, B or C; use multi-tank mode for other tanks")
        return self

    @field_validator("material_fingerprints")
    @classmethod
    def validate_fingerprints(cls, values: dict[str, str]) -> dict[str, str]:
        for value in values.values():
            if len(value) != 64 or any(char not in "0123456789abcdef" for char in value):
                raise ValueError("Invalid material fingerprint")
        return values


def migrate_stock_settings(value: dict) -> StockSettings:
    """Convert a persisted version-one attachment before normal validation."""
    if not isinstance(value, dict):
        raise ValueError("Stock settings must be an object")
    if value.get("schema_version", 1) != 1:
        return StockSettings.model_validate(value)
    water = StockWater.model_validate(value.get("preparation_water", {}))
    # The legacy migration may discard a preparation-water analysis only if
    # its active, explicitly reported components are zero. Missing RO analysis
    # keeps the historical ideal-RO assumption; a measured RO analysis does not.
    active_sources = []
    if water.osmosis_percent < 100:
        active_sources.append(water.mg_per_l)
    if water.osmosis_percent > 0 and water.ro_mg_per_l is not None:
        active_sources.append(water.ro_mg_per_l)
    if any(value != 0 for source in active_sources for value in source.values()):
        raise ValueError(
            "This saved stock plan uses mineralized or unquantified preparation water. "
            "Keep the original recipe and create a new stock plan using RO/distilled water."
        )
    migrated = dict(value)
    for key in ("preparation_water", "temperature_c", "evidence_revision"):
        migrated.pop(key, None)
    migrated["schema_version"] = 2
    return StockSettings.model_validate(migrated)


def _pair_risks(left: Fertilizer, right: Fertilizer) -> list[str]:
    risks = set()
    for first, second in ((left.comp, right.comp), (right.comp, left.comp)):
        if first.get("CaO", 0) > 0:
            if second.get("P2O5", 0) > 0:
                risks.add("calcium_phosphorus")
            if second.get("SO4", 0) > 0:
                risks.add("calcium_sulfate")
        if first.get("MgO", 0) > 0 and second.get("P2O5", 0) > 0:
            risks.add("magnesium_phosphorus")
        if (first.get("CaO", 0) > 0 or first.get("MgO", 0) > 0) and (
            second.get("CO3", 0) > 0 or second.get("HCO3", 0) > 0
        ):
            risks.add("carbonate")
        if first.get("SiO2", 0) > 0:
            risks.add("silicon")
    return sorted(risks)


def _suggest_assignments(
    assignments: dict[str, Assignment],
    pairs: dict[tuple[str, str], list[str]],
    fertilizers: dict[str, Fertilizer],
    tanks: dict,
    doses: dict[str, float],
    batch_liters: float,
) -> None:
    neighbors: dict[str, set[str]] = {name: set() for name in assignments}
    conditional: dict[str, set[str]] = {name: set() for name in assignments}
    for (left, right), risks in pairs.items():
        if any(risk != "magnesium_phosphorus" for risk in risks):
            neighbors[left].add(right)
            neighbors[right].add(left)
        else:
            conditional[left].add(right)
            conditional[right].add(left)
    order = sorted(assignments, key=lambda name: (-len(neighbors[name]), -fertilizers[name].comp.get("CaO", 0), name))
    loads = {tank: sum(doses[name] for name, assignment in assignments.items() if assignment == tank) for tank in tanks}
    for name in order:
        if assignments[name] is not None or fertilizers[name].liquid or not fertilizers[name].comp:
            continue
        occupied = {assignments[other] for other in neighbors[name]}
        available = [
            tank
            for tank in tanks
            if tank not in occupied
            and tanks[tank].get("role", "fertilizer") == "fertilizer"
            and tanks[tank].get("prepared") is None
        ]
        assignments[name] = min(
            available,
            key=lambda tank: (
                tanks[tank]["liters"] * tanks[tank]["factor"] < batch_liters,
                sum(assignments[other] == tank for other in conditional[name]),
                loads[tank] == 0,
                (loads[tank] + doses[name]) * tanks[tank]["factor"],
                tank,
            ),
            default=None,
        )
        if assignments[name] is not None:
            loads[assignments[name]] += doses[name]


def material_fingerprint(material: Fertilizer) -> str:
    definition = {
        "name": material.name,
        "liquid": material.liquid,
        "weight_factor": float(material.weight_factor),
        "comp": {key: float(value) for key, value in material.comp.items() if value},
    }
    if material.chemistry_identity is not None:
        definition["chemistry_identity"] = material.chemistry_identity
    return hashlib.sha256(json.dumps(definition, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()


def _solubility_comparison_signature(material):
    family = material_family(material)
    return {
        "family_id": family["id"] if family else None,
        "comp": material.comp,
        "unit": "mL" if material.liquid else "g",
        "weight_factor": material.weight_factor,
    }


def stock_material_solubility_evidence(material, molar_masses):
    quality = audit_material(material, molar_masses)
    reference = catalogue_reference_material(material, stock_solubility._references())
    result = screen_stock_solubility(
        reference.name,
        "mL" if material.liquid else "g",
        0,
        None,
        material_fingerprint(reference),
        assay_fingerprint=assay_fingerprint(reference),
        product_document_id=quality.get("commercial_evidence", {}).get("selected_document_id"),
        comparison_signature=_solubility_comparison_signature(material),
    )
    result["catalogue_status"] = (
        "reference_available" if result.get("reason") == "missing_temperature" else "unresolved"
    )
    return result


def _effective_liquid_state(state, policy):
    """Plan at the reference temperature without relabeling old measurements."""
    data = state.model_dump() if state is not None else {}
    if policy == "research_range":
        return data
    current = data.get("temperature_c")
    evidence = data.get("chemistry_evidence") or {}
    if current != PREPARATION_TEMPERATURE_C:
        # A planning setpoint is not evidence of the measurement temperature.
        evidence = {**evidence, "measured_ph": None}
    data.pop("temperature_min_c", None)
    data.pop("temperature_max_c", None)
    return {**data, "temperature_c": PREPARATION_TEMPERATURE_C, "chemistry_evidence": evidence}


def _apply_prepared_stock(tanks, assignments, doses, liters):
    """Derive effective factors from actual stock without changing the saved recipe."""
    for tank_id, tank in tanks.items():
        names = {name for name, assigned in assignments.items() if assigned == tank_id}
        role = tank.get("role", "fertilizer")
        if role == "inactive" and names:
            raise ValueError(f"Inactive tank {tank_id} has assigned materials")
        if role in {"acid", "organic", "other"} and len(names) > 1:
            raise ValueError(f"Dedicated tank {tank_id} requires a single explicitly assigned product")
        prepared = tank.get("prepared")
        if prepared is None or not names:
            continue
        concentrations = prepared["amounts_per_l"]
        if set(concentrations) != names:
            raise ValueError(f"Prepared stock {tank_id} does not match assigned materials")
        recipe_concentrations = {name: positive_float(doses[name] / liters, "recipe concentration") for name in names}
        factors = [concentrations[name] / recipe_concentrations[name] for name in sorted(names)]
        factor = factors[0]
        if factor <= 1 or not math.isfinite(factor):
            raise ValueError(f"Prepared stock {tank_id} cannot be used as a concentrate for this recipe")
        if any(not math.isclose(value, factor, rel_tol=1e-8) for value in factors):
            raise ValueError(f"Prepared stock {tank_id} cannot deliver this recipe with one withdrawal ratio")
        tank["factor"] = factor
        tank["dose_ml_per_l"] = 1000 / factor


def _manual_water_treatments(settings, treatment_tanks, liters, fertilizers, mm, adjusters, overlapping):
    """Report each treatment against its own preparation volume and withdrawal."""
    reports = {}
    if overlapping:
        return reports
    for tank in treatment_tanks:
        scope = tank["id"]
        advice = settings.water_acid_advice.get(scope)
        if advice is None:
            continue
        report = {"chemical": advice.chemical, "status": "unavailable"}
        preparation_liters = max(advice.water_liters, tank.get("preparation_water_liters") or 0.0)
        if preparation_liters > tank["liters"]:
            report["reason"] = "preparation_water_exceeds_volume"
        elif advice.residual_meq_l > advice.alkalinity_meq_l:
            report["reason"] = "acid_cannot_raise_alkalinity"
        else:
            fraction = tank.get("dose_ml", liters * 1000) / (1000 * tank["liters"])
            try:
                treatment = advice.estimate(mm, fraction, liters)
                matched = advice.matching_product(fertilizers, mm)
                other_liquid_ml = sum(
                    item["stock_amount"]
                    for item in tank.get("ingredients", [])
                    if item["unit"] == "mL" and not (item["name"] == matched and matched in adjusters)
                )
                if preparation_liters + (other_liquid_ml + treatment["estimated_product_ml"]) / 1000 > tank["liters"]:
                    report["reason"] = "preparation_water_exceeds_volume"
                else:
                    report = {
                        **treatment,
                        "status": "estimated",
                        "water_liters": advice.water_liters,
                        "delivered_fraction": fraction,
                        "matched_solver_product": matched,
                    }
            except (DeliveryError, OverflowError, ZeroDivisionError):
                report["reason"] = "acid_product_out_of_numeric_range"
        reports[scope] = report
    return reports


def _allocate_stock_water_acid(ingredients, active_tanks, treatments, adjusters):
    """Account for declared pretreatment inside the stock rather than injecting its volume twice."""
    by_name = {item["name"]: item for item in ingredients if item["name"] in adjusters and item["unit"] == "mL"}
    tanks = {tank["id"]: tank for tank in active_tanks}
    grouped = {}
    for scope, treatment in treatments.items():
        name = treatment.get("matched_solver_product")
        if scope not in tanks or name not in by_name or treatment.get("status") != "estimated":
            continue
        item = by_name[name]
        if item["assignment"] == "separate":
            grouped.setdefault(name, []).append((scope, treatment))
        elif item["assignment"] == scope and math.isclose(
            item["stock_amount"], treatment["estimated_product_ml"], rel_tol=1e-8, abs_tol=1e-9
        ):
            treatment["accounted_in_stock"] = True
        else:
            treatment["placement_review_required"] = True
    for name, entries in grouped.items():
        item = by_name[name]
        amount = math.fsum(row["delivered_product_ml"] for _, row in entries)
        dose = item["recipe_amount"]
        if amount > dose and not math.isclose(amount, dose, rel_tol=1e-8, abs_tol=1e-9):
            for _, row in entries:
                row["placement_review_required"] = True
            continue
        item["stock_water_treatment_ml"] = min(amount, dose)
        item["separate_delivery_ml"] = max(0.0, dose - amount)
        for scope, row in entries:
            row["accounted_in_stock"] = True
            tanks[scope]["water_treatment_material"] = {"name": name, "stock_amount": row["estimated_product_ml"]}
            tanks[scope]["total_liquid_ml"] += row["estimated_product_ml"]


def _manual_acid_accounting(treatments, irrigation, ingredients, adjusters):
    """Compare the entire proposed dose with the recipe; never interpret it as an extra dose."""
    rows = list(treatments.items()) + ([("carrier", irrigation)] if irrigation is not None else [])
    if not rows:
        return None
    existing = {item["name"]: item for item in ingredients}
    expected = {}
    details = []
    for scope, row in rows:
        name = row.get("matched_solver_product")
        amount = row.get("delivered_recipe_amount", row.get("delivered_product_ml"))
        unit = row.get("delivered_recipe_unit", "mL")
        if row.get("status") == "unavailable" or amount is None:
            details.append({"scope": scope, "chemical": row["chemical"], "status": "unavailable"})
        elif amount > 0 and name is None:
            details.append({"scope": scope, "chemical": row["chemical"], "status": "not_registered"})
        elif name:
            aggregate = expected.setdefault(name, {"amount": 0.0, "unit": unit, "placement_review_required": False})
            aggregate["amount"] += amount
            aggregate["placement_review_required"] |= row.get("placement_review_required", False)
    for name, value in expected.items():
        item = existing.get(name, {})
        actual = item.get("recipe_amount", 0.0)
        planned = value["amount"]
        unit = value["unit"]
        matches = (
            name in adjusters and item.get("unit") == unit and math.isclose(actual, planned, rel_tol=1e-8, abs_tol=1e-9)
        )
        status = (
            "review_difference"
            if value["placement_review_required"] or (actual and not matches)
            else "included"
            if matches or (actual == planned == 0)
            else "not_in_recipe"
        )
        quantities = (
            {"expected_ml": planned, "recipe_ml": actual}
            if unit == "mL"
            else {"expected_g": planned, "recipe_g": actual}
        )
        details.append({"name": name, **quantities, "status": status})
    unknown_demand = any(row["status"] in {"unavailable", "not_registered"} for row in details)
    for name in sorted(adjusters - expected.keys()):
        item = existing.get(name, {})
        actual = item.get("recipe_amount", 0)
        if actual > 0:
            proposed = None if unknown_demand else 0.0
            quantities = (
                {"expected_ml": proposed, "recipe_ml": actual}
                if item["unit"] == "mL"
                else {"expected_g": proposed, "recipe_g": actual}
            )
            details.append({"name": name, **quantities, "status": "review_difference"})
    return {
        "basis": "total_estimated_vs_declared_recipe_not_additional_dose",
        "rows": details,
        "requires_review": any(row["status"] != "included" for row in details),
    }


def _stock_delivery_mass_balance(plan, final_calculation, recipe, source_water, fertilizers, mm):
    """Reconstruct known analytical mass from actual planned withdrawal streams."""
    if final_calculation is None:
        return {"status": "incomplete", "physical_approval": False}
    liters = plan["liters"]
    delivery = plan["delivery"]
    carrier_liters = delivery["carrier_water_liters"]
    urea_as_nh4 = bool(recipe.get("urea_as_nh4"))
    carrier = compute_solution(
        {"liters": carrier_liters, "fertilizers": [], "urea_as_nh4": urea_as_nh4},
        fertilizers,
        mm,
        source_water.mg_per_l,
        osmosis_percent=source_water.osmosis_percent,
        ro_water_mg_l=source_water.ro_mg_per_l,
    )
    streams = {
        "carrier": {
            "volume_liters": carrier_liters,
            "product_doses": {},
            "known_elements_mg": {key: value * carrier_liters for key, value in carrier.elements_mg_l.items()},
        }
    }
    delivered = {}

    def add_stream(name, volume, entries):
        for entry in entries:
            delivered.setdefault(entry["name"], []).append(entry["grams"])
        calculation = compute_solution(
            {"liters": liters, "fertilizers": entries, "urea_as_nh4": urea_as_nh4},
            fertilizers,
            mm,
            {},
            osmosis_percent=100,
        )
        streams[name] = {
            "volume_liters": volume,
            "product_doses": {
                key: {"amount": dose, "unit": "mL" if fertilizers[key].liquid else "g"}
                for key, dose in calculation.material_doses.items()
            },
            "known_elements_mg": {key: value * liters for key, value in calculation.elements_mg_l.items()},
        }

    for tank in plan["tanks"]:
        volume = tank["dose_ml"] / 1000
        withdrawal = volume / tank["liters"]
        entries = [{"name": item["name"], "grams": item["stock_amount"] * withdrawal} for item in tank["ingredients"]]
        treatment = tank.get("water_treatment_material")
        if treatment:
            entries.append({"name": treatment["name"], "grams": treatment["stock_amount"] * withdrawal})
        add_stream(tank["id"], volume, entries)
    separate = [
        {"name": item["name"], "grams": item.get("separate_delivery_ml", item["recipe_amount"])}
        for item in plan["ingredients"]
        if item["assignment"] == "separate"
    ]
    if separate:
        add_stream("separate", delivery["direct_liquid_liters"], separate)
    volume_sum = math.fsum(stream["volume_liters"] for stream in streams.values())
    product_residuals = {
        item["name"]: math.fsum(delivered.get(item["name"], [])) - item["recipe_amount"] for item in plan["ingredients"]
    }
    final = final_calculation.elements_mg_l
    keys = (
        ALLOWED_TARGET_KEYS | set(final) | {key for stream in streams.values() for key in stream["known_elements_mg"]}
    )
    elements = {}
    for key in sorted(keys):
        total = math.fsum(stream["known_elements_mg"].get(key, 0.0) for stream in streams.values())
        expected = final.get(key, 0.0)
        concentration = total / liters
        elements[key] = {
            "known_sum_mg": total,
            "known_sum_mg_per_l": concentration,
            "residual_mg_per_l": concentration - expected,
            "verified_mg_per_l": plan["final_solution"]["final_elements_verified_mg_per_l"].get(key),
            "balanced": math.isclose(concentration, expected, rel_tol=1e-8, abs_tol=1e-9),
        }
    if (
        not math.isclose(volume_sum, liters, rel_tol=1e-9, abs_tol=1e-9)
        or any(
            not math.isclose(
                math.fsum(delivered.get(item["name"], [])), item["recipe_amount"], rel_tol=1e-8, abs_tol=1e-9
            )
            for item in plan["ingredients"]
        )
        or not all(row["balanced"] for row in elements.values())
    ):
        raise ValueError("Stock delivery mass balance failed")
    return {
        "status": "balanced",
        "basis": "planned_additive_volume_known_analytical_inventory_before_reactions",
        "volume_sum_liters": volume_sum,
        "volume_residual_liters": volume_sum - liters,
        "streams": streams,
        "product_dose_residuals": product_residuals,
        "elements": elements,
        "physical_approval": False,
    }


def plan_stock_solutions(
    recipe: dict,
    source_water: StockWater,
    settings: StockSettings,
    fertilizers: dict[str, Fertilizer],
    molar_masses: dict[str, float],
    *,
    suggest_assignments: bool = False,
    assess_chemistry: bool = True,
    preview_separation: bool = False,
    preview_dilution: bool = False,
) -> dict:
    liters = positive_float(recipe["liters"], "liters")
    doses: dict[str, float] = {}
    for entry in recipe["fertilizers"]:
        dose = non_negative_float(entry["grams"], "dose")
        if dose:
            name = entry["name"]
            if name not in fertilizers:
                raise ValueError(f"Unknown fertilizer: {name}")
            doses[name] = positive_float(doses.get(name, 0) + dose, "combined dose")
    if not doses and settings.mode != "direct":
        raise ValueError("Stock preparation requires at least one positive fertilizer dose")

    direct = settings.mode == "direct"
    findings: list[dict] = []

    def finding(code: str, names: list[str], tank: str | None = None, risks: list[str] | None = None) -> dict:
        item = {"code": code, "materials": names, "severity": "review", "tank": tank}
        if risks:
            item["risks"] = risks
        findings.append(item)
        return item

    tanks = {
        key: {
            "id": key,
            **_effective_liquid_state(tank, settings.temperature_policy),
            "ingredients": [],
            "dose_ml_per_l": 1000 / tank.factor,
        }
        for key, tank in settings.tanks.items()
        if not direct
    }
    ingredients = []
    prepared_names = {
        name for tank in settings.tanks.values() if tank.prepared is not None for name in tank.prepared.amounts_per_l
    }
    fingerprints = {name: value for name, value in settings.material_fingerprints.items() if name in prepared_names}
    for name in prepared_names & fertilizers.keys():
        fingerprints.setdefault(name, material_fingerprint(fertilizers[name]))
    assignments = {name: "separate" if direct else settings.assignments.get(name) for name in doses}
    pairs = {
        (left, right): risks
        for left, right in combinations(sorted(doses), 2)
        if (risks := _pair_risks(fertilizers[left], fertilizers[right]))
    }
    if suggest_assignments:
        _suggest_assignments(assignments, pairs, fertilizers, tanks, doses, liters)
    _apply_prepared_stock(tanks, assignments, doses, liters)
    for name, dose in doses.items():
        material = fertilizers[name]
        fingerprint = material_fingerprint(material)
        fingerprints[name] = settings.material_fingerprints.get(name, fingerprint)
        if fingerprints[name] != fingerprint:
            finding("material_changed", [name])["fingerprint"] = fingerprint
        assignment = assignments[name]
        if assignment is not None and assignment != "separate" and assignment not in tanks:
            raise ValueError(f"Assignment refers to an unavailable stock: {assignment}")
        item = {
            "name": name,
            "material_quality": audit_material(material, molar_masses),
            "assignment": assignment,
            "recipe_amount": dose,
            "unit": "mL" if material.liquid else "g",
            "stock_amount": None,
            "stock_amount_per_l": None,
        }
        if assignment in tanks:
            tank = tanks[assignment]
            per_liter = positive_float(dose / liters * tank["factor"], "stock concentration")
            item["stock_amount"] = positive_float(per_liter * tank["liters"], "stock amount")
            item["stock_amount_per_l"] = per_liter
            reference = catalogue_reference_material(material, stock_solubility._references())
            reference_fingerprint = material_fingerprint(reference)
            reference_options = {
                "assay_fingerprint": assay_fingerprint(reference),
                "comparison_signature": _solubility_comparison_signature(material),
                "reference_temperatures": (
                    tank.get("temperature_min_c"),
                    tank.get("temperature_c"),
                    tank.get("temperature_max_c"),
                ),
                "product_document_id": item["material_quality"]
                .get("commercial_evidence", {})
                .get("selected_document_id"),
                "water_mass_kg_per_l": (
                    tank["preparation_water_mass_kg"] / tank["liters"]
                    if tank.get("preparation_water_mass_kg")
                    else None
                ),
                "water_liters_per_l": (
                    tank["preparation_water_liters"] / tank["liters"] if tank.get("preparation_water_liters") else None
                ),
            }
            item["solubility"] = screen_stock_solubility(
                reference.name,
                item["unit"],
                per_liter,
                tank.get("temperature_c"),
                reference_fingerprint,
                **reference_options,
            )
            screen = item["solubility"]
            if tank.get("temperature_min_c") is not None or tank.get("temperature_max_c") is not None:
                screen["temperature_range"] = screen_stock_temperature_range(
                    reference.name,
                    item["unit"],
                    per_liter,
                    tank.get("temperature_min_c"),
                    tank.get("temperature_c"),
                    tank.get("temperature_max_c"),
                    reference_fingerprint,
                    **reference_options,
                )
            samples = [screen, *screen.get("temperature_range", {}).get("samples", [])]
            for sample in samples:
                if sample.get("aqueous_dose"):
                    sample["aqueous_dose"]["nominal_mass_g_in_tank"] = (
                        sample["aqueous_dose"]["nominal_mass_g_per_l"] * tank["liters"]
                    )
                for prefix in ("reference", "analogue", "comparison"):
                    limit_key = "limit_g_per_l" if prefix == "reference" else f"{prefix}_limit_g_per_l"
                    limit = sample.get(limit_key)
                    if limit is not None:
                        sample[f"{prefix}_limit_g_in_tank"] = limit * tank["liters"]
                        sample[f"{prefix}_headroom_g_in_tank"] = (limit - per_liter) * tank["liters"]
            exceeded = [sample for sample in samples if sample["status"] == "above_reference"]
            if exceeded:
                issue = finding("solubility_exceeds_screen", [name], tank=assignment)
                documented = [
                    sample for sample in exceeded if sample["reference_limit_kind"] != "historical_density_one_screen"
                ]
                issue["blocks_export"] = bool(documented)
                worst = min(documented or exceeded, key=lambda sample: sample["limit_g_per_l"])
                issue["actual_g_per_l"] = per_liter
                issue["limit_g_per_l"] = worst["limit_g_per_l"]
                issue["temperature_c"] = worst["temperature_c"]
                issue["reference_limit_kind"] = worst["reference_limit_kind"]
            tank["ingredients"].append(item)
        elif assignment is None:
            finding("unassigned", [name])
        ingredients.append(item)

    active_tanks = [tanks[key] for key in sorted(tanks) if tanks[key]["ingredients"]]
    for tank in active_tanks:
        if tank.get("preparation_water_mass_kg") is not None and tank.get("preparation_water_liters") is not None:
            tank["preparation_water_density_kg_per_l"] = (
                tank["preparation_water_mass_kg"] / tank["preparation_water_liters"]
            )
        for (left, right), risks in pairs.items():
            if assignments[left] == assignments[right] == tank["id"]:
                finding("pair_risk", [left, right], tank["id"], risks)
        tank["total_solid_grams"] = math.fsum(
            item["stock_amount"] for item in tank["ingredients"] if item["unit"] == "g"
        )
        tank["total_solid_grams_per_l"] = tank["total_solid_grams"] / tank["liters"]
        liquid_ml = sum(item["stock_amount"] for item in tank["ingredients"] if item["unit"] == "mL")
        tank["total_liquid_ml"] = liquid_ml
        if liquid_ml > tank["liters"] * 1000:
            raise ValueError(f"Liquid ingredients exceed the finished volume of stock {tank['id']}")
        tank["dose_ml"] = positive_float(liters / tank["factor"] * 1000, "stock dose")
        available = tank["prepared"]["available_liters"] if tank.get("prepared") is not None else tank["liters"]
        if tank.get("prepared") is not None:
            tank["available_liters"] = available
            if tank["prepared"].get("actual_liters") is not None:
                tank["actual_liters"] = tank["prepared"]["actual_liters"]
        tank["capacity_liters"] = non_negative_float(available * tank["factor"], "stock capacity")
        tank["capacity_final_m3"] = tank["capacity_liters"] / 1000
        tank["dose_l_per_final_m3"] = tank["dose_ml_per_l"]
        if tank.get("injection_flow_l_per_h") is not None and settings.final_flow_l_per_h is None:
            raise ValueError("Injector flow requires the final solution flow")
        if settings.final_flow_l_per_h is not None:
            expected = settings.final_flow_l_per_h / tank["factor"]
            tank["required_injection_flow_l_per_h"] = expected
            entered = tank.get("injection_flow_l_per_h")
            if entered is not None and abs(entered - expected) > 1e-8 * expected:
                finding("injection_flow_mismatch", [], tank=tank["id"])
        for ingredient in tank["ingredients"]:
            ingredient["reconstructed_batch_amount"] = (
                ingredient["stock_amount"] * (tank["dose_ml"] / 1000) / tank["liters"]
            )
            if (
                abs(ingredient["recipe_amount"] - ingredient["reconstructed_batch_amount"])
                > 1e-8 * ingredient["recipe_amount"]
            ):
                raise ValueError("Stock mass balance failed")
        if tank["dose_ml"] > available * 1000:
            finding("insufficient_stock", [], tank=tank["id"])

    overlapping_direct_treatment = (
        direct and settings.irrigation_acid is not None and "direct" in settings.water_acid_advice
    )
    adjusters = set(recipe.get("ph_adjuster_names") or [])
    treatment_tanks = active_tanks
    if direct:
        treatment_tanks = [
            {
                "id": "direct",
                "liters": liters,
                "ingredients": [{**item, "stock_amount": item["recipe_amount"]} for item in ingredients],
            }
        ]
    water_treatments = _manual_water_treatments(
        settings, treatment_tanks, liters, fertilizers, molar_masses, adjusters, overlapping_direct_treatment
    )
    _allocate_stock_water_acid(ingredients, active_tanks, water_treatments, adjusters)
    stock_fraction = sum(1 / tank["factor"] for tank in active_tanks)
    direct_liquid_liters = sum(
        item.get("separate_delivery_ml", item["recipe_amount"]) / 1000
        for item in ingredients
        if item["assignment"] == "separate" and item["unit"] == "mL"
    )
    water_fraction = 1 - stock_fraction - direct_liquid_liters / liters
    if water_fraction <= 0:
        raise ValueError("Stocks and direct liquid additions leave no room for batch water")
    # Validate aliases before dilution, retain original evidence in the final calculation.
    normalize_water_profile(molar_masses, source_water.mg_per_l)

    def dilute(analysis: dict[str, WaterValue]) -> dict[str, WaterValue]:
        normalized = validate_water_values(analysis)
        normalize_water_profile(molar_masses, normalized)
        return {
            key: (
                value * water_fraction
                if isinstance(value, float)
                else parse_water_value(f"<{float(value[1:]) * water_fraction!r}", key)
                if isinstance(value, str) and value.startswith("<")
                else value
            )
            for key, value in normalized.items()
        }

    mixed_water = dilute(source_water.mg_per_l)
    mixed_ro = dilute(source_water.ro_mg_per_l) if source_water.ro_mg_per_l is not None else None
    complete = all(item["assignment"] is not None for item in ingredients)
    if complete:
        for tank in active_tanks:
            tank["dose_l_per_carrier_m3"] = tank["dose_l_per_final_m3"] / water_fraction
    preparation = {
        "basis": "finished_solution_additive_volume",
        "batch_final_m3": liters / 1000,
        "carrier_water_l_per_final_m3": 1000 * water_fraction if complete else None,
        "stock_l_per_final_m3": 1000 * stock_fraction if complete else None,
        "direct_liquid_l_per_final_m3": 1000 * direct_liquid_liters / liters if complete else None,
        "limiting_stock_final_m3": (
            min((tank["capacity_final_m3"] for tank in active_tanks), default=None) if complete else None
        ),
    }
    reconstructed = {
        **recipe,
        "fertilizers": [
            {"name": item["name"], "grams": item.get("reconstructed_batch_amount", item["recipe_amount"])}
            for item in ingredients
        ],
    }
    if not assess_chemistry or (
        settings.temperature_policy == "fixed_25" and reconstructed.get("solution_chemistry") is not None
    ):
        # The recipe-linked screen owns the operational chemistry report.
        # Do not run a second, potentially off-reference chemistry scenario.
        reconstructed["solution_chemistry"] = None
    final_calculation = (
        compute_solution(
            reconstructed,
            fertilizers,
            molar_masses,
            mixed_water,
            osmosis_percent=source_water.osmosis_percent,
            ro_water_mg_l=mixed_ro,
        )
        if complete
        else None
    )
    final = final_calculation.to_dict() if final_calculation is not None else None
    attachment = settings.model_copy(
        update={
            "source_water": source_water,
            "assignments": assignments,
            "material_fingerprints": fingerprints,
        }
    ).model_dump()
    result = {
        "liters": liters,
        "mode": settings.mode or "stock",
        "delivery": {
            "temperature_policy": settings.temperature_policy,
            "preparation_temperature_c": PREPARATION_TEMPERATURE_C
            if settings.temperature_policy == "fixed_25"
            else None,
            "temperature_is_assumed": settings.temperature_policy == "fixed_25",
            "final_flow_l_per_h": settings.final_flow_l_per_h,
            "duration_h": liters / settings.final_flow_l_per_h if settings.final_flow_l_per_h else None,
            "carrier_water_liters": liters * water_fraction,
            "stock_injected_liters": liters * stock_fraction,
            "preparation": preparation,
            "mixed_stock_solubility": "not_verified" if active_tanks else "not_applicable",
            "direct_liquid_liters": direct_liquid_liters,
            "stock_water_basis": "ion_free_assumption" if active_tanks else None,
        },
        "ingredients": ingredients,
        "tanks": active_tanks,
        "complete": complete,
        "exportable": complete
        and not any(
            item["code"] in {"material_changed", "insufficient_stock", "injection_flow_mismatch"}
            or item.get("blocks_export", False)
            for item in findings
        ),
        "makeup_water_liters": liters * water_fraction,
        "findings": findings,
        "settings": attachment,
        "final_solution": final,
    }
    result["delivery"]["mass_balance"] = _stock_delivery_mass_balance(
        result, final_calculation, recipe, source_water, fertilizers, molar_masses
    )
    if complete:
        result["delivery"]["manual_ec"] = preparation_ec_report(result, settings, fertilizers)
    if overlapping_direct_treatment:
        result["delivery"]["irrigation_acid"] = {
            "status": "unavailable",
            "reason": "overlapping_direct_treatment",
            "chemical": settings.irrigation_acid.chemical,
            "final_liters": liters,
            "carrier_liters": liters * water_fraction,
            "hardware_command": False,
        }
    elif settings.irrigation_acid and complete:
        selected = settings.irrigation_acid.matching_product(fertilizers, molar_masses)
        carrier_acid_ml = sum(
            item.get("separate_delivery_ml", item["recipe_amount"])
            for item in ingredients
            if item["name"] == selected
            and selected in adjusters
            and item["assignment"] == "separate"
            and item["unit"] == "mL"
        )
        result["delivery"]["irrigation_acid"] = settings.irrigation_acid.plan(
            source_water,
            settings.carrier_temperature,
            fertilizers,
            molar_masses,
            liters * water_fraction,
            liters,
            nutrient_targets=settings.acid_targets_mg_l,
            final=final,
            carrier_pool_liters=liters * water_fraction + carrier_acid_ml / 1000,
            temperature_policy=settings.temperature_policy,
        )
    # Report actual observations at their recorded temperature, independently of model policy.
    manual_states = {tank["id"]: settings.tanks[tank["id"]] for tank in active_tanks}
    manual_states["direct" if direct else "final"] = settings.final_temperature
    result["delivery"]["manual_ph"] = {
        key: {
            "measured_ph": state.chemistry_evidence.measured_ph if state and state.chemistry_evidence else None,
            "temperature_c": state.temperature_c if state else None,
        }
        for key, state in manual_states.items()
    }
    for scope, treatment in water_treatments.items():
        result["delivery"]["manual_ph"][scope]["water_treatment"] = treatment
    acid_accounting = _manual_acid_accounting(
        water_treatments, result["delivery"].get("irrigation_acid"), ingredients, adjusters
    )
    if acid_accounting is not None:
        result["delivery"]["acid_accounting"] = acid_accounting
    if settings.irrigation_acid is not None or settings.water_acid_advice or adjusters:
        result["delivery"]["acid_receipt"] = prepared_acid_receipt(result)
    if assess_chemistry:
        chemistry_report = (
            assess_stock_points(settings.chemistry_points)
            if settings.chemistry_points is not None
            else {"basis": "recipe_linked_inventory", "kinetics": "not_computed", "points": {}}
        )
        chemistry_report["recipe_linked"] = _recipe_linked_chemistry(
            result,
            reconstructed,
            final_calculation,
            settings,
            source_water,
            fertilizers,
            molar_masses,
            mixed_water,
            mixed_ro,
        )
        result["precipitation_chemistry"] = chemistry_report
    else:
        result["precipitation_chemistry"] = {"status": "disabled", "kinetics": "not_computed", "points": {}}
    if preview_separation:
        result["separation_preview"] = _preview_separation(
            result, recipe, source_water, settings, fertilizers, molar_masses, assess_chemistry
        )
    if preview_dilution:
        result["dilution_preview"] = _preview_dilution(
            result, recipe, source_water, settings, fertilizers, molar_masses, assess_chemistry
        )
    json.dumps(result, allow_nan=False)
    return result


def _pump_target(channel, required_liters, duration, operating_point, stock_available_liters=None):
    required_flow = positive_float(required_liters / duration, "required pump flow")
    findings = []
    pump_inventory = operating_point.available_liters if operating_point is not None else None
    if (
        stock_available_liters is not None
        and pump_inventory is not None
        and not math.isclose(stock_available_liters, pump_inventory, rel_tol=1e-9, abs_tol=1e-9)
    ):
        raise ValueError(f"Pump inventory for channel {channel} disagrees with prepared stock inventory")
    available = stock_available_liters if stock_available_liters is not None else pump_inventory
    if operating_point is None:
        findings.append("equipment_not_declared")
    else:
        if not operating_point.min_flow_l_per_h <= required_flow <= operating_point.max_flow_l_per_h:
            findings.append("outside_declared_flow_range")
        if not math.isclose(
            operating_point.operating_pressure_bar, operating_point.calibrated_pressure_bar, rel_tol=1e-9, abs_tol=1e-9
        ):
            findings.append("pressure_not_at_calibrated_point")
        if available is None:
            findings.append("inventory_not_declared")
    if available is not None and available < required_liters:
        findings.append("insufficient_available_inventory")
    return {
        "channel_id": channel,
        "required_flow_l_per_h": required_flow,
        "required_liters": required_liters,
        "operating_point": operating_point.model_dump() if operating_point is not None else None,
        "available_liters": available,
        "available_runtime_h": available / required_flow if available is not None else None,
        "findings": findings,
    }


def _simultaneous_capacity(channels, settings, final_flow):
    """Check declared shared throughput and intersect calibrated channel ranges."""
    total = math.fsum(channel["required_flow_l_per_h"] for channel in channels)
    limit = settings.simultaneous_max_flow_l_per_h
    findings = []
    if len(channels) > 1 and limit is None:
        findings.append("simultaneous_capacity_not_declared")
    if limit is not None and total > limit:
        findings.append("simultaneous_capacity_exceeded")
    lower, upper = [], []
    for channel in channels:
        point = channel["operating_point"]
        if point is None or "pressure_not_at_calibrated_point" in channel["findings"]:
            break
        fraction = channel["required_flow_l_per_h"] / final_flow
        lower.append(point["min_flow_l_per_h"] / fraction)
        upper.append(point["max_flow_l_per_h"] / fraction)
    else:
        if upper and (len(channels) == 1 or limit is not None):
            if limit is not None:
                upper.append(limit / (total / final_flow))
            if max(lower) > min(upper):
                findings.append("no_common_calibrated_flow_range")
            else:
                return {
                    "total_target_flow_l_per_h": total,
                    "declared_max_flow_l_per_h": limit,
                    "min_final_flow_l_per_h": max(lower),
                    "max_final_flow_l_per_h": min(upper),
                }, findings
    return {
        "total_target_flow_l_per_h": total,
        "declared_max_flow_l_per_h": limit,
        "min_final_flow_l_per_h": None,
        "max_final_flow_l_per_h": None,
    }, findings


def preparation_snapshot(plan):
    """Canonical stock preparation identity shared by industrial reviews and targets."""
    materials = [
        {key: item[key] for key in ("name", "unit", "assignment", "recipe_amount", "stock_amount_per_l")}
        for item in plan["ingredients"]
    ]
    preparation = {
        "mode": plan["mode"],
        "final_volume_liters": plan["liters"],
        "settings": {key: value for key, value in plan["settings"].items() if key != "manual_ec_measurements"},
        "materials": materials,
    }
    return preparation


def preparation_ec_report(plan, settings, fertilizers):
    """Bind optional manual observations to this preparation, not to an executable control request."""
    scopes = [tank["id"] for tank in plan["tanks"]] + ["final"]
    identity = snapshot_fingerprint(
        {
            "preparation": preparation_snapshot(plan),
            "materials": {
                item["name"]: material_fingerprint(fertilizers[item["name"]]) for item in plan["ingredients"]
            },
            "elements": plan["final_solution"]["elements_mg_per_l"],
        }
    )
    recorded = settings.manual_ec_measurements
    valid = (
        recorded is not None
        and recorded.preparation_fingerprint == identity
        and set(recorded.values_mS_cm_at_25) <= set(scopes)
    )
    return {
        "preparation_fingerprint": identity,
        "scopes": scopes,
        "status": "recorded" if valid else "stale" if recorded is not None else "not_recorded",
        "values_mS_cm_at_25": recorded.values_mS_cm_at_25 if valid else {},
        "temperature_basis_c": 25,
        "source": "operator_entered",
        "live_measurement": False,
        "hardware_command": False,
    }


def prepared_acid_receipt(plan):
    """C16.1: receive upstream evidence without equipment or a second acid calculation."""
    delivery = plan["delivery"]
    advice = delivery.get("irrigation_acid") or {}
    settings = plan["settings"]
    declaration = advice.get("product_declaration") or settings.get("irrigation_acid") or {}
    accounting = delivery.get("acid_accounting")
    name = advice.get("matched_solver_product")
    amount = advice.get("delivered_product_ml") if advice.get("status") == "estimated" else None
    target = advice.get("target_ph", (settings.get("irrigation_acid") or {}).get("target_ph"))
    material = next((row for row in plan["ingredients"] if row["name"] == name), None)
    balance = (plan.get("final_solution") or {}).get("contribution_balance") or {}
    sources = balance.get("material_sources", {})
    treatments = {
        scope: reading["water_treatment"]
        for scope, reading in delivery.get("manual_ph", {}).items()
        if "water_treatment" in reading
    }
    reasons = []
    route = "unknown"
    independent_liters = None
    if not plan["complete"] or not plan["exportable"]:
        reasons.append("preparation_not_ready")
    if accounting is None or accounting["requires_review"]:
        reasons.append("upstream_reconciliation_required")
    if target is None:
        reasons.append("target_ph_unknown")
    if amount is None:
        reasons.append("volumetric_dose_unknown")
        if not settings.get("irrigation_acid") and treatments and accounting and not accounting["requires_review"]:
            route = "direct_preparation" if plan["mode"] == "direct" else "stock_preparation"
    elif amount == 0:
        route = "zero"
        independent_liters = 0.0
    elif (
        material is None
        or material["unit"] != "mL"
        or sources.get(name, {}).get("role") != "ph_adjuster"
        or not balance.get("balanced")
        or material["assignment"] != "separate"
        or not math.isclose(
            material.get("separate_delivery_ml", material["recipe_amount"]), amount, rel_tol=1e-8, abs_tol=1e-9
        )
    ):
        reasons.append("acid_placement_or_identity_unreconciled")
    elif plan["mode"] == "direct":
        route = "direct_preparation"
        independent_liters = 0.0
    else:
        route = "independent"
        independent_liters = amount / 1000
    if reasons:
        independent_liters = None
    body = {
        "schema_version": 1,
        "preparation_fingerprint": snapshot_fingerprint(preparation_snapshot(plan)),
        "status": "blocked" if reasons else "received",
        "target_ph": target,
        "product": declaration,
        "product_name": name,
        "product_fingerprint": settings.get("material_fingerprints", {}).get(name),
        "alkalinity_basis": advice.get("alkalinity_basis"),
        "water_evidence": (settings.get("carrier_temperature") or {}).get("chemistry_evidence"),
        "source_water": settings.get("source_water"),
        "carrier_liters": delivery["carrier_water_liters"],
        "final_liters": plan["liters"],
        "upstream_dose_liters": amount / 1000 if amount is not None else None,
        "independent_dose_liters": independent_liters,
        "route": route,
        "stock_treatments": treatments,
        "placements": [
            {
                "name": item["name"],
                "assignment": item["assignment"],
                "unit": item["unit"],
                "recipe_amount": item["recipe_amount"],
                "stock_water_treatment_ml": item.get("stock_water_treatment_ml"),
                "separate_delivery_ml": item.get("separate_delivery_ml"),
            }
            for item in plan["ingredients"]
            if sources.get(item["name"], {}).get("role") == "ph_adjuster"
        ],
        "accounting": accounting,
        "reasons": reasons,
        "hardware_command": False,
        "execution_authorized": False,
    }
    return {**body, "fingerprint": snapshot_fingerprint(body)}


def verify_prepared_acid_receipt(plan, expected_fingerprint):
    """Confirm a reconciled receipt against the current preparation, never authorize hardware."""
    receipt = plan["delivery"].get("acid_receipt")
    if receipt is None or receipt["status"] != "received":
        raise ValueError("Prepared acid receipt is unavailable or blocked")
    if receipt["fingerprint"] != expected_fingerprint or prepared_acid_receipt(plan) != receipt:
        raise ValueError("Prepared acid receipt changed; review the current recipe")
    return receipt["fingerprint"]


def _controller_draft(plan, injection, settings):
    """Bind the non-executable target data to its preparation and declared equipment."""
    preparation = preparation_snapshot(plan)
    preparation_id = snapshot_fingerprint(preparation)
    draft = {
        "schema": "agrinest.injection-targets",
        "schema_version": 1,
        "hardware_command": False,
        "authorization": "not_authorized",
        "requires_operator_review": True,
        "preparation_fingerprint": preparation_id,
        "preparation": preparation,
        "flow_basis": settings.flow_basis,
        "final_flow_l_per_h": injection["final_flow_l_per_h"],
        "carrier_flow_l_per_h": injection["carrier_flow_l_per_h"],
        "duration_h": injection["duration_h"],
        "channels": injection["channels"],
        "simultaneous_capacity": injection["simultaneous_capacity"],
        "status": injection["status"],
        "findings": injection["findings"],
        "separate_materials": injection["separate_materials"],
    }
    if settings.equipment_profile is not None:
        draft["equipment_profile"] = settings.equipment_profile.descriptor()
    draft["draft_fingerprint"] = snapshot_fingerprint(draft)
    return draft


def plan_stock_injection(plan: dict, settings: InjectionSettings) -> dict:
    """Size a draft using the existing plan's volume balance; no hardware I/O."""
    if not plan["complete"]:
        return {"status": "incomplete_preparation", "hardware_command": False, "channels": []}
    direct = plan["mode"] == "direct"
    delivery = plan["delivery"]
    volume = plan["liters"]
    carrier_fraction = delivery["carrier_water_liters"] / volume
    if direct and settings.flow_basis != "final":
        raise ValueError("Direct transfer requires the flow of the finished nutrient solution")
    final_flow = settings.flow_l_per_h if settings.flow_basis == "final" else settings.flow_l_per_h / carrier_fraction
    final_flow = positive_float(final_flow, "final flow")
    duration = positive_float(volume / final_flow, "delivery duration")
    required = {"direct": volume} if direct else {tank["id"]: tank["dose_ml"] / 1000 for tank in plan["tanks"]}
    if set(settings.pumps) - set(required):
        raise ValueError("Pump details refer to an inactive delivery channel")
    profile = settings.equipment_profile
    if profile is not None:
        for channel, point in settings.pumps.items():
            calibration = profile.pumps.get(channel)
            if calibration is None or any(
                getattr(point, key) != value for key, value in calibration.model_dump().items()
            ):
                raise ValueError(f"Pump calibration for channel {channel} disagrees with equipment profile")
        if profile.simultaneous_max_flow_l_per_h is not None:
            if settings.simultaneous_max_flow_l_per_h not in (None, profile.simultaneous_max_flow_l_per_h):
                raise ValueError("Shared pump capacity disagrees with equipment profile")
            settings = settings.model_copy(
                update={"simultaneous_max_flow_l_per_h": profile.simultaneous_max_flow_l_per_h}
            )
    stock_inventory = {tank["id"]: tank["available_liters"] for tank in plan["tanks"] if "available_liters" in tank}
    channels = [
        _pump_target(channel, amount, duration, settings.pumps.get(channel), stock_inventory.get(channel))
        for channel, amount in required.items()
    ]
    separate = [] if direct else [item["name"] for item in plan["ingredients"] if item["assignment"] == "separate"]
    findings = []
    if not plan["exportable"]:
        findings.append("preparation_not_exportable")
    if separate:
        findings.append("separate_material_additions_not_in_pump_targets")
    if any(channel["findings"] for channel in channels):
        findings.append("equipment_or_inventory_review")
    capacity, capacity_findings = _simultaneous_capacity(channels, settings, final_flow)
    findings.extend(capacity_findings)
    report = {
        "schema_version": 1,
        "status": "review_required" if findings else "calculated_draft",
        "hardware_command": False,
        "mode": "direct_transfer" if direct else "concentrate_injection",
        "input_flow_basis": settings.flow_basis,
        "input_flow_l_per_h": settings.flow_l_per_h,
        "final_flow_l_per_h": final_flow,
        "carrier_flow_l_per_h": None if direct else final_flow * carrier_fraction,
        "direct_liquid_flow_l_per_h": None if direct else delivery["direct_liquid_liters"] / duration,
        "duration_h": duration,
        "channels": channels,
        "simultaneous_capacity": capacity,
        "separate_materials": separate,
        "findings": findings,
        "assumptions": ["constant_flow", "additive_volume", "no_hydraulic_or_hardware_approval"],
    }
    report["controller_draft"] = _controller_draft(plan, report, settings)
    return report


def _preview_separation(plan, recipe, source_water, settings, fertilizers, mm, assess_chemistry):
    """Evaluate a separate candidate with the original planner; never commit it."""
    risks = [item for item in plan["findings"] if item["code"] == "pair_risk"]
    if not risks or not plan["complete"]:
        return {"status": "not_applicable"}
    if any(tank.prepared is not None for tank in settings.tanks.values()):
        return {"status": "not_applicable", "reason": "prepared_stock_requires_explicit_replacement"}
    original_assignments = dict(plan["settings"]["assignments"])
    assignments = dict(original_assignments)
    for item in risks:
        for name in item["materials"]:
            assignments[name] = None
    doses = {item["name"]: item["recipe_amount"] for item in plan["ingredients"]}
    pairs = {
        (left, right): pair_risks
        for left, right in combinations(sorted(doses), 2)
        if (pair_risks := _pair_risks(fertilizers[left], fertilizers[right]))
    }
    _suggest_assignments(
        assignments,
        pairs,
        fertilizers,
        {key: tank.model_dump() for key, tank in settings.tanks.items()},
        doses,
        plan["liters"],
    )
    changed_tanks = {
        assignment
        for name, old in original_assignments.items()
        if old != assignments[name]
        for assignment in (old, assignments[name])
        if assignment in settings.tanks
    }
    # The original measured water and pH belong to the old preparation.
    tanks = {
        key: tank.model_copy(
            update={
                "preparation_water_mass_kg": None,
                "preparation_water_liters": None,
                "chemistry_evidence": None,
            }
        )
        if key in changed_tanks
        else tank
        for key, tank in settings.tanks.items()
    }
    final_temperature = settings.final_temperature
    if changed_tanks and final_temperature is not None:
        final_temperature = final_temperature.model_copy(update={"chemistry_evidence": None})
    trial = settings.model_copy(
        update={"assignments": assignments, "tanks": tanks, "final_temperature": final_temperature}
    )
    try:
        candidate = plan_stock_solutions(
            recipe, source_water, trial, fertilizers, mm, assess_chemistry=assess_chemistry
        )
    except (ValueError, OverflowError) as exc:
        return {"status": "invalid_candidate", "reason": str(exc)}
    remaining = sum(item["code"] == "pair_risk" for item in candidate["findings"])
    return {
        "status": "ready"
        if candidate["complete"] and candidate["exportable"] and remaining < len(risks)
        else "no_verified_improvement",
        "pair_findings_before": len(risks),
        "pair_findings_after": remaining,
        "candidate": candidate,
    }


def _screen_samples(ingredient):
    screen = ingredient.get("solubility") or {}
    return [screen, *screen.get("temperature_range", {}).get("samples", [])]


def _preview_dilution(plan, recipe, source_water, settings, fertilizers, mm, assess_chemistry):
    """Try half concentration and twice finished stock volume, not a pump recommendation."""
    risks = [item for item in plan["findings"] if item["code"] == "solubility_exceeds_screen"]
    if not risks or not plan["complete"]:
        return {"status": "not_applicable"}
    affected = {item["tank"] for item in risks}
    if any(settings.tanks[key].prepared is not None for key in affected):
        return {"status": "not_applicable", "reason": "prepared_stock_requires_explicit_replacement"}
    tanks = dict(settings.tanks)
    for tank_id in affected:
        tank = tanks[tank_id]
        if tank.factor <= 2:
            return {"status": "no_verified_improvement", "reason": "trial_factor_must_exceed_one"}
        # New mixture preparation measurements cannot be copied as measured facts.
        # Preserve any entered injector flow so an incompatible pump is visible.
        tanks[tank_id] = tank.model_copy(
            update={
                "liters": tank.liters * 2,
                "factor": tank.factor / 2,
                "preparation_water_mass_kg": None,
                "preparation_water_liters": None,
                "chemistry_evidence": None,
            }
        )
    trial = settings.model_copy(
        update={
            "tanks": tanks,
            "assignments": dict(plan["settings"]["assignments"]),
            "final_temperature": (
                settings.final_temperature.model_copy(update={"chemistry_evidence": None})
                if settings.final_temperature is not None
                else None
            ),
        }
    )
    try:
        candidate = plan_stock_solutions(
            recipe, source_water, trial, fertilizers, mm, assess_chemistry=assess_chemistry
        )
    except (ValueError, OverflowError) as exc:
        return {"status": "invalid_candidate", "reason": str(exc)}
    original = {item["name"]: item for item in plan["ingredients"]}
    revised = {item["name"]: item for item in candidate["ingredients"]}
    checked = True
    for risk in risks:
        for name in risk["materials"]:
            original_exceedances = [
                sample for sample in _screen_samples(original[name]) if sample["status"] == "above_reference"
            ]
            trial_samples = {sample.get("temperature_c"): sample for sample in _screen_samples(revised[name])}
            for sample in original_exceedances:
                result = trial_samples.get(sample["temperature_c"], {})
                checked = (
                    checked
                    and sample["qualification"]["qualified_reference_screen"]
                    and result.get("qualification", {}).get("qualified_reference_screen", False)
                    and result.get("status") == "within_reference"
                )
    remaining = sum(item["code"] == "solubility_exceeds_screen" for item in candidate["findings"])
    return {
        "status": "ready" if checked and candidate["exportable"] and remaining == 0 else "review_required",
        "solubility_findings_before": len(risks),
        "solubility_findings_after": remaining,
        "candidate": candidate,
    }


def _recipe_linked_chemistry(
    plan, recipe, final_calculation, settings, source_water, fertilizers, mm, mixed_water, mixed_ro
):
    """Use the existing nutrient calculation for every actual delivered inventory."""
    carrier = _effective_liquid_state(settings.carrier_temperature, settings.temperature_policy)
    final_state = _effective_liquid_state(settings.final_temperature, settings.temperature_policy)
    carrier_volume = plan["delivery"]["carrier_water_liters"]
    carrier_calc = compute_solution(
        {"liters": carrier_volume, "fertilizers": []},
        fertilizers,
        mm,
        source_water.mg_per_l,
        osmosis_percent=source_water.osmosis_percent,
        ro_water_mg_l=source_water.ro_mg_per_l,
    )
    carrier_balance = {}
    if carrier.get("temperature_c") is not None:
        carrier_balance = source_water_chemistry(
            carrier_calc, mm, carrier.get("chemistry_evidence") or {}, temperature_c=carrier["temperature_c"]
        )
    carrier_derived = carrier_balance.get("derived_evidence", {})
    carrier_report = assess_recipe_inventory(
        carrier_calc, mm, carrier, derived_evidence=carrier_derived, provisional_water=bool(carrier_derived)
    )
    if carrier_balance:
        carrier_report["source_water_balance"] = carrier_balance
    tank_reports = {}
    tank_calcs = {}
    streams = [("carrier", carrier_volume, carrier.get("chemistry_evidence") or {})]
    for tank in plan["tanks"]:
        tank_id = tank["id"]
        tank_recipe = {
            "liters": tank["liters"],
            "fertilizers": [{"name": item["name"], "grams": item["stock_amount"]} for item in tank["ingredients"]],
        }
        if tank.get("water_treatment_material"):
            treatment = tank["water_treatment_material"]
            tank_recipe["fertilizers"].append({"name": treatment["name"], "grams": treatment["stock_amount"]})
        try:
            calc = compute_solution(tank_recipe, fertilizers, mm, {}, osmosis_percent=100)
            tank_calcs[tank_id] = calc
            tank_reports[tank_id] = assess_recipe_inventory(calc, mm, tank)
            tank_reports[tank_id]["preparation_water_basis"] = "ion_free_assumption"
            if tank_id in settings.water_acid_advice:
                tank_reports[tank_id]["manual_treatment_inventory_limit"] = "preparation_water_ions_not_measured"
        except (ValueError, OverflowError) as exc:
            tank_reports[tank_id] = {"status": "incomplete", "reason": str(exc), "physical_approval": False}
        streams.append((tank_id, tank["dose_ml"] / 1000, tank.get("chemistry_evidence") or {}))
    has_separate = any(item["assignment"] == "separate" for item in plan["ingredients"])
    incomplete_delivery = not plan["complete"] or any(
        item["code"] in {"material_changed", "insufficient_stock", "injection_flow_mismatch"}
        for item in plan["findings"]
    )
    mixture = {"status": "not_derived", "reason": "no_complete_stock_stream_inventory"}
    if plan["tanks"] and not has_separate and not incomplete_delivery and len(tank_calcs) == len(plan["tanks"]):
        mixture = derive_complete_mix_evidence(streams, plan["liters"])
        if final_calculation is not None and not recipe.get("urea_as_nh4"):
            errors = {}
            for key, final_value in final_calculation.elements_mg_l.items():
                amount = math.fsum(
                    [carrier_calc.elements_mg_l.get(key, 0) * carrier_volume]
                    + [
                        tank_calcs[tank["id"]].elements_mg_l.get(key, 0) * tank["dose_ml"] / 1000
                        for tank in plan["tanks"]
                    ]
                )
                errors[key] = amount / plan["liters"] - final_value
            mixture["known_component_balance_residuals_mg_per_l"] = errors
    derived = mixture.get("derived_evidence", {})
    auto_source = False
    if not derived and carrier_derived and final_calculation is not None and not incomplete_delivery:
        # Source carbon and charge are carried by volume; the ordinary plan assumes
        # ion-free stock water and no undeclared carbon from fertilizers. A finished
        # dilute solution uses the explicitly labeled 1 kg/L approximation.
        no_extra_carbon = not any(final_calculation.fertilizer_forms_mg_l.get(key, 0) > 0 for key in ("HCO3", "CO3"))
        explicit_stock_charge_or_carbon = any(
            (tank.get("chemistry_evidence") or {}).get(key) not in (None, 0)
            for tank in plan["tanks"]
            for key in ("inorganic_carbon_mmol_per_l", "residual_charge_eq_per_kg_water")
        )
        if (
            no_extra_carbon
            and not explicit_stock_charge_or_carbon
            and plan["delivery"]["direct_liquid_liters"] == 0
            and not settings.water_acid_advice
            and not any(item["unit"] == "mL" for tank in plan["tanks"] for item in tank["ingredients"])
        ):
            final_solvent = (final_state.get("chemistry_evidence") or {}).get("solvent_kg_per_l") or 1
            fraction = carrier_volume / plan["liters"]
            derived = {
                "solvent_kg_per_l": final_solvent,
                "inorganic_carbon_mmol_per_l": carrier_derived["inorganic_carbon_mmol_per_l"] * fraction,
                "residual_charge_eq_per_kg_water": (
                    carrier_derived["residual_charge_eq_per_kg_water"]
                    * carrier_derived["solvent_kg_per_l"]
                    * fraction
                    / final_solvent
                ),
            }
            auto_source = True
            mixture["source_water_estimate"] = {
                "basis": "ion_free_stock_water_no_undeclared_fertilizer_carbon_closed_carbon",
                "derived_evidence": derived,
                "physical_approval": False,
            }
    final_evidence = final_state.get("chemistry_evidence") or {}
    differences = {
        key: final_evidence[key] - value
        for key, value in derived.items()
        if final_evidence.get(key) is not None
        and not math.isclose(final_evidence[key], value, rel_tol=1e-6, abs_tol=1e-9)
    }
    if differences:
        mixture["status"] = "inconsistent_final_evidence"
        mixture["final_evidence_differences"] = differences
        derived = {}
        auto_source = False
    final_report = {"status": "incomplete", "physical_approval": False}
    if final_calculation is not None:
        if recipe.get("urea_as_nh4"):
            # A nutrient-accounting conversion is not a chemical hydrolysis measurement.
            final_calculation = compute_solution(
                {**recipe, "urea_as_nh4": False, "solution_chemistry": None},
                fertilizers,
                mm,
                mixed_water,
                osmosis_percent=source_water.osmosis_percent,
                ro_water_mg_l=mixed_ro,
            )
        final_report = assess_recipe_inventory(
            final_calculation, mm, final_state, derived_evidence=derived, provisional_water=auto_source
        )
    return {
        "temperature_policy": settings.temperature_policy,
        "carrier": carrier_report,
        "tanks": tank_reports,
        "fully_mixed_final": final_report,
        "complete_mix": mixture,
        "local_mixing": "not_inferred_without_geometry_and_local_temperatures",
        "physical_approval": False,
    }
