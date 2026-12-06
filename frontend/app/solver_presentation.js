export const HIERARCHICAL_MODEL = "hierarchical";
export const RELATIVE_MINIMAX_MODEL = "relative_minimax";

export function isPrioritizedModel(model) {
  return model === HIERARCHICAL_MODEL || model === RELATIVE_MINIMAX_MODEL;
}
export const NNLS_TUNING_MODEL = "nnls_tuning";
export const DEFAULT_TARGET_PRIORITY = 3;

export function normalizedPriority(value, fallback = DEFAULT_TARGET_PRIORITY) {
  const priority = Number(value);
  return Number.isInteger(priority) && priority >= 0 && priority <= 4 ? priority : fallback;
}

export function solverModelLabel(model, t) {
  if (model === HIERARCHICAL_MODEL) return t("solver.model.hierarchical");
  if (model === RELATIVE_MINIMAX_MODEL) return t("solver.model.relativeMinimax");
  return model === NNLS_TUNING_MODEL ? t("solver.model.nnlsTuning") : t("solver.model.massNnls");
}

export function targetPrioritySummary(data, key, t) {
  if (!isPrioritizedModel(data?.solver_model)) return "";
  const configured = data?.target_priorities?.[key];
  if (!configured) return "";
  const under = normalizedPriority(configured.under, 0);
  const over = normalizedPriority(configured.over, 0);
  if (under === 0 && over === 0) return t("solver.priority.reportOnlyResult");
  return t("solver.priority.resultSummary", {
    under: under || "–",
    over: over || "–",
  });
}

export function serializeTargetPriorities(definitions, excludedKeys, selections) {
  return Object.fromEntries(definitions.flatMap(({ key }) => {
    if (excludedKeys.has(key)) return [];
    const priorities = selections[key] || {
      under: DEFAULT_TARGET_PRIORITY,
      over: DEFAULT_TARGET_PRIORITY,
    };
    if (priorities.under === DEFAULT_TARGET_PRIORITY && priorities.over === DEFAULT_TARGET_PRIORITY) return [];
    return [[key, { ...priorities }]];
  }));
}

export function isSolverResultApplicable(result, lastRecommendation) {
  return result?.nutrient_diagnostics?.feasibility?.application_status === "verified_targets"
    && (!lastRecommendation || lastRecommendation.delivery_checks?.can_apply === true)
    && (!result.delivery_checks || result.delivery_checks.can_apply === true);
}
