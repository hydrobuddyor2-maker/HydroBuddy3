import { diagnosticWarningLines } from "./solver_diagnostic_warnings.js";
import { NUTRIENT_FORMATTER, SUMMARY_COLUMN_ORDER } from "./constants.js";
import { buildAlignedRows, buildDoseTable, formatNumber } from "./formatting.js";
import { formatClipboardIonLabel, solverResultDisplayKeys } from "./solver_payload.js";
import { solverModelLabel, targetPrioritySummary } from "./solver_presentation.js";
import { buildStockClipboardText } from "./stocks.js";

export function buildSolverPrintableText({
  result,
  calculation = {},
  liters,
  osmosisPercent = 0,
  fertilizerKinds = {},
  includeDoses = true,
  t,
  units,
}) {
  const fertilizers = Array.isArray(result?.fertilizers) ? result.fertilizers : [];
  const lines = [t("solver.clipboardTitle")];
  lines.push(
    ...buildAlignedRows(
      null,
      [
        [
          t("solver.clipboardBatchVolume", { unit: units.getVolumeUnitDefinition().symbol }),
          units.formatVolumeValue(units.litersToDisplayVolume(Number(liters) || 0)),
        ],
        [t("solver.clipboardOsmosis"), formatNumber(Number(osmosisPercent))],
        [t("solver.modelLabel"), solverModelLabel(result?.solver_model, t)],
      ],
      [1],
    ),
  );
  lines.push("");
  if (includeDoses) lines.push(...buildDoseTable(fertilizers, { t, units, fertilizerKinds }));

  const npkMetrics = calculation?.npk_metrics || {};
  const ecValues = calculation?.water_calculation_provisional ? {} : calculation?.ec?.ec_mS_per_cm ?? {};
  const ionValues = calculation?.final_elements_verified_mg_per_l || calculation?.elements_mg_per_l || {};
  lines.push("");
  lines.push(t("solver.clipboardNpk"));
  lines.push(
    ...buildAlignedRows(
      null,
      [
        [t("live.npkTotal"), npkMetrics.npk_all_pct || "-"],
        [t("live.npkPNorm"), npkMetrics.npk_p_norm || "-"],
        [t("live.npkRatio"), npkMetrics.npk_npk_pct || "-"],
      ],
      [1],
    ),
  );

  lines.push("");
  lines.push(t("live.ec"));
  lines.push(
    ...buildAlignedRows(
      null,
      [
        [`${t("common.ec")} 25°C`, formatNumber(ecValues["25.0"])],
        [`${t("common.ec")} 18°C`, formatNumber(ecValues["18.0"])],
      ],
      [1],
    ),
  );

  lines.push("");
  lines.push(t("solver.clipboardTargets"));
  const targets = result?.targets_mg_per_l || {};
  const achieved = result?.achieved_elements_mg_per_l || {};
  const errors = result?.errors_mg_per_l || {};
  const solverRows = solverResultDisplayKeys(result, SUMMARY_COLUMN_ORDER).map((key) => {
    const diagnostic = result?.nutrient_diagnostics?.elements?.[key];
    const targetValue = Number(targets[key] ?? 0);
    const achievedValue = Number(achieved[key] ?? 0);
    const errorValue = Number.isFinite(errors[key])
      ? Number(errors[key])
      : achievedValue - targetValue;
    return [
      [formatClipboardIonLabel(key), targetPrioritySummary(result, key, t)]
        .filter(Boolean)
        .join(" · "),
      Object.prototype.hasOwnProperty.call(targets, key) ? formatNumber(targetValue, NUTRIENT_FORMATTER) : "-",
      diagnostic?.final_mg_per_l === null ? `≥${formatNumber(achievedValue, NUTRIENT_FORMATTER)}` : formatNumber(achievedValue, NUTRIENT_FORMATTER),
      diagnostic ? formatNumber(diagnostic.delta_mg_per_l, NUTRIENT_FORMATTER) : Object.prototype.hasOwnProperty.call(targets, key) ? formatNumber(errorValue, NUTRIENT_FORMATTER) : "-",
      diagnostic ? (diagnostic.water_mg_per_l === null ? `≥${formatNumber(diagnostic.water_known_contribution_mg_per_l, NUTRIENT_FORMATTER)} (?)` : formatNumber(diagnostic.water_mg_per_l, NUTRIENT_FORMATTER)) : "-",
      diagnostic ? formatNumber(diagnostic.fertilizer_mg_per_l, NUTRIENT_FORMATTER) : "-",
    ];
  });
  lines.push(
    ...buildAlignedRows(
      [t("common.element"), t("common.target"), t("common.achieved"), t("common.delta"), "H₂O", t("common.fertilizer")],
      solverRows,
      [1, 2, 3, 4, 5],
    ),
  );
  lines.push(...diagnosticWarningLines(result, t, (value) => formatNumber(value, NUTRIENT_FORMATTER)));

  lines.push("");
  lines.push(t("solver.clipboardIons"));
  const ionRows = SUMMARY_COLUMN_ORDER.map(({ element }) => [
    formatClipboardIonLabel(element),
    formatNumber(ionValues[element], NUTRIENT_FORMATTER),
  ]);
  lines.push(...buildAlignedRows(null, ionRows, [1]));
  return lines.join("\n");
}

export function deliveryReviewText(result, t) {
  const checks = result?.delivery_checks;
  if (!checks) return "";
  const plan = result.delivery_plan;
  return checks.can_apply
    ? t("solver.recommendationDelivery", { mode: plan?.mode || "—", count: plan?.findings?.length || 0 })
    : t("solver.recommendationBlocked", { reasons: checks.blocking_reasons.join(", ") }) + (result.delivery_error ? ` · ${result.delivery_error}` : "");
}

export function manualReportAllowed(result) {
  const eligible = result?.nutrient_diagnostics?.feasibility?.application_status === "draft_only"
    && result.nutrient_diagnostics.manual_nutrient_limits?.can_export_with_warning === true;
  const checks = result?.delivery_checks;
  return eligible && (!checks || checks.can_export_manual === true) && (!result?.delivery_plan || result.delivery_plan.exportable);
}

export function buildReviewedSolverPrintableText(options) {
  const { result, t, units, allowManualReport = false } = options;
  const plan = result?.delivery_plan;
  const checks = result?.delivery_checks;
  const verified = result?.nutrient_diagnostics?.feasibility?.application_status === "verified_targets"
    && (!checks || checks.can_apply === true) && (!plan || plan.exportable);
  const manual = !verified && allowManualReport && manualReportAllowed(result);
  const text = buildSolverPrintableText({ ...options, includeDoses: verified || manual });
  const review = deliveryReviewText(result, t);
  const deliveryText = verified && plan?.exportable ? buildStockClipboardText(plan, t, units) : "";
  // Unverified output is never a stock/injection instruction, even when a manual dose report is requested.
  const heading = verified ? "" : manual ? t("solver.diagnostic.manualAdvisory") : t("solver.diagnostic.draft_only");
  return [heading, text, review, deliveryText].filter(Boolean).join("\n\n");
}

export async function buildCurrentSolverPrintableText({ result, request, api, t, units, allowManualReport, isCurrent, getScienceReport }) {
  const calculateData = {
    liters: request.liters,
    fertilizers: result.fertilizers,
    ph_adjuster_names: request.ph_adjuster_names || [],
    urea_as_nh4: request.urea_as_nh4,
    water_mg_l: request.water_profile.mg_per_l,
    ro_mg_per_l: request.water_profile.ro_mg_per_l,
    osmosis_percent: request.water_profile.osmosis_percent,
  };
  const calculation = result?.delivery_plan?.final_solution || await api.calculate(calculateData, t("errors.calculateFailed"));
  if (!isCurrent()) return null;
  const report = buildReviewedSolverPrintableText({ result, calculation, liters: calculateData.liters, osmosisPercent: calculateData.osmosis_percent, t, units, allowManualReport });
  return [report, getScienceReport()].filter(Boolean).join("\n\n");
}
