"""Read-only, editable fertilizer proposals using the existing scientific engine."""

from .material_quality import audit_material, material_family
from .solver import _fertilizer_element_contrib_per_g, _fertilizer_stock_kg, solve_recipe_data
from .stock_solutions import StockSettings, StockWater, plan_stock_solutions
from .validation import non_negative_float


def _screen_candidates(recipe, ferts, mm, candidates, result):
    """Screen a useful subset; never remove a grade from the full-bank alternative."""
    diagnostics = result["nutrient_diagnostics"]
    rows = diagnostics["elements"]
    checks = diagnostics["feasibility"]["constraint_checks"]
    fixed = recipe.get("fixed_grams") or {}
    assay = {
        name: _fertilizer_element_contrib_per_g(ferts[name], mm, urea_as_nh4=bool(recipe.get("urea_as_nh4")))
        for name in candidates
    }
    bases = {
        key: rows[key]["water_known_contribution_mg_per_l"]
        + sum(assay[name].get(key, 0) * dose / result["liters"] for name, dose in fixed.items())
        for key in checks
    }
    needs = {
        key
        for key, check in checks.items()
        if check["minimum_mg_per_l"] is not None and bases[key] < check["minimum_mg_per_l"]
    }
    focused = []
    report = {}
    for name in candidates:
        supplies = sorted(key for key in needs if assay[name].get(key, 0) > 0)
        limiting = sorted(
            key
            for key, check in checks.items()
            if check["maximum_mg_per_l"] is not None
            and bases[key] >= check["maximum_mg_per_l"]
            and assay[name].get(key, 0) > 0
        )
        keep = name in fixed or (bool(supplies) and not limiting)
        if keep:
            focused.append(name)
        report[name] = {
            "supplies_needed": supplies,
            "adds_to_exhausted_budget": limiting,
            "included_in_focused_alternative": keep,
        }
    return focused, report


def _delivery_checks(result, plan, error):
    """Use existing stock findings and target bounds, not a second chemistry model."""
    blockers = []
    review = []
    checks = result["nutrient_diagnostics"]["feasibility"]["constraint_checks"]
    delivered = (plan or {}).get("final_solution") or {}
    verified = delivered.get("final_elements_verified_mg_per_l") or {}
    known = delivered.get("elements_mg_per_l") or {}
    if error or plan is None:
        blockers.append("delivery_error")
    else:
        if not plan["complete"] or not plan["exportable"]:
            blockers.append("delivery_incomplete")
        for finding in plan["findings"]:
            code = finding["code"]
            if code in {
                "material_changed",
                "insufficient_stock",
                "injection_flow_mismatch",
                "unassigned",
                "pair_risk",
                "solubility_exceeds_screen",
            }:
                blockers.append(code)
            else:
                review.append(code)
        for item in plan["ingredients"]:
            if item.get("solubility", {}).get("status") == "not_checked":
                review.append("solubility_not_checked")
        chemistry = plan["precipitation_chemistry"]["recipe_linked"]
        reports = [chemistry["carrier"], *chemistry["tanks"].values(), chemistry["fully_mixed_final"]]
        for report in reports:
            if report["status"] == "supersaturation_detected":
                blockers.append("supersaturation_detected")
            elif report["status"] != "sampled_no_supersaturation":
                review.append("chemistry_incomplete")
        if chemistry["complete_mix"].get("status") == "inconsistent_final_evidence":
            blockers.append("inconsistent_final_evidence")
    violations = {}
    for key, check in checks.items():
        low, high = check["minimum_mg_per_l"], check["maximum_mg_per_l"]
        value = verified.get(key)
        lower_bound = value if value is not None else known.get(key)
        if value is None:
            review.append("delivered_water_unknown")
        if high is not None and lower_bound is not None and lower_bound > high + 1e-12 * abs(high):
            violations[key] = lower_bound - high
        elif value is not None and low is not None and value < low - 1e-12 * abs(low):
            violations[key] = value - low
    if violations:
        blockers.append("delivered_target_outside_bounds")
    if result["nutrient_diagnostics"]["feasibility"]["application_status"] != "verified_targets":
        blockers.append("nutrient_targets_unverified")
    if any(verified.get(key) is None for key in checks):
        blockers.append("delivered_targets_unverified")
    manual = result["nutrient_diagnostics"].get("manual_nutrient_limits", {})
    can_export_manual = (
        bool(manual.get("can_export_with_warning"))
        and set(blockers) <= {"nutrient_targets_unverified", "delivered_target_outside_bounds"}
        and all(checks[key]["basis"] == "declared" for key in violations)
    )
    return {
        "can_apply": not blockers,
        **({"can_export_manual": can_export_manual} if manual else {}),
        "blocking_reasons": sorted(set(blockers)),
        "review_reasons": sorted(set(review)),
        "delivered_bound_violations_mg_per_l": violations,
    }


def _rank(result, delivery, cost=None):
    """Compare only evaluated alternatives; retain existing user priorities and bounds."""
    feasibility = result["nutrient_diagnostics"]["feasibility"]
    rows = result["nutrient_diagnostics"]["elements"]
    violations = []
    errors = []
    for key, check in feasibility["constraint_checks"].items():
        row = rows[key]
        target = row["target_mg_per_l"]
        final = row["final_known_contribution_mg_per_l"]
        low, high = check["minimum_mg_per_l"], check["maximum_mg_per_l"]
        scale = max(abs(target or 0), abs(low or 0), abs(high or 0), 1e-7)
        violation = max(0, final - high) if high is not None else 0
        if low is not None and row["water_mg_per_l"] is not None:
            violation = max(violation, low - final)
        violations.append(violation / scale)
        if key in result["objective_elements"] and target is not None:
            delta = final - target
            priorities = result["target_priorities"].get(key, {})
            weight = priorities.get("over" if delta > 0 else "under", 1)
            errors.append(abs(delta) / scale * weight)
    return (
        not delivery["can_apply"],
        feasibility["application_status"] != "verified_targets",
        max(violations, default=0),
        sum(violations),
        max(errors, default=0),
        sum(errors),
        len(delivery["blocking_reasons"]),
        *((cost["total_cost"],) if cost is not None else ()),
        len(result["fertilizers"]),
    )


def review_solved_delivery(recipe, result, settings, source_water, ferts, mm):
    """Use the same delivered inventory and bounds review for manual and bank-assisted solves."""
    if settings.irrigation_acid:
        settings = settings.model_copy(update={"acid_targets_mg_l": recipe.get("targets", {})})
    delivery_recipe = {
        "liters": result["liters"],
        "fertilizers": result["fertilizers"],
        "ph_adjuster_names": recipe.get("ph_adjuster_names", []),
        "urea_as_nh4": recipe.get("urea_as_nh4", False),
        "inventory_uncertainty": recipe.get("inventory_uncertainty"),
    }
    plan = None
    error = None
    try:
        plan = plan_stock_solutions(
            delivery_recipe, source_water, settings, ferts, mm, suggest_assignments=settings.mode != "direct"
        )
    except (ValueError, OverflowError) as exc:
        error = str(exc)
    checks = _delivery_checks(result, plan, error)
    if recipe.get("ph_adjuster_names") and (plan or {}).get("delivery", {}).get("acid_accounting", {}).get(
        "requires_review"
    ):
        checks["blocking_reasons"] = sorted({*checks["blocking_reasons"], "manual_acid_reconciliation"})
        checks["can_apply"] = False
        if "can_export_manual" in checks:
            checks["can_export_manual"] = False
    return {
        "delivery_plan": plan,
        "delivery_error": error,
        "delivery_checks": checks,
    }


def recommend_fertilizers(recipe, *, ferts, mm, water_profile_data, stock_settings=None):
    """Compare bank, focused bank and farmer-selected candidates using one solver."""
    if water_profile_data is None:
        raise ValueError("Provide the current water analysis for an automatic proposal")
    if not recipe.get("targets"):
        raise ValueError("Select or enter nutrient targets first")
    prices = recipe.get("fertilizer_prices_per_kg")
    stock = _fertilizer_stock_kg(recipe.get("fertilizer_stock_kg"), ferts)
    declared_fixes = recipe.get("fixed_grams") or {}
    unknown = set(declared_fixes) - ferts.keys()
    if unknown:
        raise ValueError(f"Unknown fixed fertilizers: {sorted(unknown)}")
    fixed_doses = {name: non_negative_float(value, f"fixed dose for {name}") for name, value in declared_fixes.items()}
    zero_fixed = {name for name, value in fixed_doses.items() if value == 0}
    fixed = {name: value for name, value in fixed_doses.items() if value > 0}
    if zero_fixed:
        recipe = {
            **recipe,
            "fixed_grams": fixed,
            "ph_adjuster_names": [name for name in recipe.get("ph_adjuster_names", []) if name not in zero_fixed],
        }
    candidates = []
    excluded = {}
    for name, material in ferts.items():
        family = material_family(material) or {}
        if name in fixed:
            candidates.append(name)
        elif stock.get(name) == 0:
            excluded[name] = "out_of_stock"
        elif name in zero_fixed:
            excluded[name] = "fixed_zero"
        elif material.solver_max_dose_per_l == 0 or family.get("manual_only"):
            excluded[name] = "manual_only"
        elif not material.comp or not audit_material(material, mm)["nominal_assay_valid"]:
            excluded[name] = "invalid_or_empty_assay"
        else:
            candidates.append(name)
    if not candidates:
        raise ValueError("No usable fertilizer candidates in the active bank")
    if prices is not None:
        missing = sorted(set(candidates) - prices.keys())
        if missing:
            raise ValueError(f"A price per kg is required for every eligible fertilizer. Missing: {', '.join(missing)}")
        prices = {name: non_negative_float(prices[name], f"price per kg for {name}") for name in candidates}

    settings = stock_settings if stock_settings is not None else StockSettings(mode="direct")
    source_water = StockWater(
        mg_per_l=water_profile_data.get("mg_per_l") or {},
        ro_mg_per_l=water_profile_data.get("ro_mg_per_l"),
        osmosis_percent=water_profile_data.get("osmosis_percent", 0),
    )

    def evaluate(names, result=None):
        candidate = {**recipe, "fertilizers_allowed": names}
        if prices is not None:
            candidate["fertilizer_prices_per_kg"] = {name: prices[name] for name in names}
        if result is None:
            result = solve_recipe_data(candidate, ferts=ferts, mm=mm, water_profile_data=water_profile_data).to_dict()
        delivery = review_solved_delivery(candidate, result, settings, source_water, ferts, mm)
        cost = None
        if prices is not None:
            materials = result["nutrient_diagnostics"]["contribution_balance"]["material_sources"]
            total = sum(material["product_mass_g"] * prices[name] / 1000 for name, material in materials.items())
            cost = {"total_cost": total, "cost_per_m3": total * 1000 / result["liters"]}
        return {
            "result": result,
            **delivery,
            **({"cost": cost} if cost is not None else {}),
            "rank": _rank(result, delivery["delivery_checks"], cost),
        }

    bank = evaluate(candidates)
    focused, screening = _screen_candidates(recipe, ferts, mm, candidates, bank["result"])
    alternatives = {"all_bank": bank}
    if focused and set(focused) != set(candidates):
        alternatives["focused_bank"] = evaluate(focused)
    selected = recipe.get("fertilizers_allowed") or []
    comparison = None
    if selected and set(selected) != set(candidates) and set(fixed) <= set(selected) <= set(candidates):
        alternatives["farmer_selected"] = evaluate(selected)
        comparison = {
            "selected": selected,
            "result": alternatives["farmer_selected"]["result"],
            "all_bank_result": bank["result"],
        }
    winner = min(alternatives, key=lambda key: alternatives[key]["rank"])
    best = alternatives[winner]
    result = best["result"]
    used = list(dict.fromkeys([*(item["name"] for item in result["fertilizers"]), *fixed]))
    plan = best["delivery_plan"]
    verified = ((plan or {}).get("final_solution") or {}).get("final_elements_verified_mg_per_l") or {}
    deviations = {
        key: None if verified.get(key) is None else verified[key] - target
        for key, target in result["targets_mg_per_l"].items()
    }
    return {
        **best,
        "candidate_names": candidates,
        "excluded": excluded,
        "screening": screening,
        "recommended_names": used,
        "comparison": comparison,
        "selected_alternative": winner,
        "alternatives": {
            key: {
                "rank": value["rank"],
                "delivery_checks": value["delivery_checks"],
                "fertilizers": value["result"]["fertilizers"],
                **({"cost": value["cost"]} if "cost" in value else {}),
            }
            for key, value in alternatives.items()
        },
        "delivered_target_deviations_mg_per_l": deviations,
        "physical_approval": False,
        "proposal_only": True,
    }
