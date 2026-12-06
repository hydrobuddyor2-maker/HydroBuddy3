"""Offline English presentation of the original soil engine's structured results.

This is a report renderer, not a second diagnostic engine. Original Persian
narratives are retained in the response for audit; no translation service is used.
"""

from urllib.parse import quote


def source_en(source):
    # Preserve the exact reference URL while encoding non-ASCII path characters.
    return quote(source, safe=":/?#[]@!$&'()*+,;=%") if isinstance(source, str) else source


NAMES_EN = {
    "EC": "Electrical conductivity",
    "pH": "Soil pH",
    "OC": "Organic carbon",
    "N_total": "Total nitrogen",
    "TNV": "Calcium carbonate equivalent",
    "N": "Nitrogen",
    "P": "Phosphorus",
    "K": "Potassium",
    "Ca": "Calcium",
    "Mg": "Magnesium",
    "S": "Sulfur",
    "Fe": "Iron",
    "Mn": "Manganese",
    "Zn": "Zinc",
    "Cu": "Copper",
    "B": "Boron",
    "Mo": "Molybdenum",
    "Na": "Sodium",
    "Cl": "Chloride",
    "NO3_N": "Nitrate nitrogen",
    "NH4_N": "Ammonium nitrogen",
    "sand": "Sand",
    "silt": "Silt",
    "clay": "Clay",
    "SP": "Saturation percentage",
    "gypsum": "Gypsum",
    "CEC": "Cation exchange capacity",
    "ESP": "Exchangeable sodium percentage",
    "SAR": "Sodium adsorption ratio",
    "Na_exchangeable": "Exchangeable sodium",
    "Ca_exchangeable": "Exchangeable calcium",
    "Mg_exchangeable": "Exchangeable magnesium",
    "K_exchangeable": "Exchangeable potassium",
    "RSC": "Residual sodium carbonate",
    "hardness": "Extract hardness",
}
STATUS = {
    "low": "Below reference",
    "very_low": "Very low",
    "adequate": "Within sufficiency range",
    "adequate_or_higher": "At or above critical level; upper sufficiency not established",
    "at_or_above_critical": "At or above critical level; upper sufficiency not established",
    "high": "Above reference",
    "excessive": "Substantially above reference",
    "marginal": "Marginal",
    "medium": "Intermediate",
    "borderline": "Borderline",
    "environmental_risk": "Above environmental risk threshold; not proof of plant toxicity",
    "response_unlikely": "Fertilizer response unlikely",
    "below_risk_screen": "At or below screening limit; not proof of safety",
    "possible_toxicity": "Possible toxicity; confirmation required",
    "above_sufficiency": "Above sufficiency range",
    "above_published_range": "Above published range",
    "reference_applied": "Matching reference applied",
    "regional_screen": "Regional screening only",
    "comparison_only": "Comparison only",
    "method_unconfirmed": "Unconfirmed analytical method",
    "source_ambiguous": "Ambiguous source; inactive",
    "unknown": "Undetermined",
}
TASKS = {
    "salinity": "Address root-zone salinity before increasing fertilizer. Check irrigation-water EC and ions, emitter uniformity, infiltration and drainage. Controlled leaching requires adequate drainage and review of sodium and contamination risks. Recheck ECe at the sampling depth and below.",
    "carbonate": "Measure water alkalinity and bicarbonate; review rhizosphere management. For confirmed iron deficiency consider a suitable chelate such as EDDHA. Establish buffering capacity before prescribing acid or sulfur.",
    "organic": "Consider mature, analyzed low-salt compost; check phosphorus and metals. Split irrigation and nutrient applications in coarse soil. Monitor organic carbon, EC and moisture.",
    "texture_management": "Match irrigation to actual texture, infiltration, root depth and moisture. Use shorter split applications in coarse soil; check infiltration and aeration in fine soil. Monitor moisture at two depths.",
    "organic_maintenance": "Maintain healthy residues, soil cover and structure. Avoid unnecessary organic additions, especially saline or phosphorus-rich materials; monitor OC, EC and phosphorus.",
    "acid_soil": "Check crop pH target, exchangeable acidity, buffering, calcium and magnesium. Determine lime requirement by testing; do not prescribe a fixed lime dose.",
    "contamination": "Obtain specialist contamination assessment and confirmatory sampling before remediation or marketing edible crops. Do not leach or alter pH without assessing contaminant movement.",
    "salt_nutrient_balance": "Review and reduce unnecessary sources of excess elements while maintaining crop requirements. Correct concurrent deficiencies selectively and in split applications, without raising overall fertilizer EC indiscriminately.",
    "induced_deficiency": "Distinguish induced deficiency from inadequate supply. Check bicarbonate, root health and young leaves before adding iron or zinc. Review excess phosphorus and avoid blanket acidification.",
    "cation_balance": "Review unnecessary potassium applications and evaluate calcium and magnesium supply and uptake. Do not add calcium or magnesium merely to achieve a fixed cation ratio.",
    "leaching_sequence": "Check water quality, sodium status, infiltration and drainage first. If safe, apply low-salinity water in controlled pulses. Reassess ECe after drainage and redistribution; repeat only if needed. No fixed reclamation volume is inferred.",
    "nitrogen_budget": "Measure mineral nitrogen and irrigation-water nitrogen; account for crop stage and verified available nitrogen. Split the remaining requirement. Do not infer available nitrogen from total soil N.",
    "method": "Resolve disagreement between laboratory labels and reference diagnosis by confirming extraction method and representative plant sampling before changing fertilizer.",
    "sodium": "Measure soluble calcium, magnesium and sodium, SAR and, where needed, CEC and ESP. Determine sodicity and infiltration before gypsum or large-scale leaching.",
    "confirmed_sodicity": "Determine calcium amendment requirement and infiltration conditions before heavy leaching. Monitor SAR or ESP, infiltration and ECe; no automatic gypsum dose.",
    "growth_stage": "Adjust irrigation and nutrient maintenance to the recorded crop stage; check root health at establishment and growth or fruit quality during production.",
    "stage_required": "Record crop and growth stage before setting a crop-specific schedule; do not assume growth stage.",
    "maintenance_water": "Review the conditional maintenance leaching estimate. It is not the initial reclamation volume and is not transferable to drip irrigation or sodic soil.",
    "water_limit": "The simple salt-balance model gives no feasible maintenance leaching estimate for the stated water and target. Review water source and crop target.",
    "nitrogen_accounting": "Review the conditional nitrogen balance and product equivalent using validated crop requirement and soil/water credits. This is accounting, not an independent fertilizer prescription.",
    "water_inputs": "Record crop, irrigation-water EC, irrigation method, root depth, moisture and drainage. Initial reclamation water cannot be inferred from ECe alone.",
    "monitor": "Monitor crop growth and repeat comparable sampling; review nutrient supply only against documented need.",
}
FINDINGS = {
    "texture_reported": "Laboratory texture label is recorded, not independently verified.",
    "ec_method": "EC extraction method or measurement temperature does not establish saturated-paste ECe.",
    "ec_missing": "Soil electrical conductivity was not reported.",
    "sodicity_unknown": "Salinity alone does not establish sodicity; valid SAR or ESP and ion data are needed.",
    "carbonate_label_conflict": "Carbonate equivalent conflicts with the laboratory non-calcareous label; verify classification and units.",
    "carbonate_review": "Substantial carbonate can limit micronutrient availability; check extraction method and crop symptoms.",
    "texture_sum": "Sand, silt and clay do not sum to 100%; verify the results.",
    "texture_sum_ok": "Particle fractions are consistent with 100%; consider texture in irrigation and sampling.",
    "texture_method_unconfirmed": "The hydrometer method is not confirmed for all three fractions; texture-specific classification and advice are withheld.",
    "phosphorus_environment": "Olsen phosphorus reaches the reported Iranian environmental risk threshold; assess site conditions. This is not plant toxicity.",
    "missing_crop": "Crop is not specified; crop-specific advice is limited.",
    "missing_stage": "Growth stage is not specified; stage-specific advice is limited.",
    "depth_missing": "Sampling depth is not reported; root-zone representativeness is uncertain.",
    "sar_conflict": "Reported SAR disagrees with soluble ions; verify units and methods.",
    "sar_undefined": "SAR cannot be calculated because soluble calcium plus magnesium is zero.",
    "esp_conflict": "Reported ESP disagrees with exchangeable sodium and CEC; verify the analysis.",
    "cec_conflict": "CEC or exchangeable sodium is invalid for calculating ESP.",
    "sodicity_disagreement": "SAR and ESP disagree; no definitive sodicity class is assigned.",
    "mn_extract_review": "Soluble manganese is not DTPA-extractable manganese. Check method, pH, redox and crop sensitivity.",
}


def name_en(key):
    if key.endswith("_extract"):
        return "Soluble " + NAMES_EN.get(key.removesuffix("_extract"), key.removesuffix("_extract"))
    return NAMES_EN.get(key, key.replace("_", " "))


def status_en(status):
    return STATUS.get(status, status.replace("_", " ").capitalize() if status else "Not classified")


def measurement_text(key, row):
    return f"{name_en(key)} ({key}): {row['value']:g} {row['unit']}; method: {row['method']}."


def action_en(key, state):
    if key == "N_total":
        return "Total nitrogen is a reserve indicator; measure mineral nitrogen before calculating available supply."
    if state in {"high", "excessive", "environmental_risk", "above_sufficiency", "above_published_range"}:
        return "Review unnecessary inputs of this element; maintain verified crop requirements. Excess is not proof of toxicity."
    if state == "possible_toxicity":
        return "Confirm the analytical method, crop sensitivity and symptoms before diagnosing toxicity."
    if state in {"low", "very_low", "marginal", "borderline"}:
        return (
            "Confirm uptake, extraction method and crop need before targeted correction; avoid increasing overall EC."
        )
    if state in {"adequate", "adequate_or_higher", "at_or_above_critical", "response_unlikely"}:
        return "Maintain crop-specific supply; avoid unnecessary supplementary fertilizer."
    return "Confirm analytical method and applicable reference before changing the nutrient program."


def english_report(result):
    rows = result["measurements"]
    metrics = result["derived_metrics"]
    findings = []
    for item in result["findings"]:
        code = item["code"]
        message = FINDINGS.get(code)
        if code == "salinity":
            ec = rows["EC"]["value"]
            category = (
                "non-saline"
                if ec < 2
                else "very slightly saline"
                if ec < 4
                else "slightly saline"
                if ec < 8
                else "moderately saline"
                if ec < 16
                else "strongly saline"
            )
            message = f"ECe = {ec:g} dS/m; {category}. Review crop sensitivity, water quality and drainage."
        elif code == "ph":
            ph = rows["pH"]["value"]
            if rows["pH"]["method"] != "saturated_paste_extract":
                message = f"pH = {ph:g}; saturated-paste method unconfirmed."
            elif ph < 6.2:
                message = f"pH = {ph:g}; below 6.2, acidity risk. Determine lime requirement from buffering tests."
            elif ph > 8.5:
                message = f"pH = {ph:g}; above 8.5, high alkalinity. Check lime, sodicity and water alkalinity."
            elif ph > 7.5:
                message = f"pH = {ph:g}; above 7.5, risk of induced Fe/Zn deficiency in susceptible crops."
            else:
                message = f"pH = {ph:g}; within the 6.2–7.5 screening interval, not a crop-specific optimum."
        elif code == "oc_screen":
            oc = rows["OC"]["value"]
            category = (
                "very low"
                if oc < 0.5
                else "low"
                if oc < 1
                else "above low-carbon screen; adequacy is context dependent"
            )
            message = f"Organic carbon = {oc:g}%; {category}. Screening boundaries 0.5 and 1%. Review mature low-salt compost and phosphorus."
        elif code in {
            "sar_status",
            "esp_status",
            "salt_class",
            "crop_salinity",
            "extract_hardness",
            "extract_rsc",
            "charge_balance",
        }:
            key = {
                "sar_status": "SAR_used",
                "esp_status": "ESP_used_percent",
                "salt_class": "salt_class",
                "crop_salinity": "crop_ece_threshold_ds_m",
                "extract_hardness": "extract_hardness_mg_L_as_CaCO3",
                "extract_rsc": "extract_RSC_meq_L",
                "charge_balance": "charge_balance_error_percent",
            }[code]
            message = f"{key.replace('_', ' ')}: {metrics.get(key)}. Interpret in context; not proof of crop safety or toxicity."
        elif code.startswith("metal_"):
            key = code.split("_", 2)[2]
            message = measurement_text(key, rows[key]) if key in rows else key
            if code.startswith("metal_high_"):
                message += (
                    " Above external agricultural-soil screening limit; obtain specialist contamination assessment."
                )
            elif code.startswith("metal_screen_"):
                message += " At or below external screening limit; no confirmation of food safety or local compliance."
            else:
                message += " Analytical method is unconfirmed; numerical screening is not valid."
        else:
            for prefix in ("nutrient_", "unverified_", "reported_", "lab_high_"):
                if code.startswith(prefix) and code[len(prefix) :] in rows:
                    key = code[len(prefix) :]
                    message = measurement_text(key, rows[key])
                    if prefix == "unverified_":
                        message += " Applicable extraction method or reference is unconfirmed."
                    elif prefix == "lab_high_":
                        message += " Laboratory reports a high value; this alone does not establish toxicity."
                    elif prefix == "nutrient_":
                        message += " See matched reference classification and bounds below."
                    break
        if message is None:
            message = code.replace("_", " ").capitalize() + "; review the original reference finding."
        findings.append(
            {"priority": item["priority"], "code": code, "text": message, "source": source_en(item.get("source"))}
        )

    thresholds = []
    for row in result["threshold_results"]:
        bands = [
            {"upper": band["max"], "upper_inclusive": band["inclusive"], "label": status_en(band["status"])}
            for band in row["bands"]
        ]
        thresholds.append(
            {
                "element": row["key"],
                "value": row["value"],
                "unit": row["unit"],
                "status": status_en(row["status"]),
                "applicability": status_en(row["applicability"]),
                "required_method": row["method_required"],
                "reported_method": row["method_reported"],
                "bands": bands,
                "source": source_en(row["source"]),
                "critical": row.get("critical"),
                "possible_toxicity_threshold": row.get("possible_toxicity_threshold"),
            }
        )
    actions = [
        {
            "element": row["key"],
            "status": status_en(row["status"]),
            "action": action_en(row["key"], row["status"]),
            "mode": row["mode"],
            "source": source_en(row["source"]),
        }
        for row in result["operational_assessment"]
    ]
    professional = result["professional_report"]
    tasks = [
        {
            "code": task["code"],
            "when": {"فوری": "Immediate", "کوتاه‌مدت": "Short term", "بلندمدت": "Long term"}[task["when"]],
            "action": TASKS.get(
                task["code"], "Review the original consultation item and confirm the relevant measurements."
            ),
            "source": source_en(task["source"]),
        }
        for task in professional["tasks"]
    ]
    return {
        "language": "en",
        "scope": "English structured report; original detailed Persian narrative retained separately.",
        "measurements": [measurement_text(key, row) for key, row in rows.items()],
        "findings": findings,
        "thresholds": thresholds,
        "actions": actions,
        "tasks": tasks,
        "sodicity": status_en(result["sodium_report"]["classification"]),
        "management_estimates": {
            key: value for key, value in professional["management_estimates"].items() if isinstance(value, (int, float))
        },
        "limitations": [
            "No automatic fertilizer or gypsum prescription.",
            "Soil mg/kg cannot be subtracted from nutrient solution mg/L.",
            "Regional comparisons and screening thresholds are not proof of deficiency, toxicity, or safety.",
        ],
    }
