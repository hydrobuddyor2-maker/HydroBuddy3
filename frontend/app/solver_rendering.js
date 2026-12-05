import { appendDoseInput, bindNonnegativeInput, fertilizerDisplayName } from "./dom.js";

const NITROGEN_KEYS = ["N_total", "N_NO3", "N_NH4", "N_UREA"];

function appendEmptyFertilizerRow(tableBody, label) {
  const row = document.createElement("tr");
  const cell = document.createElement("td");
  cell.colSpan = 2;
  cell.textContent = label;
  row.appendChild(cell);
  tableBody.appendChild(row);
}

function appendFertilizerRows(tableBody, fertilizers, formatAmount) {
  fertilizers.forEach((fertilizer) => {
    const row = document.createElement("tr");
    const nameCell = document.createElement("td");
    nameCell.textContent = fertilizer.name;
    const amountCell = document.createElement("td");
    amountCell.textContent = formatAmount(fertilizer);
    row.append(nameCell, amountCell);
    tableBody.appendChild(row);
  });
}

import { diagnosticWarningLines } from "./solver_diagnostic_warnings.js";

function appendDiagnosticDetails(keyCell, diagnostic, labels, formatNutrient, contributions, balance, key) {
  const details = document.createElement("small");
  details.style.display = "block";
  const water = diagnostic.water_mg_per_l === null ? `≥${formatNutrient(diagnostic.water_known_contribution_mg_per_l)} (?)` : formatNutrient(diagnostic.water_mg_per_l);
  const sourceRow = balance?.elements?.[key];
  const fertilizer = sourceRow?.fertilizer_contribution_mg_per_l ?? diagnostic.fertilizer_mg_per_l;
  details.textContent = `H₂O: ${water} + ${labels.fertilizer}: ${formatNutrient(fertilizer)}`;
  if (balance?.ph_adjustment_status === "declared_dose_inventory_only" && labels.diagnosticText) {
    details.textContent += ` + ${labels.diagnosticText("solver.phAdjuster")}: ${formatNutrient(sourceRow?.ph_adjuster_contribution_mg_per_l ?? 0)}`;
  }
  if (diagnostic.water_exceeds_target) details.textContent += ` · H₂O ↑ ${formatNutrient(diagnostic.water_excess_mg_per_l)}`;
  if (diagnostic.final_exceeds_target) details.textContent += ` · total ↑ ${formatNutrient(diagnostic.final_excess_mg_per_l)}`;
  keyCell.appendChild(details);
  if (balance && labels.diagnosticText) {
    const line = document.createElement("small");
    line.style.display = "block";
    const sourceValue = (source) => {
      if (!source) return "—";
      const verified = source.verified_contribution_mg_per_l?.[key];
      const known = source.known_contribution_mg_per_l?.[key];
      const state = source.data_status?.[key];
      if (state === "not_used") return labels.diagnosticText("solver.sourceNotUsed");
      if (verified == null) {
        const reason = state === "trace" ? "solver.sourceTrace" : state === "below_detection_limit"
          ? "solver.sourceLod" : "solver.sourceUnknown";
        return known == null ? "—" : `≥${formatNutrient(known)} (${labels.diagnosticText(reason)})`;
      }
      return formatNutrient(verified) + (state === "assumed_zero_ro" ? ` (${labels.diagnosticText("solver.assumedPureRo")})` : "");
    };
    line.textContent = `${labels.diagnosticText("solver.wellSource")}: ${sourceValue(balance.water_sources?.well)} · RO: ${sourceValue(balance.water_sources?.ro)} mg/L`;
    const row = balance.elements?.[key];
    if (row && !row.balanced) line.textContent += ` · ${labels.diagnosticText("solver.contributionMismatch")}`;
    keyCell.appendChild(line);
  }
  if (contributions.length && labels.diagnosticText) {
    const group = document.createElement("details");
    const summary = document.createElement("summary");
    summary.textContent = labels.diagnosticText("solver.contributions");
    group.append(summary);
    for (const [name, amount] of contributions) {
      const line = document.createElement("div");
      const role = balance?.material_sources?.[name]?.role;
      const suffix = role === "ph_adjuster" ? ` (${labels.diagnosticText("solver.phAdjuster")})` : "";
      line.textContent = `${name}${suffix}: ${formatNutrient(amount)} mg/L`;
      group.append(line);
    }
    keyCell.appendChild(group);
  }
}

function appendNutrientRatios(tableBody, data, labels, formatNumber) {
  const ratios = data.nutrient_diagnostics?.nutrient_ratios;
  const t = labels.diagnosticText;
  if (!ratios || !t) return;
  const display = (value) => value == null ? "—" : formatNumber(value);
  for (const [key, values] of Object.entries(ratios)) {
    const row = document.createElement("tr");
    const cell = document.createElement("td");
    cell.colSpan = 5;
    cell.textContent = `${t("solver.ratio." + key)} · ${t("solver.ratio.target")}: ${display(values.target)} · ${t("solver.ratio.final")}: ${display(values.final)}`;
    row.append(cell);
    tableBody.append(row);
  }
}

function appendWarningRows(tableBody, data, labels, formatNutrient) {
  if (!labels.diagnosticText) return;
  for (const line of diagnosticWarningLines(data, labels.diagnosticText, formatNutrient)) {
    const row = document.createElement("tr");
    const cell = document.createElement("td");
    cell.colSpan = 5;
    cell.textContent = line;
    row.appendChild(cell);
    tableBody.appendChild(row);
  }
}

// Trial results are display-only. They never replace the current recipe or selection.
function appendRemedyRows(tableBody, data, labels, formatNutrient, formatAmount) {
  const report = data.nutrient_diagnostics?.evaluated_remedies;
  const t = labels.diagnosticText;
  if (!t || !report?.options?.length) return;
  for (const option of report.options) {
    const row = document.createElement("tr");
    const cell = document.createElement("td");
    cell.colSpan = 5;
    const details = document.createElement("details");
    const summary = document.createElement("summary");
    const nh4 = option.comparison?.N_NH4;
    const value = (amount, basis) => (basis === "quantified" ? "" : "≥") + formatNutrient(amount);
    const comparison = (key, item) => {
      const before = value(item.baseline_mg_per_l, item.basis);
      const after = value(item.candidate_mg_per_l, item.basis);
      const delta = item.absolute_error_reduction_mg_per_l;
      const errorChange = delta == null ? "" : ` · ${t("solver.remedy.error_reduction")}: ${formatNutrient(delta)}`;
      const evidence = item.basis === "quantified" ? "" : ` · ${t("solver.remedy.conditional")}`;
      return `${labels[key] || key}: ${before} → ${after} mg/L${errorChange}${evidence}`;
    };
    summary.textContent = `${t("solver.remedy.trial")}: ${option.name}${nh4 ? " — " + comparison("N_NH4", nh4) : ""}`;
    details.appendChild(summary);
    const line = (content) => {
      const p = document.createElement("p");
      p.textContent = content;
      details.appendChild(p);
    };
    if (option.status !== "evaluated_candidate") {
      line(t("solver.remedy.not_evaluated") + ": " + (option.reason || option.status));
    } else {
      line(t("solver.remedy.review"));
      for (const [key, item] of Object.entries(option.comparison)) line(comparison(key, item));
      for (const [key, translation] of [
        ["remaining_constraints", "solver.remedy.remaining"],
        ["introduced_constraints", "solver.remedy.introduced"],
        ["resolved_constraints", "solver.remedy.resolved"],
      ]) line(t(translation) + ": " + (option[key]?.join(", ") || "—"));
      const checks = option.feasibility?.constraint_checks || {};
      for (const key of option.remaining_constraints || []) {
        const check = checks[key];
        if (check) line(`${key}: ${t("solver.remedy." + check.status)} · ${check.minimum_mg_per_l ?? "—"} – ${check.maximum_mg_per_l ?? "—"} mg/L`);
      }
      line(t("solver.remedy." + option.feasibility.application_status));
      for (const fertilizer of option.candidate_fertilizers || []) {
        line(`${fertilizer.name}: ${formatAmount(fertilizer)}`);
      }
    }
    cell.appendChild(details);
    row.appendChild(cell);
    tableBody.appendChild(row);
  }
}

function targetRowValues(hasTarget, diagnostic, target, actual, delta, percent, formatNutrient) {
  return [
    hasTarget ? formatNutrient(target) : "-",
    diagnostic && diagnostic.final_mg_per_l === null ? `≥${formatNutrient(actual)}` : formatNutrient(actual),
    diagnostic ? (diagnostic.delta_mg_per_l === null ? "-" : formatNutrient(diagnostic.delta_mg_per_l)) : hasTarget ? formatNutrient(delta) : "-",
    diagnostic ? (diagnostic.delta_percent === null ? "-" : `${diagnostic.delta_percent.toFixed(1)}%`) : hasTarget && Number.isFinite(percent) ? `${percent.toFixed(1)}%` : "-",
  ];
}

function appendTargetRows(tableBody, data, displayKeys, labels, formatNutrient) {
  const targets = data.targets_mg_per_l || {};
  const achieved = data.achieved_elements_mg_per_l || {};
  const errors = data.errors_mg_per_l || {};
  const errorsPercent = data.errors_percent || {};
  const objectiveKeys = new Set(data.objective_elements || []);
  const reportOnlyKeys = new Set(data.ignored_elements || []);

  displayKeys.forEach((key) => {
    const row = document.createElement("tr");
    const keyCell = document.createElement("td");
    const keyLabel = document.createElement("span");
    keyLabel.textContent = labels[key] || key;
    keyCell.appendChild(keyLabel);
    const prioritySummary = labels.prioritySummary?.(key);
    if (prioritySummary) {
      const priorityBadge = document.createElement("small");
      priorityBadge.className = "solver-result-priority";
      priorityBadge.textContent = prioritySummary;
      keyCell.appendChild(priorityBadge);
    }
    if (reportOnlyKeys.has(key)) row.classList.add("solver-result-report-only");
    const nitrogenExtra = key !== "N_total" && NITROGEN_KEYS.includes(key);
    if (nitrogenExtra) keyCell.classList.add("solver-n-extra");

    const diagnostic = data.nutrient_diagnostics?.elements?.[key];
    const hasTarget = Object.prototype.hasOwnProperty.call(targets, key) || objectiveKeys.has(key);
    if (!hasTarget) row.classList.add("solver-result-inactive");
    const target = Number(targets[key] ?? 0);
    const actual = Number(achieved[key] ?? 0);
    const delta = Number.isFinite(errors[key]) ? Number(errors[key]) : actual - target;
    const percent = Number.isFinite(errorsPercent[key])
      ? Number(errorsPercent[key])
      : target ? (actual - target) / target * 100 : NaN;
    const values = targetRowValues(hasTarget, diagnostic, target, actual, delta, percent, formatNutrient);
    if (diagnostic) appendDiagnosticDetails(
      keyCell, diagnostic, labels, formatNutrient,
      Object.entries(data.nutrient_diagnostics?.fertilizer_contributions_mg_per_l || {})
        .map(([name, amounts]) => [name, amounts[key]])
        .filter(([, amount]) => amount != null),
      data.nutrient_diagnostics?.contribution_balance, key,
    );
    const cells = values.map((value) => {
      const cell = document.createElement("td");
      cell.textContent = value;
      if (nitrogenExtra) cell.classList.add("solver-n-extra");
      return cell;
    });
    if (nitrogenExtra) row.classList.add("solver-n-row");
    row.append(keyCell, ...cells);
    tableBody.appendChild(row);
  });
}

export function renderSolverTables({
  data,
  fertilizersTable,
  targetsTable,
  noFertilizersLabel,
  formatAmount,
  displayKeys,
  labels,
  formatNutrient,
}) {
  fertilizersTable.replaceChildren();
  targetsTable.replaceChildren();
  const fertilizers = Array.isArray(data?.fertilizers) ? data.fertilizers : [];
  if (fertilizers.length) appendFertilizerRows(fertilizersTable, fertilizers, formatAmount);
  else appendEmptyFertilizerRow(fertilizersTable, noFertilizersLabel);
  if (data) {
    appendNutrientRatios(targetsTable, data, labels, formatNutrient);
    appendWarningRows(targetsTable, data, labels, formatNutrient);
    appendRemedyRows(targetsTable, data, labels, formatNutrient, formatAmount);
    appendTargetRows(targetsTable, data, displayKeys, labels, formatNutrient);
  }
}

export function renderNutrientLimitInputs(table, definitions, values, t, onInput) {
  const sides = [["minimum", "solver.nutrientMinimum"], ["maximum", "solver.nutrientMaximum"]];
  table.replaceChildren();
  definitions.forEach(({ key, label }) => {
    const row = table.insertRow();
    row.insertCell().textContent = label;
    for (const [side, labelKey] of sides) {
      const input = document.createElement("input");
      input.type = "text";
      input.inputMode = "decimal";
      input.value = values[key]?.[side] ?? "";
      input.dataset.nutrientLimitElement = key;
      input.dataset.nutrientLimitSide = side;
      input.setAttribute("aria-label", `${label} · ${t(labelKey)}`);
      input.addEventListener("input", () => {
        (values[key] ??= {})[side] = input.value;
        onInput();
      });
      row.insertCell().appendChild(input);
    }
  });
}

function alternativeCostLines(alternatives, t, format) {
  return Object.entries(alternatives || {}).flatMap(([name, option]) => {
    const cost = option.cost;
    if (!Number.isFinite(cost?.total_cost) || !Number.isFinite(cost.cost_per_m3)) return [];
    const label = t("solver.alternative." + name);
    return [label + " · " + t("solver.costValues", {
      total: format(cost.total_cost), perM3: format(cost.cost_per_m3),
    })];
  });
}

export function renderRecommendationStatus(recommendationStatus, proposal, t, format) {
  if (!recommendationStatus || !proposal) return;
  const plan = proposal.delivery_plan;
  const findings = plan?.findings || [];
  const summary = [
    t("solver.recommendationDraft", { count: proposal.recommended_names.length, candidates: proposal.candidate_names.length }),
    proposal.delivery_error
      ? t("solver.recommendationDeliveryError", { reason: proposal.delivery_error })
      : t("solver.recommendationDelivery", { mode: plan?.mode || "-", count: findings.length }),
  ];
  if (proposal.comparison) {
    const maxError = (result) => Math.max(0, ...Object.values(result.errors_mg_per_l || {}).map(Math.abs));
    summary.push(t("solver.recommendationComparedValues", {
      selected: format(maxError(proposal.comparison.result)),
      bank: format(maxError(proposal.comparison.all_bank_result)),
    }));
  }
  if (findings.length) {
    summary.push(findings.map((item) => [
      item.tank, (item.materials || []).join(", "),
      item.code === "pair_risk" ? (item.risks || []).map((risk) => t("stock.risk." + risk)).join(" ")
        : t("stock.finding." + item.code),
    ].filter(Boolean).join(" · ")).join("; "));
  }
  const chemistry = plan?.precipitation_chemistry?.recipe_linked;
  if (chemistry) {
    const reports = [[t("stock.carrierTemperature"), chemistry.carrier],
      ...Object.entries(chemistry.tanks || {}), [t("stock.finalTemperature"), chemistry.fully_mixed_final]];
    summary.push(reports.filter(([, report]) => report).map(([label, report]) =>
      `${label}: ${t("stock.chemistryStatus." + report.status)}`).join("; "));
    summary.push(t("stock.chemistryLocal"));
  }
  if (plan?.ingredients?.length) {
    summary.push(plan.ingredients.filter((item) => item.solubility).map((item) =>
      `${item.name}: ${t("stock.solubility." + item.solubility.status)}`).join("; "));
  }
  if (plan?.final_solution) {
    summary.push(t("solver.recommendationDelivered", {
      values: Object.entries(proposal.delivered_target_deviations_mg_per_l || {}).map(([key, value]) =>
        `${key}: ${value == null ? "—" : format(value)}`).join("; "),
    }));
  }
  summary.push(...alternativeCostLines(proposal.alternatives, t, format));
  summary.push(t("solver.recommendationWinner", { name: t("solver.alternative." + proposal.selected_alternative) }));
  if (!proposal.delivery_checks?.can_apply) {
    summary.push(t("solver.recommendationBlocked", { reasons: (proposal.delivery_checks?.blocking_reasons || []).join(", ") }));
  }
  recommendationStatus.textContent = summary.join(" — ");
}

export function renderSolverFixedAmountRows({
  table, names, fertilizerOptions, locale, units, t, fixedGrams, invalidFixedAmounts, adjusters, onChange, onAmountChange,
}) {
  table.innerHTML = "";
  names.forEach((name) => {
    const row = document.createElement("tr");

    const nameCell = document.createElement("td");
    nameCell.textContent = fertilizerDisplayName(fertilizerOptions.find((fert) => fert.name === name) || { name }, locale);
    const role = document.createElement("button");
    role.type = "button";
    role.dataset.phAdjuster = name;
    role.textContent = t("solver.phAdjuster");
    role.setAttribute("aria-pressed", String(adjusters.has(name)));
    role.disabled = invalidFixedAmounts.has(name) || !(fixedGrams[name] > 0);
    role.addEventListener("click", () => {
      if (!(fixedGrams[name] > 0)) return;
      if (adjusters.has(name)) adjusters.delete(name);
      else adjusters.add(name);
      role.setAttribute("aria-pressed", String(adjusters.has(name)));
      onChange();
    });
    nameCell.classList.add("ph-adjuster-cell");
    nameCell.append(role);

    const valueCell = document.createElement("td");
    const input = document.createElement("input");
    input.type = "text";
    input.inputMode = "decimal";
    input.min = "0";
    input.step = "0.01";
    bindNonnegativeInput(input, {
      invalidText: invalidFixedAmounts.get(name),
      message: t("calculator.invalidDose"),
      parse: (value) => units.displayDoseToCanonical(value, name),
      readDisplay: () => units.formatDoseInput(fixedGrams[name] || 0, name),
      onEdit(value, invalidText) {
        if (invalidText !== null) invalidFixedAmounts.set(name, invalidText);
        else {
          invalidFixedAmounts.delete(name);
          fixedGrams[name] = value ?? 0;
          if (!value) adjusters.delete(name);
        }
        role.disabled = invalidText !== null || !(value > 0);
        role.setAttribute("aria-pressed", String(adjusters.has(name)));
        onAmountChange(fixedGrams[name]);
        onChange();
      },
    });
    appendDoseInput(valueCell, input, units.doseUnitDefinition(name).symbol);

    row.append(nameCell, valueCell);
    table.appendChild(row);
  });
}
