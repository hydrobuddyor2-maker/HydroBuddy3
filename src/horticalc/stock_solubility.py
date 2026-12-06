"""Single-product reference screens adapted from FlahaX (Apache-2.0).

Reference material: FlahaX, Rafat A. Al Khashan. See packaged notices.
Water-basis reference values require independently supplied preparation water.
"""

import json
from functools import lru_cache
from importlib.resources import files
from math import isclose, isfinite


@lru_cache(maxsize=1)
def _references() -> dict:
    text = files(__package__).joinpath("stock_solubility_reference.json").read_text(encoding="utf-8")
    return _validate_reference_bank(json.loads(text, object_pairs_hook=_unique_reference_keys))


def _matching_composition_reference(signature):
    """Match declared chemical family and quantitative assay, independent of name."""
    if not signature or signature["family_id"] in {None, "other"}:
        return None, False
    comp = {key: value for key, value in signature["comp"].items() if value}
    candidates = []
    for record in _references().values():
        ref = record.get("comparison_signature")
        if not ref or ref["family_id"] != signature["family_id"] or ref["unit"] != signature["unit"]:
            continue
        if not isclose(ref["weight_factor"], signature["weight_factor"], rel_tol=0, abs_tol=1e-12):
            continue
        if set(comp) != set(ref["comp"]):
            continue
        if all(isclose(value, ref["comp"][key], rel_tol=0, abs_tol=1e-12) for key, value in comp.items()):
            candidates.append(record)
    # Equal nominal analyses can represent different physical products.
    # Compare complete evidence, including provenance and qualification, not just numbers.
    if not candidates:
        return None, False

    def evidence(record):
        return {
            key: value for key, value in record.items() if key not in {"material_fingerprint", "comparison_signature"}
        }

    first = candidates[0]
    if any(evidence(row) != evidence(first) for row in candidates[1:]):
        return None, True
    return first, False


def _reference_for(name, signature):
    record = _references().get(name)
    if record is not None:
        return record, False, False
    record, ambiguous = _matching_composition_reference(signature)
    return record, record is not None, ambiguous


def _finite_number(value):
    try:
        return isinstance(value, (int, float)) and not isinstance(value, bool) and isfinite(value)
    except OverflowError:
        return False


def _validated_points(points):
    """Validate reference coordinates as in FlahaX before using any curve."""
    if not isinstance(points, (list, tuple)):
        raise ValueError("Solubility points must be a sequence")
    result = []
    temperatures = set()
    for pair in points:
        if not isinstance(pair, (list, tuple)) or len(pair) != 2:
            raise ValueError("Solubility point must contain temperature and concentration")
        temperature, concentration = pair
        if (
            not _finite_number(temperature)
            or not _finite_number(concentration)
            or concentration < 0
            or temperature in temperatures
        ):
            raise ValueError("Invalid or duplicate solubility point")
        temperatures.add(temperature)
        result.append((temperature, concentration))
    return sorted(result)


def _unique_reference_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"Duplicate solubility reference key: {key}")
        result[key] = value
    return result


_REFERENCE_BASES = {
    "g_per_l_solution",
    "g_per_l_water",
    "g_per_100g_water",
    "mass_percent_solute",
    "mass_percent_anhydrous",
    "g_anhydrous_per_100g_total_water",
    "mol_per_kg_total_water",
    "unknown_volume_basis",
}
_HYDRATE_BASES = {"mass_percent_anhydrous", "g_anhydrous_per_100g_total_water", "mol_per_kg_total_water"}
_ANALOGUE_RELATIONS = {
    "same_salt_formula",
    "formula_phase_unverified",
    "related_grade",
    "same_metal_ligand",
    "related_trace_blend",
    "macro_grade_only",
}


def _nonblank(value):
    return isinstance(value, str) and bool(value.strip())


def _positive_number(value):
    return _finite_number(value) and value > 0


def _validate_reference_curve(curve, basis, *, allow_empty=False):
    if not isinstance(curve, dict) or not _nonblank(curve.get("source")) or basis not in _REFERENCE_BASES:
        raise ValueError("Invalid reference source or basis")
    points = _validated_points(curve.get("points"))
    if not points and not allow_empty:
        raise ValueError("Reference needs documented temperature points")
    if basis in {"mass_percent_solute", "mass_percent_anhydrous"} and any(value >= 100 for _, value in points):
        raise ValueError("Invalid saturated mass percentage")
    masses = curve.get("hydrate_masses")
    if basis in _HYDRATE_BASES:
        if not isinstance(masses, dict) or not all(
            _positive_number(masses.get(key)) for key in ("anhydrous_g_mol", "crystal_water_g_mol")
        ):
            raise ValueError("Hydrate reference requires documented molar masses")
    elif masses is not None:
        raise ValueError("Hydrate masses cannot be applied to an incompatible basis")
    intervals = curve.get("excluded_intervals", [])
    if not isinstance(intervals, (list, tuple)):
        raise ValueError("Invalid reference phase intervals")
    for interval in intervals:
        if (
            not isinstance(interval, (list, tuple))
            or len(interval) != 2
            or not all(_finite_number(value) for value in interval)
            or interval[0] >= interval[1]
        ):
            raise ValueError("Invalid reference phase interval")
    if "equilibrium_only" in curve and not isinstance(curve["equilibrium_only"], bool):
        raise ValueError("Invalid equilibrium qualification")


def _validate_npk_source_assay(record, signature):
    source = record.get("npk_source_assay_percent")
    if signature["family_id"] != "npk":
        if source is not None:
            raise ValueError("NPK source assay requires an NPK family")
        return
    if (
        not isinstance(source, dict)
        or not {"NH4", "NO3", "P2O5", "K2O"} <= source.keys()
        or not all(_finite_number(value) and 0 <= value <= 100 for value in source.values())
    ):
        raise ValueError("Invalid NPK source assay")
    if not record.get("analogue_only") and (
        set(source) != set(signature["comp"])
        or any(not isclose(value, 100 * signature["comp"][key], abs_tol=1e-9) for key, value in source.items())
    ):
        raise ValueError("Direct NPK source assay differs from target")


def _validate_reference_bank(records):
    """Adapt FlahaX table controls to the active bank, including unresolved evidence."""
    if not isinstance(records, dict) or not records:
        raise ValueError("Invalid solubility reference bank")
    for name, record in records.items():
        if not _nonblank(name) or not isinstance(record, dict):
            raise ValueError("Invalid solubility reference record")
        try:
            if not all(_nonblank(record.get(key)) for key in ("product", "source", "notes")):
                raise ValueError("Reference requires product, source and notes")
            fingerprint = record.get("material_fingerprint")
            if (
                not isinstance(fingerprint, str)
                or len(fingerprint) != 64
                or any(char not in "0123456789abcdef" for char in fingerprint)
            ):
                raise ValueError("Invalid reference material fingerprint")
            if "analogue_only" in record and not isinstance(record["analogue_only"], bool):
                raise ValueError("Invalid analogue qualification")
            review = record.get("analogue_review")
            if record.get("analogue_only"):
                if not isinstance(review, dict):
                    raise ValueError("Analogue requires a source review")
                if review.get("relation") not in _ANALOGUE_RELATIONS or not _nonblank(review.get("source_check")):
                    raise ValueError("Invalid analogue source review")
            elif review is not None:
                raise ValueError("Analogue source review cannot qualify a direct reference")
            if "product_document_id" in record and not _nonblank(record["product_document_id"]):
                raise ValueError("Invalid reference document identifier")
            signature = record.get("comparison_signature")
            if (
                not isinstance(signature, dict)
                or not _nonblank(signature.get("family_id"))
                or signature.get("unit") not in {"g", "mL"}
                or not _positive_number(signature.get("weight_factor"))
                or not isinstance(signature.get("comp"), dict)
                or not all(_finite_number(value) and value >= 0 for value in signature["comp"].values())
            ):
                raise ValueError("Invalid reference composition signature")
            _validate_npk_source_assay(record, signature)
            aqueous = record.get("assessment_kind") == "aqueous_solution"
            if aqueous != (signature["unit"] == "mL"):
                raise ValueError("Reference physical form and unit disagree")
            basis_review = record.get("basis_review")
            if not aqueous and record.get("source_basis") == "unknown_volume_basis":
                expected_missing = ["volume_denominator"]
                if not record.get("points"):
                    expected_missing.append("source_temperature")
                if (
                    not isinstance(basis_review, dict)
                    or not _nonblank(basis_review.get("source_check"))
                    or basis_review.get("missing") != expected_missing
                ):
                    raise ValueError("Ambiguous volume basis requires a source review and missing inputs")
            elif basis_review is not None:
                raise ValueError("Unresolved volume-basis review cannot qualify a resolved reference")
            unqualified = record.get("unqualified_source_value")
            if unqualified is not None and not _positive_number(unqualified):
                raise ValueError("Invalid unqualified source value")
            _validate_reference_curve(
                record, record.get("source_basis", "g_per_l_solution"), allow_empty=aqueous or unqualified is not None
            )
            guidance = record.get("stock_preparation_guidance")
            if guidance is not None and (
                aqueous
                or record.get("analogue_only")
                or not _nonblank(record.get("product_document_id"))
                or not isinstance(guidance, dict)
                or guidance.get("basis") != "g_per_l_water"
                or not _positive_number(guidance.get("value"))
                or not _nonblank(guidance.get("source"))
                or guidance.get("temperature_c") is not None
            ):
                raise ValueError("Invalid non-temperature-qualified stock preparation guidance")
            for field in ("water_basis_evidence", "standard_water_mass_evidence", "extended_water_mass_evidence"):
                if field not in record:
                    continue
                curve = record[field]
                if not isinstance(curve, dict):
                    raise ValueError("Invalid alternative reference")
                _validate_reference_curve(curve, curve.get("basis"))
                if field == "water_basis_evidence" and not _nonblank(curve.get("product_document_id")):
                    raise ValueError("Alternative commercial reference needs a document")
                if field == "extended_water_mass_evidence" and (
                    not record.get("standard_water_mass_evidence")
                    or curve["basis"] not in {"mass_percent_solute", "g_per_100g_water"}
                ):
                    raise ValueError("Extended reference needs an existing water-mass reference and valid basis")
            comparison = record.get("comparison_evidence")
            if comparison is not None and (
                not isinstance(comparison, dict)
                or not _nonblank(comparison.get("source"))
                or comparison.get("basis") not in _REFERENCE_BASES - _HYDRATE_BASES - {"unknown_volume_basis"}
                or not _finite_number(comparison.get("temperature_c"))
                or not _positive_number(comparison.get("value"))
            ):
                raise ValueError("Invalid independent comparison evidence")
        except ValueError as exc:
            raise ValueError(f"Invalid solubility reference {name}: {exc}") from exc
    return records


def limit_at(points, temperature_c, excluded_intervals=()):
    """Interpolate only between documented points; a single point is not a curve."""
    if not _finite_number(temperature_c):
        raise ValueError("Invalid solubility temperature")
    points = _validated_points(points)
    for temperature, value in points:
        if temperature == temperature_c:
            return value
    for (low, left), (high, right) in zip(points, points[1:], strict=False):
        if low < temperature_c < high:
            if any(start < high and end > low for start, end in excluded_intervals):
                return None
            return left + (right - left) * (temperature_c - low) / (high - low)
    return None


def hydrate_limit_g_per_kg_water(value, basis, masses):
    """Convert equilibrium on total solvent water to added hydrate per kg initial water."""
    anhydrous = masses["anhydrous_g_mol"]
    crystal_water = masses["crystal_water_g_mol"]
    if not all(_finite_number(v) and v > 0 for v in (value, anhydrous, crystal_water)):
        return None
    if basis == "mass_percent_anhydrous":
        if value >= 100:
            return None
        molality = 1000 * value / ((100 - value) * anhydrous)
    elif basis == "g_anhydrous_per_100g_total_water":
        molality = 10 * value / anhydrous
    elif basis == "mol_per_kg_total_water":
        molality = value
    else:
        raise ValueError("Unsupported hydrate equilibrium basis")
    remaining_water_fraction = 1 - molality * crystal_water / 1000
    if not isfinite(remaining_water_fraction) or remaining_water_fraction <= 0:
        return None
    return molality * (anhydrous + crystal_water) / remaining_water_fraction


def source_concentration_g_per_l(
    value, basis, *, water_mass_kg_per_l=None, water_liters_per_l=None, hydrate_masses=None
):
    """Normalize reference mass to a litre of actual finished stock, not an assumed density."""
    if not _finite_number(value) or value <= 0:
        return None
    if hydrate_masses is not None:
        if not _finite_number(water_mass_kg_per_l) or water_mass_kg_per_l <= 0:
            return None
        hydrate_per_kg = hydrate_limit_g_per_kg_water(value, basis, hydrate_masses)
        result = None if hydrate_per_kg is None else hydrate_per_kg * water_mass_kg_per_l
        return result if _finite_number(result) and result > 0 else None
    if basis == "g_per_l_solution":
        return value
    if (
        basis == "mass_percent_solute"
        and value < 100
        and _finite_number(water_mass_kg_per_l)
        and water_mass_kg_per_l > 0
    ):
        result = 1000 * value / (100 - value) * water_mass_kg_per_l
        return result if _finite_number(result) and result > 0 else None
    if basis == "g_per_100g_water" and _finite_number(water_mass_kg_per_l) and water_mass_kg_per_l > 0:
        result = value * 10 * water_mass_kg_per_l
        return result if _finite_number(result) and result > 0 else None
    if basis == "g_per_l_water" and _finite_number(water_liters_per_l) and water_liters_per_l > 0:
        result = value * water_liters_per_l
        return result if _finite_number(result) and result > 0 else None
    return None


def _selected_curve(record, product_document_id, water_mass_kg_per_l, temperatures=()):
    """Select the original reference basis before interpolation or conversion."""
    raw = record.get("water_basis_evidence")
    if raw and product_document_id == raw["product_document_id"]:
        return raw, "documented_basis_screen"
    standard = record.get("standard_water_mass_evidence")
    if standard and water_mass_kg_per_l is not None:
        extended = record.get("extended_water_mass_evidence")
        requested = [value for value in temperatures if value is not None]
        if extended and requested:
            low, high = min(requested), max(requested)
            primary_t = [t for t, _ in standard["points"]]
            extended_t = [t for t, _ in extended["points"]]
            if (
                not (min(primary_t) <= low and high <= max(primary_t))
                and min(extended_t) <= low
                and high <= max(extended_t)
            ):
                return extended, "documented_basis_screen"
        return standard, "documented_basis_screen"
    return {
        "basis": record.get("source_basis", "g_per_l_solution"),
        "points": record["points"],
        "source": record["source"],
        "excluded_intervals": record.get("excluded_intervals", []),
    }, ("historical_density_one_screen" if "source_basis" not in record else "documented_basis_screen")


def _npk_assay_comparison(record):
    source = record["npk_source_assay_percent"]
    target = {key: value * 100 for key, value in record["comparison_signature"]["comp"].items()}
    return {
        "source_percent": source,
        "target_percent": target,
        "difference_percentage_points": {
            key: target[key] - source[key] for key in sorted(source.keys() & target.keys())
        },
        "source_only": sorted(source.keys() - target.keys()),
        "target_only": sorted(target.keys() - source.keys()),
        "same_declared_assay": source.keys() == target.keys()
        and all(isclose(target[key], value, abs_tol=1e-9) for key, value in source.items()),
    }


def _aqueous_dose(record, milliliters_per_liter):
    signature = record["comparison_signature"]
    density = signature["weight_factor"]
    mass = milliliters_per_liter * density
    return {
        "nominal_density_g_per_ml": density,
        "volume_percent": milliliters_per_liter / 10,
        "nominal_mass_g_per_l": mass,
        "declared_nutrient_g_per_l": {key: mass * value for key, value in signature["comp"].items()},
        "density_is_nominal": True,
        "dilution_approved": False,
    }


def _screen_stock_solubility(
    name: str,
    unit: str,
    grams_per_liter: float,
    temperature_c: float | None,
    material_fingerprint: str,
    *,
    assay_fingerprint=None,
    product_document_id=None,
    water_mass_kg_per_l=None,
    water_liters_per_l=None,
    comparison_signature=None,
    reference_temperatures=(),
) -> dict:
    record, composition_match, ambiguous = _reference_for(name, comparison_signature)
    result = {
        "status": "not_checked",
        "temperature_c": temperature_c,
        "limit_g_per_l": None,
        "concentration_per_l": grams_per_liter,
        "concentration_unit": f"{unit}/L",
        "reference_occupancy_percent": None,
        "reference_headroom_g_per_l": None,
        "reference_product": None,
        "reference_grade": None,
        "reference_applicable": False,
        "mixture_approved": False,
    }
    if ambiguous:
        return {**result, "reason": "ambiguous_composition_reference"}
    if unit != "g":
        if (
            unit == "mL"
            and record
            and record.get("assessment_kind") == "aqueous_solution"
            and (composition_match or record["material_fingerprint"] == (assay_fingerprint or material_fingerprint))
        ):
            result.update(
                source=record["source"],
                reference_product=record["product"],
                reference_notes=record["notes"],
                assessment_kind="aqueous_solution",
                reference_applicable=True,
                aqueous_dose=_aqueous_dose(record, grams_per_liter),
            )
        return {**result, "reason": "unsupported_liquid_basis"}
    if record is None or record.get("assessment_kind") == "aqueous_solution":
        return {**result, "reason": "no_matching_product_and_basis"}
    basis = record.get("source_basis", "g_per_l_solution")
    required_document = record.get("product_document_id")
    result.update(
        source=record["source"],
        reference_product=record["product"],
        reference_grade=record.get("grade"),
        basis="single_product_g_per_l_solution_conservative_reference",
        grams_per_l=grams_per_liter,
        reference_notes=record["notes"],
        reference_source_basis=basis,
        analogue_only=record.get("analogue_only", False) or composition_match,
        composition_match=composition_match,
    )
    raw_document = (record.get("water_basis_evidence") or {}).get("product_document_id")
    use_assay = required_document or (raw_document is not None and product_document_id == raw_document)
    if not composition_match and record["material_fingerprint"] != (
        assay_fingerprint if use_assay else material_fingerprint
    ):
        return {**result, "reason": "product_analysis_mismatch"}
    if not composition_match and required_document and required_document != product_document_id:
        return {**result, "reason": "product_document_required"}
    result.update(
        reference_applicable=True,
        reference_source_points=record["points"],
        comparison_evidence=None if composition_match else record.get("comparison_evidence"),
        unqualified_source_value=record.get("unqualified_source_value"),
        evidence_kind=record.get("evidence_kind"),
        measurement_uncertainty=record.get("measurement_uncertainty"),
        hydrate_masses=record.get("hydrate_masses"),
        standard_water_mass_evidence=record.get("standard_water_mass_evidence"),
    )
    if record.get("analogue_review"):
        result["analogue_review"] = record["analogue_review"]
    if record.get("npk_source_assay_percent"):
        result["npk_assay_comparison"] = _npk_assay_comparison(record)
    guidance = record.get("stock_preparation_guidance")
    if guidance is not None and not composition_match:
        normalized = source_concentration_g_per_l(
            guidance["value"], guidance["basis"], water_liters_per_l=water_liters_per_l
        )
        result["stock_preparation_guidance"] = {
            **guidance,
            "normalized_g_per_l": normalized,
            "above_recommendation": None if normalized is None else grams_per_liter > normalized,
            "is_saturation_limit": False,
        }
    comparison = result["comparison_evidence"]
    if comparison and temperature_c == comparison["temperature_c"]:
        comparison_limit = source_concentration_g_per_l(
            comparison["value"], comparison["basis"], water_liters_per_l=water_liters_per_l
        )
        if comparison_limit is not None:
            result.update(
                comparison_limit_g_per_l=comparison_limit,
                comparison_occupancy_percent=100 * grams_per_liter / comparison_limit,
                comparison_headroom_g_per_l=comparison_limit - grams_per_liter,
            )
    if basis == "unknown_volume_basis":
        return {
            **result,
            "basis_review": record["basis_review"],
            "reason": "ambiguous_source_basis",
        }
    if not record["points"]:
        return {**result, "reason": "reference_temperature_unspecified"}
    if temperature_c is None:
        return {**result, "reason": "missing_temperature"}
    curve, kind = _selected_curve(
        record, product_document_id, water_mass_kg_per_l, reference_temperatures or (temperature_c,)
    )
    basis, points = curve["basis"], curve["points"]
    result.update(
        reference_source_basis=basis,
        reference_source_points=points,
        source=curve["source"],
        reference_notes=curve.get("notes", record["notes"]),
        reference_excluded_intervals=curve.get("excluded_intervals", []),
        reference_limit_kind=kind,
        density_assumed_g_per_ml=1.0 if kind == "historical_density_one_screen" else None,
    )
    if record.get("water_basis_evidence"):
        result["water_basis_evidence"] = record["water_basis_evidence"]
    if kind == "historical_density_one_screen":
        requirements = []
        if raw_document is not None and product_document_id != raw_document:
            requirements.append("product_document_required")
        if (record.get("standard_water_mass_evidence") or raw_document) and water_mass_kg_per_l is None:
            requirements.append("missing_preparation_water_mass")
        result["historical_reference_requirements"] = requirements
    value = limit_at(points, temperature_c, curve.get("excluded_intervals", ()))
    if value is None:
        return {**result, "reason": "temperature_outside_reference"}
    result["reference_source_value"] = value
    result["reference_temperature_method"] = (
        "documented_point" if any(t == temperature_c for t, _ in points) else "linear_interpolation"
    )
    hydrate_masses = curve.get("hydrate_masses", record.get("hydrate_masses"))
    result["hydrate_masses"] = hydrate_masses
    limit = source_concentration_g_per_l(
        value,
        basis,
        water_mass_kg_per_l=water_mass_kg_per_l,
        water_liters_per_l=water_liters_per_l,
        hydrate_masses=hydrate_masses,
    )
    if limit is None:
        if hydrate_masses is not None or basis in {"g_per_100g_water", "mass_percent_solute"}:
            reason = "missing_preparation_water_mass" if water_mass_kg_per_l is None else "invalid_reference_conversion"
        elif basis == "g_per_l_water":
            reason = (
                "missing_preparation_water_volume" if water_liters_per_l is None else "invalid_reference_conversion"
            )
        else:
            reason = "invalid_reference_conversion"
        return {**result, "reason": reason}
    if hydrate_masses is not None:
        result["reference_limit_kind"] = "binary_equilibrium_mass_balance"
    if record.get("analogue_only") or composition_match or curve.get("equilibrium_only"):
        return {
            **result,
            "reference_limit_kind": "chemical_analogue_screen",
            "equilibrium_only": bool(curve.get("equilibrium_only")),
            "analogue_limit_g_per_l": limit,
            "analogue_occupancy_percent": 100 * grams_per_liter / limit,
            "analogue_headroom_g_per_l": limit - grams_per_liter,
            "reason": "chemical_analogue_not_grade_measurement",
        }
    return {
        **result,
        "limit_g_per_l": limit,
        "reference_occupancy_percent": 100 * (grams_per_liter / limit),
        "reference_headroom_g_per_l": limit - grams_per_liter,
        "status": "above_reference" if grams_per_liter > limit else "within_reference",
    }


def screen_stock_solubility(name, unit, grams_per_liter, temperature_c, material_fingerprint, **reference_options):
    """Report source qualification as well as the single-product calculation."""
    if not _finite_number(grams_per_liter) or grams_per_liter < 0:
        raise ValueError("Invalid stock concentration")
    if temperature_c is not None and not _finite_number(temperature_c):
        raise ValueError("Invalid stock temperature")
    result = _screen_stock_solubility(
        name, unit, grams_per_liter, temperature_c, material_fingerprint, **reference_options
    )
    numeric_fields = (
        "reference_occupancy_percent",
        "reference_headroom_g_per_l",
        "comparison_occupancy_percent",
        "comparison_headroom_g_per_l",
        "analogue_occupancy_percent",
        "analogue_headroom_g_per_l",
    )
    if any(result.get(key) is not None and not _finite_number(result[key]) for key in numeric_fields):
        raise ValueError("Stock solubility result must be finite")
    dose = result.get("aqueous_dose")
    if dose is not None and not all(
        _finite_number(value)
        for value in (dose["nominal_mass_g_per_l"], *dose["declared_nutrient_g_per_l"].values())
    ):
        raise ValueError("Stock solubility result must be finite")
    points = result.get("reference_source_points") or []
    kind = result.get("reference_limit_kind")
    method = result.get("reference_temperature_method")
    limit = result.get("limit_g_per_l")
    qualified = limit is not None and kind != "historical_density_one_screen"
    unverified = ["mixture"]
    if result.get("density_assumed_g_per_ml") is not None:
        unverified.append("historical_density_one_screen")
    if result.get("reason"):
        unverified.append(result["reason"])
    unverified.extend(result.get("historical_reference_requirements", []))
    unverified.extend((result.get("basis_review") or {}).get("missing", []))
    if result.get("reason") == "reference_temperature_unspecified":
        unverified.append("source_temperature")
    result["qualification"] = {
        "scope": "single_product",
        "qualified_reference_screen": qualified,
        "source_temperature_range_c": [min(t for t, _ in points), max(t for t, _ in points)] if points else None,
        "source_temperature_c": temperature_c if method == "documented_point" else None,
        "tank_temperature_c": temperature_c,
        "temperature_method": method,
        "basis": result.get("reference_source_basis"),
        "reference_limit_kind": kind,
        "unverified": list(dict.fromkeys(unverified)),
        "analogue_relation": (result.get("analogue_review") or {}).get("relation"),
        "mixture_approved": False,
    }
    return result


def _temperature_guidance(samples, qualified, current_c, minimum_c):
    """Conditional single-product guidance, only on a qualified monotonic reference interval."""
    if not qualified or len(samples) < 2:
        return None
    limits = [sample["limit_g_per_l"] for sample in samples]
    sources = {(sample["source"], sample["reference_source_basis"]) for sample in samples}
    if len(sources) != 1:
        return None
    increasing = all(a <= b for a, b in zip(limits, limits[1:], strict=False)) and limits[0] < limits[-1]
    decreasing = all(a >= b for a, b in zip(limits, limits[1:], strict=False)) and limits[0] > limits[-1]
    checked = {sample["temperature_c"]: sample for sample in samples}
    anchor = next(
        (checked[t] for t in (current_c, minimum_c) if t in checked and checked[t]["status"] == "above_reference"),
        None,
    )
    if anchor is None or not (increasing or decreasing):
        return None
    suitable = [sample for sample in samples if sample["status"] == "within_reference"]
    if not suitable:
        return None
    target = suitable[0] if increasing else suitable[-1]
    return {
        "direction": "warming" if increasing else "cooling",
        "from_temperature_c": anchor["temperature_c"],
        "checked_temperature_c": target["temperature_c"],
        "from_limit_g_per_l": anchor["limit_g_per_l"],
        "checked_limit_g_per_l": target["limit_g_per_l"],
        "source": target["source"],
        "basis": target["reference_source_basis"],
        "scope": "single_product_conditional_reference_not_mixture_approval",
    }


def screen_stock_temperature_range(
    name: str,
    unit: str,
    grams_per_liter: float,
    minimum_c: float | None,
    current_c: float | None,
    maximum_c: float | None,
    material_fingerprint: str,
    **reference_options,
) -> dict:
    """Check measured/expected temperatures and all intervening reference knots.

    The extrema of a piecewise-linear reference occur at its knots or endpoints.
    An incomplete reference range is never reported as entirely within reference.
    """
    known = [value for value in (minimum_c, current_c, maximum_c) if value is not None]
    if not all(_finite_number(value) for value in known):
        raise ValueError("Invalid stock temperature")
    if known != sorted(known):
        raise ValueError("Temperature must satisfy minimum <= current <= maximum")
    temperatures = set(known)
    record, _, _ = _reference_for(name, reference_options.get("comparison_signature"))
    bounded = minimum_c is not None and maximum_c is not None
    options = {**reference_options, "reference_temperatures": tuple(sorted(temperatures))}
    probe = screen_stock_solubility(name, unit, grams_per_liter, current_c, material_fingerprint, **options)
    if bounded and record is not None and probe["reference_applicable"]:
        curve, _ = _selected_curve(
            record,
            reference_options.get("product_document_id"),
            reference_options.get("water_mass_kg_per_l"),
            options["reference_temperatures"],
        )
        temperatures.update(t for t, _ in curve["points"] if minimum_c <= t <= maximum_c)
        for start, end in curve.get("excluded_intervals", ()):
            left, right = max(start, minimum_c), min(end, maximum_c)
            if left < right:
                temperatures.add((left + right) / 2)
    samples = [
        screen_stock_solubility(name, unit, grams_per_liter, t, material_fingerprint, **options)
        for t in sorted(temperatures)
    ]
    checked = [sample for sample in samples if sample["limit_g_per_l"] is not None]
    worst = min(checked, key=lambda sample: sample["limit_g_per_l"], default=None)
    full = bounded and bool(samples) and len(samples) == len(checked)
    qualified = full and all(sample["qualification"]["qualified_reference_screen"] for sample in samples)
    status = (
        "above_reference"
        if any(sample["status"] == "above_reference" for sample in checked)
        else "within_reference"
        if full
        else "not_checked"
    )
    return {
        "status": status,
        "minimum_c": minimum_c,
        "current_c": current_c,
        "maximum_c": maximum_c,
        "coverage": "full_reference_interval" if full else "incomplete",
        "qualified_coverage": "full_reference_interval" if qualified else "incomplete",
        "worst_checked": worst,
        "temperature_guidance": _temperature_guidance(samples, qualified, current_c, minimum_c),
        "samples": samples,
    }
