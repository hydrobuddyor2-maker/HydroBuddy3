# SPDX-FileCopyrightText: 2026 Flaha. Created by Rafat A. Al Khashan.
# SPDX-License-Identifier: Apache-2.0
"""Assay/identity boundary adapted from FlahaX material_chemistry."""

import hashlib
import json
import math
import re
from dataclasses import replace
from functools import lru_cache
from importlib.resources import files
from uuid import uuid4

from .chemistry import COMP_COLS, FORM_ELEMENT_RULES, OXIDE_ELEMENT_RULES

# (Horticalc assay column, formal charge), adapted from FlahaX ION_TABLE/COMPLEXES.
ION_FORMS = {
    "NH4+": ("NH4", 1),
    "K+": ("K2O", 1),
    "Na+": ("Na2O", 1),
    "Ca+2": ("CaO", 2),
    "Mg+2": ("MgO", 2),
    "Fe+2": ("Fe", 2),
    "Fe+3": ("Fe", 3),
    "Mn+2": ("Mn", 2),
    "Zn+2": ("Zn", 2),
    "Cu+2": ("Cu", 2),
    "NO3-": ("NO3", -1),
    "H2PO4-": ("P2O5", -1),
    "HPO4-2": ("P2O5", -2),
    "PO4-3": ("P2O5", -3),
    "SO4-2": ("SO4", -2),
    "Cl-": ("Cl", -1),
    "CO3-2": ("CO3", -2),
    "HCO3-": ("HCO3", -1),
    "OH-": (None, -1),
    "MoO4-2": ("Mo", -2),
    "B(OH)4-": ("B", -1),
    "B(OH)3": ("B", 0),
    "H3PO4": ("P2O5", 0),
    "HNO3": ("NO3", 0),
    "CO(NH2)2": ("UREA", 0),
    "citrate": (None, -3),
    "Fe(III)-EDTA": ("Fe", -1),
    "Mn-EDTA": ("Mn", -2),
    "Zn-EDTA": ("Zn", -2),
    "Cu-EDTA": ("Cu", -2),
    "Fe(III)-DTPA": ("Fe", -2),
    "Fe(III)-o,o-EDDHA": ("Fe", -1),
}
TRACE_FORMS = frozenset(("Fe", "Mn", "Zn", "Cu"))
CHELATED = frozenset(ion for ion in ION_FORMS if "EDTA" in ion or "DTPA" in ion or "EDDHA" in ion)


@lru_cache(maxsize=1)
def _catalogue():
    data = json.loads(files(__package__).joinpath("material_identities.json").read_text(encoding="utf-8"))
    return {row["id"]: row for row in data["identities"]}, data["reviewed_catalogue_links"]


@lru_cache(maxsize=1)
def _commercial_documents():
    data = json.loads(files(__package__).joinpath("material_identities.json").read_text(encoding="utf-8"))
    return {row["id"]: row for row in data.get("commercial_product_documents", [])}


@lru_cache(maxsize=1)
def _theoretical_assay_references():
    data = json.loads(files(__package__).joinpath("material_identities.json").read_text(encoding="utf-8"))
    return data.get("theoretical_assay_references", {})


def theoretical_assay_evidence(material, mm):
    """Compare a named pure formula or nominal binary solution, not a batch assay."""
    references = _theoretical_assay_references()
    ref = references.get(catalogue_reference_material(material, references).name)
    if ref is None:
        return None
    expected = {
        key: count
        * mm["N" if key in ("NH4", "NO3", "UREA") else key]
        * ref["nominal_mass_fraction"]
        / ref["molar_mass_g_mol"]
        for key, count in ref["assay_column_counts"].items()
    }
    actual = {key: value for key, value in material.comp.items() if value}
    differences = {
        key: 100 * (actual.get(key, 0) - expected.get(key, 0)) for key in sorted(actual.keys() | expected.keys())
    }
    density = ref["reference_density_g_per_ml"]
    density_matches = (
        not material.liquid and material.weight_factor == 1
        if density is None
        else material.liquid and math.isclose(material.weight_factor, density, rel_tol=0, abs_tol=1e-8)
    )
    return {
        **json.loads(json.dumps(ref)),
        "reference_mass_fractions": expected,
        "differences_percentage_points": differences,
        "density_matches_reference": density_matches,
        "status": (
            "reference_consistent"
            if density_matches and all(abs(value) <= 0.05 for value in differences.values())
            else "assay_differs_from_reference"
        ),
        "comparison_rounding_percentage_points": 0.05,
        "qualification": "Formula or nominal solution comparison only; not a verified commercial batch or purity.",
    }


@lru_cache(maxsize=1)
def _commercial_assay_reconciliations():
    data = json.loads(files(__package__).joinpath("material_identities.json").read_text(encoding="utf-8"))
    return data.get("commercial_assay_reconciliations", {})


def commercial_reconciliation(material):
    """Bind a documented decision to the reviewed assay, not just the product name."""
    records = _commercial_assay_reconciliations()
    record = records.get(catalogue_reference_material(material, records).name)
    if record is None:
        return None
    actual = {key: value for key, value in material.comp.items() if value}
    expected = record["reviewed_mass_fractions"]
    matches = (
        not material.liquid
        and material.weight_factor == 1
        and set(actual) == set(expected)
        and all(math.isclose(actual[key], value, rel_tol=0, abs_tol=1e-10) for key, value in expected.items())
    )
    return {
        **json.loads(json.dumps(record)),
        "reviewed_assay_matches": matches,
        "review_status": "documented_decision" if matches else "assay_changed_requires_review",
    }


@lru_cache(maxsize=1)
def _family_catalogue():
    data = json.loads(files(__package__).joinpath("material_identities.json").read_text(encoding="utf-8"))
    return data["material_families"], data["material_family_templates"]


def material_families():
    return json.loads(json.dumps(list(_family_catalogue()[0].values()), ensure_ascii=False))


def material_family(material):
    families, templates = _family_catalogue()
    reference = catalogue_reference_material(material, templates)
    return families.get(material.family_id or templates.get(reference.name, "other"))


@lru_cache(maxsize=1)
def _chemical_catalogue_ids():
    data = json.loads(files(__package__).joinpath("material_identities.json").read_text(encoding="utf-8"))
    return data["chemical_catalogue_ids"]


def is_custom_catalogue_id(identifier):
    return isinstance(identifier, str) and re.fullmatch(r"user-[0-9a-f]{32}", identifier) is not None


def new_custom_catalogue_id():
    return "user-" + uuid4().hex


def validate_catalogue_id(identifier):
    if (
        identifier is not None
        and identifier not in _chemical_catalogue_ids().values()
        and not is_custom_catalogue_id(identifier)
    ):
        raise ValueError("Unknown factory fertilizer identifier")


def validate_catalogue_aliases(identifier, aliases):
    if not isinstance(aliases, (tuple, list)) or any(
        not isinstance(name, str) or not name.strip() or name != name.strip() for name in aliases
    ):
        raise ValueError("Invalid fertilizer catalogue aliases")
    if aliases and not is_custom_catalogue_id(identifier):
        raise ValueError("Only custom materials may declare historical names")
    if len(set(aliases)) != len(aliases):
        raise ValueError("Duplicate fertilizer catalogue aliases")


def fertilizer_catalogue_id(material):
    """Use the stored ID; old files retain their explicitly mapped identity."""
    return material.catalogue_id or _chemical_catalogue_ids().get(material.name)


def catalogue_reference_material(material, references):
    """Use the fixed identity to locate historical or migrated evidence keys.

    The returned view changes only the name used in the original evidence
    hash. All current assay, density and declaration fields are retained.
    A family/name similarity is never sufficient to inherit factory evidence.
    """
    identifier = material.catalogue_id
    if identifier is None:
        return material
    if identifier in references:
        return replace(material, name=identifier)
    originals = [name for name, value in _chemical_catalogue_ids().items() if value == identifier]
    if len(originals) == 1:
        return replace(material, name=originals[0])
    # Do not fall back to a potentially unrelated display title.
    return replace(material, name=identifier)


def active_catalogue_reference_map(materials):
    """Stable public identifiers resolve to one active record, never another grade."""
    result = {}
    for name, material in materials.items():
        identifier = fertilizer_catalogue_id(material)
        if identifier is None or identifier == name:
            continue
        if identifier in materials or identifier in result:
            raise ValueError(f"Ambiguous fertilizer identifier: {identifier}")
        result[identifier] = name
    return result


def chemical_catalogue_identity(material):
    """Brand-neutral record metadata; never infer a chemical species from a family."""
    family = material_family(material)
    catalogue_id = fertilizer_catalogue_id(material)
    if family is None or (catalogue_id is None and not material.family_id):
        return None
    comp = material.comp

    def percent(key):
        return format(100 * comp.get(key, 0), ".8g")

    nitrogen = math.fsum(comp.get(key, 0) for key in ("NO3", "NH4", "UREA"))
    npk = "-".join((format(nitrogen * 100, ".8g"), percent("P2O5"), percent("K2O")))
    if family["id"] == "npk":
        label = label_fa = f"NPK {npk}"
    else:
        label, label_fa = family["label"], family["label_fa"]
    formula = None
    if material.chemistry_identity is None:
        catalogue, links = _catalogue()
        reference = catalogue_reference_material(material, links)
        link = links.get(reference.name)
        if link and link["assay_fingerprint"] == assay_fingerprint(reference):
            formula = catalogue[link["identity_id"]]["formula"]
    if formula:
        label += f" ({formula})"
        label_fa += f" ({formula})"
    captions = {"NO3": "NO3-N", "NH4": "NH4-N", "UREA": "Urea-N"}
    fields = [
        f"{captions.get(key, key)} {percent(key)}%"
        for key in sorted(comp)
        if comp[key] != 0 or material.label_source is not None
    ]
    assay = "; ".join(fields)
    suffix = f" [{catalogue_id}]" if catalogue_id else ""
    return {
        "id": catalogue_id,
        "catalogue_name": material.name,
        "persisted_id": material.catalogue_id,
        "legacy_names": sorted(
            set(material.catalogue_aliases)
            | {name for name, identifier in _chemical_catalogue_ids().items() if identifier == catalogue_id}
        ),
        "family_id": family["id"],
        "label": f"{label} — {assay}{suffix}" if assay else label + suffix,
        "label_fa": f"{label_fa} — {assay}{suffix}" if assay else label_fa + suffix,
        "npk": npk,
        "analysis_basis": "mass_fraction_of_product",
        "formula": formula,
        "identity_verified": False,
    }


def validate_label_metadata(family_id, label_source):
    if family_id is not None and family_id not in _family_catalogue()[0]:
        raise ValueError("Unknown fertilizer family")
    if label_source is not None and (
        not isinstance(label_source, str) or not label_source.strip() or len(label_source) > 4000
    ):
        raise ValueError("Label source must be nonempty text")


def normalize_label_percent(label, mm):
    """As-sold mass percent; N forms are elemental N, not ion mass."""
    alternatives = {
        "P": ("P2O5", mm["P2O5"] / (2 * mm["P"])),
        "K": ("K2O", mm["K2O"] / (2 * mm["K"])),
        "Ca": ("CaO", mm["CaO"] / mm["Ca"]),
        "Mg": ("MgO", mm["MgO"] / mm["Mg"]),
        "Na": ("Na2O", mm["Na2O"] / (2 * mm["Na"])),
        "S": ("SO4", mm["SO4"] / mm["S"]),
        "SO3": ("SO4", mm["SO4"] / mm["SO3"]),
        "Si": ("SiO2", mm["SiO2"] / mm["Si"]),
    }
    result = {}
    seen = set()
    total_n = None
    for key, value in label.items():
        if not math.isfinite(value) or not 0 <= value <= 100:
            raise ValueError("Label percentages must be between 0 and 100")
        if key == "N_total":
            total_n = value
            continue
        if key in COMP_COLS:
            column, factor = key, 1
        elif key in alternatives:
            column, factor = alternatives[key]
        else:
            raise ValueError(f"Unknown label nutrient form: {key}")
        if column in seen:
            raise ValueError(f"Duplicate label basis for {column}")
        seen.add(column)
        result[column] = value * factor / 100
    if total_n is not None and not math.isclose(
        total_n, 100 * sum(result.get(key, 0) for key in ("NO3", "NH4", "UREA")), abs_tol=1e-6
    ):
        raise ValueError("Total N must equal the declared nitrate-N, ammonium-N and urea-N; do not guess the split")
    if not any(result.values()):
        raise ValueError("Enter at least one positive declared nutrient percentage")
    validate_assay_mass(result, mm)
    return result


def reference_identities():
    return json.loads(json.dumps(list(_catalogue()[0].values()), ensure_ascii=False))


def assay_fingerprint(material):
    """Preserve the existing single-product solubility reference fingerprint."""
    data = {
        "name": material.name,
        "liquid": material.liquid,
        "weight_factor": float(material.weight_factor),
        "comp": {key: float(value) for key, value in material.comp.items() if value},
    }
    return hashlib.sha256(json.dumps(data, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()


def _check_ions(ions):
    if not isinstance(ions, dict) or not ions or len(ions) > len(ION_FORMS):
        raise ValueError("ion_forms must map known ions to positive counts")
    for ion, count in ions.items():
        if (
            ion not in ION_FORMS
            or isinstance(count, bool)
            or not isinstance(count, (int, float))
            or not math.isfinite(count)
            or not 0 < count <= 1e6
        ):
            raise ValueError(f"Invalid declared ion or count: {ion}")
    net = math.fsum(ION_FORMS[ion][1] * count for ion, count in ions.items())
    absolute = math.fsum(abs(ION_FORMS[ion][1]) * count for ion, count in ions.items())
    if abs(net) > 1e-6 * absolute:
        raise ValueError("Declared formula ions do not balance")


def validate_identity_declaration(declaration):
    if declaration is None:
        return
    fields = {"identity_id", "ion_forms", "product_document_id", "source"}
    if not isinstance(declaration, dict) or set(declaration) - fields:
        raise ValueError("Chemical identity requires identity_id, ion_forms or product_document_id and source")
    source = declaration.get("source")
    if not isinstance(source, str) or not source.strip() or len(source) > 4000:
        raise ValueError("Chemical identity requires a nonempty evidence source")
    reference = declaration.get("identity_id")
    ions = declaration.get("ion_forms")
    document = declaration.get("product_document_id")
    if sum(value is not None for value in (reference, ions, document)) != 1:
        raise ValueError("Declare exactly one of identity_id, ion_forms or product_document_id")
    if document is not None:
        if not isinstance(document, str) or document not in _commercial_documents():
            raise ValueError("Unknown commercial product document")
    elif reference is not None:
        if not isinstance(reference, str) or reference not in _catalogue()[0]:
            raise ValueError("Unknown reference material identity")
    else:
        _check_ions(ions)


def _elemental_percent(comp, mm):
    result = {}
    for key, value in comp.items():
        if key in ("NH4", "NO3", "UREA"):
            result[f"N_{key}"] = 100 * value
        elif key in OXIDE_ELEMENT_RULES or key in FORM_ELEMENT_RULES:
            element, count = (OXIDE_ELEMENT_RULES | FORM_ELEMENT_RULES)[key]
            result[element] = result.get(element, 0.0) + 100 * value * count * mm[element] / mm[key]
        elif key == "HCO3":
            result[key] = 100 * value
    return result


def validate_assay_mass(comp, mm):
    """Reject impossible nutrient mass without summing oxide-equivalent fractions."""
    if any(key not in COMP_COLS or not math.isfinite(value) or value < 0 for key, value in comp.items()):
        raise ValueError("Invalid nutrient value")
    percentages = _elemental_percent(comp, mm).values()
    if (
        any(not math.isfinite(value) or value > 100 + 1e-8 for value in percentages)
        or math.fsum(percentages) > 100 + 1e-8
    ):
        raise ValueError("Declared elemental mass exceeds 100 percent")


def _document_form(key, percent, mm):
    if key == "SO3":
        return "SO4", percent / 100 * mm["SO4"] / mm["SO3"]
    return key, percent / 100


def _document_assay_bounds(analysis, mm):
    """Convert explicit bounds only; duplicate equivalent label bases are not additive."""
    expected = {}
    contributions = {}
    for form, band in analysis.items():
        column, fraction = _document_form(form, band["nominal"], mm)
        if column in expected:
            raise ValueError(f"Duplicate document assay basis for {column}")
        expected[column] = fraction
        for element, _ in _elemental_percent({column: fraction}, mm).items():
            bounds = {}
            for side in ("minimum", "maximum"):
                value = band.get(side)
                if value is not None:
                    if form in ("NH4", "NO3", "UREA", "HCO3", "Cl", "Fe", "Mn", "Cu", "Zn", "B", "Mo"):
                        # The document already states mass percent for this
                        # field; do not introduce a divide/multiply round trip.
                        bounds[side] = value
                    else:
                        _, bound_fraction = _document_form(form, value, mm)
                        bounds[side] = _elemental_percent({column: bound_fraction}, mm)[element]
            contributions.setdefault(element, []).append(bounds)
    intervals = {}
    for element, parts in contributions.items():
        bounds = {
            side: math.fsum(part[side] for part in parts) if all(side in part for part in parts) else None
            for side in ("minimum", "maximum")
        }
        if any(value is not None for value in bounds.values()):
            intervals[element] = bounds
    return expected, intervals


def commercial_assay_evidence(material, mm):
    """Compare exact document candidates without substituting a commercial assay or identity."""
    declared = material.chemistry_identity
    selected = declared.get("product_document_id") if isinstance(declared, dict) else None
    actual = {key: value for key, value in material.comp.items() if value}
    rows = []
    matched = []
    for doc in _commercial_documents().values():
        # Migrated documents bind to a stable record ID; the original product
        # name is source provenance only. Historical documents retain their key.
        catalogue_key = doc.get("catalogue_id", doc["product_name"])
        reference = catalogue_reference_material(material, {catalogue_key})
        if catalogue_key != reference.name and doc["id"] != selected:
            continue
        expected, intervals = _document_assay_bounds(doc["analysis"], mm)
        exact = (
            catalogue_key == reference.name
            and doc["analysis_basis"] == "mass_percent_of_sold_product"
            and doc["liquid"] == material.liquid
            and doc["weight_factor"] == material.weight_factor
            and set(expected) == set(actual)
            and all(math.isclose(actual[key], value, rel_tol=0, abs_tol=1e-10) for key, value in expected.items())
        )
        if exact:
            matched.append(doc["id"])
        rows.append(
            {
                **json.loads(json.dumps(doc)),
                "assay_matches": exact,
                "expected_bank_mass_fractions": (
                    expected if doc["analysis_basis"] == "mass_percent_of_sold_product" else None
                ),
                "document_mass_fractions": expected,
                "elemental_mass_percent": _elemental_percent(expected, mm),
                "elemental_specification_bounds_percent": intervals,
                "complete_two_sided_bounds": sorted(
                    key for key, band in intervals.items() if all(value is not None for value in band.values())
                ),
            }
        )
    return {
        "status": (
            "explicit_document_match"
            if selected in matched
            else "explicit_document_mismatch"
            if selected is not None
            else "matching_document_candidates"
            if matched
            else "assay_differs_from_documents"
            if rows
            else "no_product_specific_document"
        ),
        "selected_document_id": selected if selected in matched else None,
        "matching_document_ids": matched,
        "documents": rows,
        "qualification": "Label evidence only; not lot verification or assignment of equilibrium species.",
    }


def _stoichiometric_scales(comp, ions, mm):
    """Formula-unit mol/g inferred independently from each stated form.

    A difference is evidence for label reconciliation, not license to replace
    the assay. No tolerance is presented as a manufacturer specification.
    """
    counts = {}
    for ion, count in ions.items():
        field = ION_FORMS[ion][0]
        if field is not None:
            counts[field] = counts.get(field, 0.0) + count
    scales = {}
    for key, count in counts.items():
        if key not in comp:
            continue
        if key in ("NH4", "NO3", "UREA"):
            amount = comp[key] / (mm["N"] * (2 if key == "UREA" else 1))
        elif key in OXIDE_ELEMENT_RULES:
            amount = comp[key] * OXIDE_ELEMENT_RULES[key][1] / mm[key]
        else:
            amount = comp[key] / mm[key]
        scales[key] = amount / count
    return scales


def audit_material(material, mm):
    fingerprint = assay_fingerprint(material)
    comp = {key: value for key, value in material.comp.items() if value}
    catalogue, links = _catalogue()
    declared = material.chemistry_identity
    reference = catalogue_reference_material(material, links)
    link = links.get(reference.name)
    result = {
        "name": material.name,
        "assay_fingerprint": fingerprint,
        "status": "identity_unknown",
        "basis": "declared_assay_only",
        "identity_id": None,
        "source": None,
        "ion_forms": None,
        "elemental_analysis_percent": {},
        "issues": [],
        "species_assignment": "not_inferred",
        "blocks_equilibrium": False,
        "physical_approval": False,
        "nominal_assay_valid": False,
    }
    invalid = sorted(key for key, value in comp.items() if not math.isfinite(value) or value < 0)
    foreign_columns = sorted(set(comp) - set(COMP_COLS))
    if invalid or foreign_columns:
        result.update(status="analysis_invalid", blocks_equilibrium=True)
        result["issues"].append({"code": "invalid_or_unmapped_assay", "fields": invalid + foreign_columns})
        return result
    try:
        validate_assay_mass(material.comp, mm)
    except ValueError as exc:
        result.update(status="analysis_invalid", blocks_equilibrium=True)
        result["issues"].append({"code": "invalid_assay_mass", "details": str(exc)})
        return result
    # Nominal calculation does not depend on batch certificates or ionic identity.
    result["nominal_assay_valid"] = True
    result["elemental_analysis_percent"] = _elemental_percent(comp, mm)
    if material.label_source is not None:
        result["label_assay_fields"] = {
            "declared": sorted(material.comp),
            "explicit_zero": sorted(key for key, value in material.comp.items() if value == 0),
            "not_declared": sorted(set(COMP_COLS) - material.comp.keys()),
        }
    result["commercial_evidence"] = commercial_assay_evidence(material, mm)
    result["theoretical_evidence"] = theoretical_assay_evidence(material, mm)
    review = commercial_reconciliation(material)
    result["commercial_reconciliation"] = review
    if review and review["reviewed_assay_matches"] and review["unquantified_fields"]:
        result["issues"].append({"code": "commercial_components_unquantified", "fields": review["unquantified_fields"]})
    record = None
    ions = None
    if declared is not None:
        try:
            validate_identity_declaration(declared)
        except ValueError as exc:
            result.update(status="identity_inconsistent", blocks_equilibrium=True)
            result["issues"].append({"code": "invalid_identity", "details": str(exc)})
            return result
        if declared.get("product_document_id") is not None:
            evidence = result["commercial_evidence"]
            if evidence["selected_document_id"] is None:
                result.update(status="identity_unbound", blocks_equilibrium=True)
                result["issues"].append({"code": "commercial_document_assay_mismatch"})
            else:
                result.update(
                    basis="user_declared_product_document", source=declared["source"], blocks_equilibrium=True
                )
                result["issues"].append({"code": "commercial_document_not_full_ionic_identity"})
            return result
        record = catalogue.get(declared.get("identity_id"))
        ions = record["ion_forms"] if record is not None else declared["ion_forms"]
        result.update(basis="user_declared_identity", source=declared["source"])
    elif link and link["assay_fingerprint"] == assay_fingerprint(reference):
        record = catalogue[link["identity_id"]]
        ions = record["ion_forms"]
        result.update(basis="reviewed_catalogue_assay_match", source=link["source"])
    elif link:
        result.update(status="identity_unbound", blocks_equilibrium=True)
        result["issues"].append({"code": "reviewed_assay_changed"})
    if ions is None:
        if material.label_source is not None:
            result["blocks_equilibrium"] = True
            result["issues"].append({"code": "user_label_not_full_ionic_identity"})
        trace = sorted(TRACE_FORMS & comp.keys())
        if trace:
            result["issues"].append({"code": "trace_identity_missing", "fields": trace})
            result["blocks_equilibrium"] = True
        return result
    result.update(identity_id=record["id"] if record else None, ion_forms=dict(ions))
    if record:
        result["reference_formula"] = record["formula"]
        result["reference_status"] = record["status"]
        result["reference_comparator"] = record["comparator"]
        result["reference_hydration"] = record["hydration"]
    try:
        _check_ions(ions)
    except ValueError as exc:
        result.update(status="identity_inconsistent", blocks_equilibrium=True)
        result["issues"].append({"code": "invalid_identity", "details": str(exc)})
        return result
    allowed = {ION_FORMS[ion][0] for ion in ions} - {None}
    foreign = sorted(comp.keys() - allowed)
    missing = sorted(allowed - comp.keys())
    result["status"] = "identity_compatible"
    result["species_assignment"] = "declared_identity_only_not_equilibrium_species"
    if foreign:
        result.update(status="identity_inconsistent", blocks_equilibrium=True)
        result["issues"].append({"code": "assay_not_carried_by_ions", "fields": foreign})
    if missing:
        if not foreign:
            result["status"] = "identity_incomplete"
        result["blocks_equilibrium"] = True
        result["issues"].append({"code": "identity_assay_components_missing", "fields": missing})
    theory = record.get("theoretical_analysis", {}) if record else {}
    if theory:
        result["theoretical_elemental_percent"] = theory
        result["theoretical_differences_percentage_points"] = {
            key: result["elemental_analysis_percent"][key] - value
            for key, value in theory.items()
            if key in result["elemental_analysis_percent"]
        }
    scales = _stoichiometric_scales(comp, ions, mm)
    result["formula_unit_mol_per_g_by_assay"] = scales
    if len(scales) > 1:
        spread = (max(scales.values()) - min(scales.values())) / max(scales.values())
        result["relative_formula_unit_spread"] = spread
        # Only exact previously reviewed assays can bypass this numerical
        # consistency check. Commercial label reconciliation is not fabricated.
        if spread > 1e-6 and result["basis"] != "reviewed_catalogue_assay_match":
            if result["status"] == "identity_compatible":
                result["status"] = "identity_requires_reconciliation"
            result["blocks_equilibrium"] = True
            result["issues"].append({"code": "declared_formula_proportions_differ"})
    if CHELATED & ions.keys() or "citrate" in ions:
        result["issues"].append({"code": "ligand_inventory_not_yet_connected"})
        result["blocks_equilibrium"] = True
    return result


def audit_materials(materials, mm):
    return {name: audit_material(material, mm) for name, material in materials.items()}
