"""Dry-matter tissue classification and context-bound nutrient balance."""

import json
from pathlib import Path

from pydantic import BaseModel, ConfigDict, model_validator

from horticalc.plant_tissue import ELEMENTS, MACRO, _validate_assays
from horticalc.tissue_balance import balance_cnd, balance_dris


def references() -> dict:
    return json.loads(Path(__file__).with_name("tissue_diagnosis_references.json").read_text(encoding="utf-8"))


class DiagnosisRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)
    reference_id: str
    composition: dict[str, float | None]
    sample_matches_reference: bool
    possible_spray_contamination: bool
    cultivar: str | None = None
    crop: str | None = None
    stage: str | None = None
    organ: str | None = None
    sample_basis: str = "dry_matter"

    @model_validator(mode="after")
    def validate_context(self):
        _validate_assays(self.composition, ELEMENTS, MACRO)
        if not self.sample_matches_reference:
            raise ValueError("Confirm that dry-matter sample part and stage match the reference")
        return self


def classify(value, rule):
    if value is None:
        return "unknownValue"
    if rule is None:
        return "noReference"
    deficient, low, high, excess = rule[:4]
    toxicity = rule[4] if len(rule) == 5 else None
    if toxicity is not None and value > toxicity:
        return "toxicity"
    if excess is not None and value > excess:
        return "excess"
    if deficient is not None and value < deficient:
        return "deficient"
    if value < low:
        return "below"
    if value > high:
        return "above"
    return "sufficient"


def deviation(value, rule, status):
    if value is None or rule is None or status in {"contamination", "methodReview"}:
        return None, None
    low, high = rule[1:3]
    boundary = min(max(value, low), high)
    delta = value - boundary
    percent = 0.0 if delta == 0 else 100 * delta / boundary if boundary > 0 else None
    return delta, percent


def action_code(key, status):
    if status in {"toxicity", "excess", "above"}:
        return "reviewSalinity" if key in {"Na", "Cl"} else "reviewExcess"
    if status in {"deficient", "below"}:
        if key in {"Ca", "B"}:
            return "reviewTransport"
        if key in {"Fe", "Mn", "Zn", "Cu"}:
            return "reviewPh"
        if key in {"K", "Mg"}:
            return "reviewCompetition"
        return "reviewSupply"
    if status in {"contamination", "methodReview"}:
        return "resample"
    return None


def diagnose(payload: DiagnosisRequest) -> dict:
    ref = next((item for item in references()["references"] if item["id"] == payload.reference_id), None)
    if ref is None:
        raise ValueError("Unknown diagnosis reference")
    for field in ("crop", "stage", "organ", "sample_basis"):
        given = getattr(payload, field)
        if given is not None and given != ref[field]:
            raise ValueError(f"Sample {field} does not match selected reference")
    if ref["cultivar"] and (payload.cultivar or "").strip().casefold() != ref["cultivar"].casefold():
        raise ValueError("Cultivar-specific reference requires exact cultivar match")
    rows = []
    for key in ELEMENTS:
        value = payload.composition.get(key)
        rule = ref["rules"].get(key)
        status = classify(value, rule)
        if value is not None and payload.possible_spray_contamination and key not in MACRO:
            status = "contamination"
        if key == "Fe" and ref["id"] == "cucumber_flower" and value is not None:
            status = "methodReview"
        delta, percent = deviation(value, rule, status)
        published = rule[4] if rule and len(rule) == 5 else None
        provisional = (
            rule[3]
            if rule and published is None and ref.get("provisional_toxicity_screen") == "excessive_cutoff"
            else None
        )
        threshold = published if published is not None else provisional
        screened = value is not None and status not in {"contamination", "methodReview"} and threshold is not None
        exceedance = max(0.0, 100 * (value - threshold) / threshold) if screened and threshold > 0 else None
        rows.append(
            {
                "element": key,
                "value": value,
                "unit": "%" if key in MACRO else "mg/kg",
                "status": status,
                "rule": rule,
                "deviation": delta,
                "deviation_percent": percent,
                "toxicity_screen_threshold": threshold,
                "toxicity_screen_basis": (
                    "published" if published is not None else "provisional" if provisional is not None else None
                ),
                "toxicity_screen_exceeded": value > threshold if screened else None,
                "toxicity_exceedance_percent": exceedance,
                "action": action_code(key, status),
            }
        )
    severity = {"toxicity": 0, "deficient": 1, "excess": 1, "below": 2, "above": 2}
    priorities = sorted(
        (row for row in rows if row["status"] in severity),
        key=lambda row: (severity[row["status"]], -abs(row["deviation_percent"] or 0), row["element"]),
    )
    for rank, row in enumerate(priorities, 1):
        row["priority"] = rank
    no_norm = {"available": False, "reason": "noBalanceReference"}
    dris = balance_dris(payload.composition, ref["dris"]) if "dris" in ref else no_norm
    cnd = no_norm
    if "cnd" in ref:
        cnd = (
            {"available": False, "reason": "contamination"}
            if payload.possible_spray_contamination
            else balance_cnd(payload.composition, ref["cnd"])
        )
    return {
        "reference_id": ref["id"],
        "source": ref["source"],
        "context": {key: ref[key] for key in ("crop", "cultivar", "stage", "organ", "sample_basis")},
        "sample_cultivar": payload.cultivar,
        "rows": rows,
        "priorities": [row["element"] for row in priorities],
        "dris": dris,
        "cnd": cnd,
        "evidence": ref.get("evidence"),
        "field_use_approved": False,
        "automatic_actuator_commands": [],
    }
