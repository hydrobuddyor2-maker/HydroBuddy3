"""Use laboratory findings in the existing optimizer, never as an inferred field dose."""

from copy import deepcopy
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from horticalc.chemistry import ALLOWED_TARGET_KEYS
from horticalc.priority_solver import MIN_PRIORITY
from horticalc.science_reference.soil_interpreter import diagnose_manual
from horticalc.solver_config import DEFAULT_TARGET_PRIORITY
from horticalc.tissue_diagnosis import DiagnosisRequest, diagnose


class LabNutritionContext(BaseModel):
    model_config = ConfigDict(extra="forbid")
    soil: dict[str, Any] | None = Field(default=None, max_length=24)
    tissue: DiagnosisRequest | None = None


def _soil_findings(data):
    report = diagnose_manual(data)
    for row in report["operational_assessment"]:
        # Unknown extraction, conflicting references and regional screens are not
        # adequate evidence for altering even an optimization priority.
        if row["mode"] != "matched_reference" or row["disagreement"]:
            continue
        key = {"NO3_N": "N_NO3", "NH4_N": "N_NH4"}.get(row["key"], row["key"])
        if key == "N_total":  # total soil nitrogen is a reserve, not available N
            continue
        if key == "N":
            continue
        status = row["status"]
        direction = {"low": "under", "high": "over"}.get(status)
        if direction and key in ALLOWED_TARGET_KEYS:
            yield {
                "element": key,
                "direction": direction,
                "laboratory": "soil",
                "status": status,
                "value": row["value"],
                "unit": row["unit"],
                "reference": row["selected_rule"],
                "source": row["source"],
            }


def _tissue_findings(data):
    report = diagnose(data)
    for row in report["rows"]:
        key = "N_total" if row["element"] == "N" else row["element"]
        direction = {
            "deficient": "under",
            "below": "under",
            "excess": "over",
            "above": "over",
            "toxicity": "over",
        }.get(row["status"])
        if direction and key in ALLOWED_TARGET_KEYS:
            yield {
                "element": key,
                "direction": direction,
                "laboratory": "tissue",
                "status": row["status"],
                "value": row["value"],
                "unit": row["unit"],
                "reference": report["reference_id"],
                "source": report["source"],
            }


def apply_lab_priorities(recipe: dict, context: LabNutritionContext) -> dict:
    """Prioritize residuals around existing targets; no soil/tissue-to-dose coefficient.

    The first optimizer tier is a review policy, not a crop-response model.
    Both laboratories remain independent; conflicting evidence is retained but
    not applied. The result is a non-executable scientific draft.
    """
    findings = []
    if context.soil is not None:
        findings.extend(_soil_findings(context.soil))
    if context.tissue is not None:
        findings.extend(_tissue_findings(context.tissue))
    config = deepcopy(recipe["solver_config"])
    priorities = deepcopy(config.get("target_priorities", {}))
    decisions = []
    for key in sorted({row["element"] for row in findings}):
        rows = [row for row in findings if row["element"] == key]
        directions = {row["direction"] for row in rows}
        decision = {"element": key, "evidence": rows, "applied": False}
        if len(directions) != 1:
            decision["reason"] = "conflicting_evidence"
        elif key not in recipe["targets"] or key in config.get("ignored_elements", []):
            decision["reason"] = "no_active_target"
        else:
            direction = next(iter(directions))
            current = priorities.get(key, {}).get(direction, DEFAULT_TARGET_PRIORITY)
            if current == 0:
                decision["reason"] = "report_only_target"
            elif direction == "under" and recipe["targets"][key] == 0:
                decision["reason"] = "zero_target"
            else:
                priorities.setdefault(key, {})[direction] = MIN_PRIORITY
                decision.update(applied=True, direction=direction, priority=MIN_PRIORITY)
        decisions.append(decision)
    if any(row["applied"] for row in decisions):
        # Reuse the existing relative staged optimizer, not a second solver.
        config.update(solver_model="relative_minimax", balanced_nutrients=False, target_priorities=priorities)
        recipe["solver_config"] = config
    return {
        "method": "diagnostic_directional_priority_v1",
        "soil_linked": context.soil is not None,
        "tissue_linked": context.tissue is not None,
        "decisions": decisions,
        "field_use_approved": False,
        "automatic_actuator_commands": [],
        "numeric_fertilizer_adjustment_mg_per_l": None,
        "sources": [
            "https://ask.ifas.ufl.edu/publication/SS621",
            "https://licultures.omafra.gov.on.ca/en-ca/soil-diagnostics/plant-tissue-analysis",
        ],
    }


def mark_lab_draft(result: dict, review: dict) -> None:
    diagnostics = result["nutrient_diagnostics"]
    feasibility = diagnostics["feasibility"]
    actual = result.get("target_priorities", {})
    review = deepcopy(review)
    for row in review["decisions"]:
        if row["applied"] and actual.get(row["element"], {}).get(row["direction"]) != row["priority"]:
            row.update(applied=False, reason="inactive_solver_objective")
    review["mathematical_application_status"] = feasibility["application_status"]
    diagnostics["lab_priority_review"] = review
    if feasibility["application_status"] == "verified_targets":
        feasibility["application_status"] = "draft_only"
    if diagnostics.get("manual_nutrient_limits") is not None:
        diagnostics["manual_nutrient_limits"]["can_export_with_warning"] = False


def restrict_lab_proposal(proposal: dict, review: dict) -> None:
    mark_lab_draft(proposal["result"], review)
    for result in (proposal.get("comparison") or {}).values():
        if isinstance(result, dict) and "nutrient_diagnostics" in result:
            mark_lab_draft(result, review)
    checks = [proposal["delivery_checks"]]
    checks.extend(item["delivery_checks"] for item in proposal.get("alternatives", {}).values())
    for check in checks:
        check["can_apply"] = False
        check["can_export_manual"] = False
        check["blocking_reasons"] = sorted({*check["blocking_reasons"], "scientific_lab_draft"})
    proposal["delivery_plan"] = None
    proposal["physical_approval"] = False
