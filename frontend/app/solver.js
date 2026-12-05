import { manualAcidSolveSettings } from "./stock_acid_view.js";
import {
  FALLBACK_SOLVER_CONFIG_DEFINITIONS,
  LAST_FERTILIZERS_ALLOWED_CONTEXT_KEY_PREFIX,
  NUTRIENT_FORMATTER,
  SOLVER_AUTO_APPLY_KEY,
  SUMMARY_COLUMN_ORDER,
} from "./constants.js";
import { bindNonnegativeInput, fertilizerDisplayName, fertilizerMatchesQuery, qs } from "./dom.js";
import {
  formatNumber,
  normalizeDecimalInputElement,
  parseAssayInput,
  parseDecimalInput,
} from "./formatting.js";
import { createSolutionChemistryView } from "./solution_chemistry_view.js";
import { createSolverEconomicsView } from "./solver_economics_view.js";
import { createInventoryControls } from "./inventory_controls.js";
import { applyScaledValues, bindScaleButtons, scaleAmountsByVolume } from "./scaling.js";
import {
  applySolverConfig,
  buildSolverConfigPayload,
  normalizeSolverConfigDefinitions,
} from "./solver_config.js";
import {
  activeFixedAmountCount,
  buildSolvePayload as createSolvePayload,
  parseNutrientLimitInputs,
  solverResultDisplayKeys,
} from "./solver_payload.js";
import { renderNutrientLimitInputs, renderRecommendationStatus, renderSolverFixedAmountRows, renderSolverTables } from "./solver_rendering.js";
import { buildReviewedSolverPrintableText, deliveryReviewText, manualReportAllowed } from "./solver_printable.js";
import {
  DEFAULT_TARGET_PRIORITY,
  HIERARCHICAL_MODEL,
  RELATIVE_MINIMAX_MODEL,
  NNLS_TUNING_MODEL,
  isPrioritizedModel,
  normalizedPriority,
  solverModelLabel,
  serializeTargetPriorities,
  targetPrioritySummary,
} from "./solver_presentation.js";
import { storageGet, storageSet } from "./storage.js";
import { readCatalogueSelection, remapSolverCatalogueState, saveCatalogueSelection } from "./browser_catalogue_storage.js";
import { createLatestRequestGate } from "../request_gate.js";

export function createSolverController({
  api, i18n, notifications, units, water, getSelectedFertilizers,
  onApplyResult, onFixedAmountsChange = () => {}, onSolved = () => {}, isActive,
  getStockSettings = () => null,
}) {
const solverTargetsTableEl = qs("#solverTargetsTable");
const solverTargetsTable = qs("#solverTargetsTable tbody");
let nutrientLimitInputs = {};
const solverAllowedFertilizersSelect = qs("#solverAllowedFertilizers");
const solverAllowedSearchInput = qs("#solverAllowedSearch");
const solverAllowedCount = qs("#solverAllowedCount");
const solverAllowedClearButton = qs("#solverAllowedClear");
const solverAllowedFromRecipeButton = qs("#solverAllowedFromRecipe");
const solverAllowedAllButton = qs("#solverAllowedAll");
const solverAllowedHideInactiveInput = qs("#solverAllowedHideInactive");
const solverOverridesDetails = qs("#solverOverrides");
const solverOverrideSummary = qs("#solverOverrideSummary");
const solverFixedTable = qs("#solverFixedTable tbody");
const solverFertilizersTable = qs("#solverFertilizersTable tbody");
const solverTargetsResultsTableEl = qs("#solverTargetsResultsTable");
const solverTargetsResultsTable = qs("#solverTargetsResultsTable tbody");
const solverTargetsResultsEmpty = qs("#solverTargetsResultsEmpty");
const solverModelUsed = qs("#solverModelUsed");
const solverMassModelHint = qs("#solverMassModelHint");
const solverTargetScaleDownButton = qs("#solverTargetScaleDown");
const solverTargetScaleUpButton = qs("#solverTargetScaleUp");
const solverTargetScaleValue = qs("#solverTargetScaleValue");
const solverPriorityLegend = qs("#solverPriorityLegend");
const solveButton = qs("#solveBtn");
const recommendButton = qs("#solverRecommend");
const autoRecommendInput = qs("#solverAutoRecommend");
const recommendationStatus = qs("#solverRecommendationStatus");
let recommendationTimer;
let lastRecommendation = null;
let recommendationRequest = null;
const AUTO_RECOMMEND_KEY = "horticalc.auto_recommend_fertilizers";
const copySolverResultsButton = qs("#copySolverResults");
const strictReportInput = qs("#solverStrictReport");
const makeSolverStocksButton = qs("#makeSolverStocks");
const solverAutoApplyInput = qs("#solverAutoApply");
const applySolverToCalculatorInlineButton = qs("#applySolverToCalculatorInline");
const saveSolverAsRecipeButton = qs("#saveSolverAsRecipe");
const applySolverToCalculatorButton = qs("#applySolverToCalculator");
const solverUreaToggle = qs("#solverUreaToggle");
const solverConfigResetDefaultsButton = qs("#solverConfigResetDefaults");
const solverConfigControls = {
  solver_model: qs("#solverConfigModel"),
  relative_weighting: qs("#solverConfigRelativeWeighting"),
  nitrogen_objective_mode: qs("#solverConfigNitrogenObjectiveMode"),
  overshoot_penalty: qs("#solverConfigOvershootPenalty"),
  irls_max_outer_iter: qs("#solverConfigIrlsMaxOuterIter"),
  scale_eps_mg_per_l: qs("#solverConfigScaleEpsMgPerL"),
  s_objective_enabled: qs("#solverConfigSObjectiveEnabled"),
  singleton_supplier_enabled: qs("#solverConfigSingletonSupplierEnabled"),
  singleton_share_threshold: qs("#solverConfigSingletonShareThreshold"),
  singleton_max_regress_pp: qs("#solverConfigSingletonMaxRegressPp"),
  singleton_underfill_enabled: qs("#solverConfigSingletonUnderfillEnabled"),
  singleton_underfill_share_threshold: qs("#solverConfigSingletonUnderfillShareThreshold"),
  singleton_underfill_max_iter: qs("#solverConfigSingletonUnderfillMaxIter"),
  n_total_governor_enabled: qs("#solverConfigNTotalGovernorEnabled"),
  n_total_governor_weight: qs("#solverConfigNTotalGovernorWeight"),
};
const solverTargetDefinitions = [
  "N_total", "N_NH4", "N_NO3", "N_UREA", "P", "K", "Ca", "Mg", "S",
  "Fe", "Mn", "Cu", "Zn", "B", "Mo", "Si", "Cl", "Na", "HCO3",
].map((key) => ({ key, label: key }));
const solverTargetValues = {};
const solverTargetBaseValues = { ...solverTargetValues };
const solverTargetPriorities = {};
const solverAllowedFertilizers = [];
const solverFixedGrams = {};
const invalidTargets = new Map();
const invalidFixedAmounts = new Map();
const solverAdjusters = new Set();
const solveRequests = createLatestRequestGate();
const t = (key, params) => i18n.t(key, params);
let tissueContext = null;
const tissueContextPanel = qs("#solverTissueContext");
const tissueContextRows = qs("#solverTissueContextRows");

function renderTissueContext() {
  if (!tissueContextPanel || !tissueContextRows) return;
  tissueContextPanel.hidden = !tissueContext;
  tissueContextRows.replaceChildren();
  if (!tissueContext) return;
  const { mode, result } = tissueContext;
  const append = (value) => {
    const line = document.createElement("p");
    line.textContent = value;
    tissueContextRows.append(line);
  };
  if (mode === "diagnosis") {
    append(result.reference_id + " — " + result.source);
    for (const row of result.rows) {
      append(row.element + ": " + (row.value ?? "—") + " " + row.unit + " — " + t("tissue." + row.status));
    }
  } else {
    append("WUE: " + tissueContext.input.wue_g_dry_per_l + " g/L");
    for (const [key, value] of Object.entries(result.targets_mg_per_l || {})) {
      append(key + ": " + (value ?? "—") + " mg/L");
    }
  }
}

function setTissueContext(context) {
  tissueContext = context ? structuredClone(context) : null;
  renderTissueContext();
}
const nutrientFormatter = NUTRIENT_FORMATTER;
const inventory = createInventoryControls({
  panel: qs("#solverInventory"),
  onChange: editNutrientValues,
  t,
  format: (value) => formatNumber(value, nutrientFormatter),
});
const economics = createSolverEconomicsView({
  t, getLocale: i18n.getLocale, onChange: editNutrientValues,
  format: (value) => formatNumber(value, nutrientFormatter),
});
const chemistry = createSolutionChemistryView({
  panel: qs("#solverSolutionChemistry"), t, onChange: editNutrientValues,
  format: (value) => formatNumber(value, nutrientFormatter),
});
const summaryColumnOrder = SUMMARY_COLUMN_ORDER;
let solverConfigDefinitions = [...FALLBACK_SOLVER_CONFIG_DEFINITIONS];
let fertilizerOptions = [];
let lastSolveResult = null;
let lastSolveRequest = null;
let solverTargetScaleFactor = 1;
let solverAllowedContext = "global";
let solverAllowedFilter = "";
let solverAllowedHideInactive = false;
let searchTimer;
let mounted = false;
let solverIgnoredElements = new Set();

const MASS_MODEL = "mass_nnls";
const REPORT_ONLY_TARGETS = new Set(["Na", "Cl"]);
const TARGET_PRIORITY_LEVELS = [1, 2, 3, 4, 0];

function setTargetPriorities(priorities = {}, ignoredElements = []) {
  solverIgnoredElements = new Set(Array.isArray(ignoredElements) ? ignoredElements : []);
  solverTargetDefinitions.forEach(({ key }) => {
    const reportOnly = REPORT_ONLY_TARGETS.has(key) || solverIgnoredElements.has(key);
    const configured = priorities?.[key] || {};
    solverTargetPriorities[key] = {
      under: reportOnly ? 0 : normalizedPriority(configured.under),
      over: reportOnly ? 0 : normalizedPriority(configured.over),
    };
  });
}

function buildCurrentSolverConfig() {
  return {
    ...buildSolverConfigPayload(solverConfigDefinitions, solverConfigControls),
    ignored_elements: [...solverIgnoredElements],
    target_priorities: serializeTargetPriorities(solverTargetDefinitions, new Set([...REPORT_ONLY_TARGETS, ...solverIgnoredElements]), solverTargetPriorities),
  };
}

function persistSolverConfig(config = buildCurrentSolverConfig()) {
  return api.persistPreferences({ solver_config: config }).then(() => true).catch((error) => {
    notifications.reportError(error, t("errors.saveFailed"));
    return false;
  });
}

function syncSolverModelControls() {
  const model = solverConfigControls.solver_model?.value || MASS_MODEL;
  const tuningEnabled = model === NNLS_TUNING_MODEL;
  Object.entries(solverConfigControls).forEach(([key, input]) => {
    if (input && key !== "solver_model") input.disabled = !tuningEnabled;
  });
  if (solverMassModelHint) {
    const hintKey = model === RELATIVE_MINIMAX_MODEL
      ? "solver.modelRelativeMinimaxHint"
      : model === HIERARCHICAL_MODEL
      ? "solver.modelHierarchicalHint"
      : model === NNLS_TUNING_MODEL
        ? "solver.modelNnlsTuningHint"
        : "solver.modelMassHint";
    solverMassModelHint.dataset.i18n = hintKey;
    solverMassModelHint.textContent = t(hintKey);
  }
  solverPriorityLegend?.classList.toggle("is-hidden", !isPrioritizedModel(model));
}

function applyConfig(config = {}) {
  setTargetPriorities(config.target_priorities, config.ignored_elements);
  applySolverConfig(solverConfigDefinitions, solverConfigControls, config);
  syncSolverModelControls();
  renderSolverTargetsTable();
  renderSolverResults(null);
}

function updateSolverTargetScaleDisplay() {
  if (solverTargetScaleValue) solverTargetScaleValue.textContent = `${solverTargetScaleFactor.toFixed(2)}x`;
}

function applySolverTargetScaleFactor(nextFactor) {
  solverTargetScaleFactor = applyScaledValues(
    solverTargetDefinitions,
    nextFactor,
    (field) => solverTargetBaseValues[field.key],
    (field, value) => {
      if (Object.prototype.hasOwnProperty.call(solverTargetBaseValues, field.key)) solverTargetValues[field.key] = value;
      else delete solverTargetValues[field.key];
    },
  );
  updateSolverTargetScaleDisplay();
  renderSolverTargetsTable();
  renderSolverResults(null);
}

function buildNutrientLimits() {
  const { limits, invalidElement } = parseNutrientLimitInputs(nutrientLimitInputs);
  if (invalidElement) throw new Error(t("solver.invalidNutrientLimit", { element: invalidElement }));
  return limits;
}

function inputError() {
  if (invalidTargets.size) return t("solver.invalidTarget");
  if (solverAllowedFertilizers.some((name) => invalidFixedAmounts.has(name))) return t("calculator.invalidDose");
  return null;
}

function requireValidInputs() {
  const error = inputError();
  if (error) throw new RangeError(error);
}

function buildSolvePayload(recommending = false) {
  requireValidInputs();
  return createSolvePayload({
    nutrientLimits: buildNutrientLimits(),
    inventoryOptions: inventory.options(units.liters),
    solutionChemistry: chemistry.options(),
    fertilizerPrices: economics.prices(recommending ? null : solverAllowedFertilizers),
    fertilizerStock: economics.stock(),
    liters: units.liters,
    targetValues: solverTargetValues,
    waterMgPerL: water.buildWaterPayload(),
    roMgPerL: water.buildRoPayload?.(),
    osmosisPercent: water.requireOsmosisPercent(),
    allowedFertilizers: solverAllowedFertilizers,
    fixedGrams: solverFixedGrams,
    phAdjusterNames: [...solverAdjusters],
    ureaAsNh4: solverUreaToggle.checked,
    solverConfig: buildCurrentSolverConfig(),
  });
}

function editNutrientValues() {
  renderSolverResults(null);
  scheduleRecommendation();
}

function renderNutrientLimits() {
  renderNutrientLimitInputs(qs("#solverNutrientLimitsTable tbody"), solverTargetDefinitions, nutrientLimitInputs, t, editNutrientValues);
}

function renderSolverTargetsTable() {
  const priorityEnabled = isPrioritizedModel(solverConfigControls.solver_model?.value);
  solverTargetsTableEl?.classList.toggle("solver-priorities-active", priorityEnabled);
  solverTargetsTableEl
    ?.closest(".solver-comparison-grid")
    ?.classList.toggle("solver-comparison-grid--priorities", priorityEnabled);
  solverTargetsTable.innerHTML = "";
  solverTargetDefinitions.forEach((field) => {
    const row = document.createElement("tr");

    const labelCell = document.createElement("td");
    labelCell.textContent = field.labelKey ? t(field.labelKey) : field.label;

    const valueCell = document.createElement("td");
    const input = document.createElement("input");
    input.type = "text";
    input.inputMode = "decimal";
    input.min = "0";
    input.step = "0.1";
    input.dataset.targetKey = field.key;
    bindNonnegativeInput(input, {
      invalidText: invalidTargets.get(field.key),
      message: t("solver.invalidTarget"),
      parse: parseAssayInput,
      readDisplay: () => solverTargetValues[field.key] ?? "",
      onEdit(value, invalidText) {
        if (invalidText !== null) invalidTargets.set(field.key, invalidText);
        else {
          invalidTargets.delete(field.key);
          if (value === null) {
            delete solverTargetValues[field.key];
            delete solverTargetBaseValues[field.key];
          } else {
            solverTargetValues[field.key] = value;
            solverTargetBaseValues[field.key] = value / solverTargetScaleFactor;
          }
        }
        editNutrientValues();
      },
    });
    valueCell.appendChild(input);

    const reportOnly = REPORT_ONLY_TARGETS.has(field.key);
    const priorities = solverTargetPriorities[field.key] || {
      under: reportOnly ? 0 : DEFAULT_TARGET_PRIORITY,
      over: reportOnly ? 0 : DEFAULT_TARGET_PRIORITY,
    };
    const createPriorityCell = (direction) => {
      const cell = document.createElement("td");
      cell.className = "solver-priority-cell";
      const select = document.createElement("select");
      select.className = "solver-priority-select";
      TARGET_PRIORITY_LEVELS.forEach((priority) => {
        const option = document.createElement("option");
        option.value = String(priority);
        option.textContent = priority === 0
          ? t("solver.priority.reportOnly")
          : t(`solver.priority.level${priority}`);
        select.appendChild(option);
      });
      select.value = String(priorities[direction]);
      select.disabled = reportOnly || !priorityEnabled;
      select.setAttribute(
        "aria-label",
        t(`solver.priority.${direction}Aria`, { element: field.label }),
      );
      select.title = reportOnly
        ? t("solver.reportOnlyHint")
        : priorityEnabled
          ? t(`solver.priority.${direction}Hint`, { element: field.label })
          : t("solver.priority.selectHierarchicalHint");
      select.addEventListener("change", () => {
        solverIgnoredElements.delete(field.key);
        solverTargetPriorities[field.key][direction] = normalizedPriority(select.value);
        const current = solverTargetPriorities[field.key];
        row.classList.toggle("solver-target-report-only", current.under === 0 && current.over === 0);
        renderSolverResults(null);
        persistSolverConfig();
      });
      cell.appendChild(select);
      return cell;
    };
    row.classList.toggle("solver-target-report-only", priorities.under === 0 && priorities.over === 0);

    row.append(labelCell, valueCell, createPriorityCell("under"), createPriorityCell("over"));
    solverTargetsTable.appendChild(row);
  });
}

function updateSolverAllowedCount() {
  if (!solverAllowedCount) {
    return;
  }
  const visibleCount = getVisibleSolverAllowedOptions().length;
  const selectedCount = solverAllowedFertilizers.length;
  const suffix = solverAllowedFilter.trim() ? t("status.visibleSuffix", { count: visibleCount }) : "";
  solverAllowedCount.textContent = t("status.selectedCount", { count: selectedCount, suffix });
}

function solverAllowedMatchesFilter(fert) {
  if (solverAllowedHideInactive && !solverAllowedFertilizers.includes(fert.name)) {
    return false;
  }
  const query = solverAllowedFilter.trim().toLowerCase();
  if (!query) {
    return true;
  }
  return fertilizerMatchesQuery(fert, query) || [fert.liquid ? t("common.liquid") : t("common.solid"), String(fert.weight_factor ?? "")]
    .some((value) => String(value || "").toLowerCase().includes(query));
}

function getVisibleSolverAllowedOptions() {
  return fertilizerOptions.filter(solverAllowedMatchesFilter);
}

function setSolverAllowedRowState(row, checked) {
  row.classList.toggle("is-selected", checked);
  const checkbox = qs('input[type="checkbox"]', row);
  if (checkbox) {
    checkbox.checked = checked;
  }
  const pressed = checked ? "true" : "false";
  row.setAttribute("aria-selected", pressed);
}

function renderSolverAllowedOptions() {
  if (!solverAllowedFertilizersSelect) {
    return;
  }
  if (!isActive()) {
    updateSolverAllowedCount();
    return;
  }
  solverAllowedFertilizersSelect.innerHTML = "";
  const visibleOptions = getVisibleSolverAllowedOptions();

  const table = document.createElement("table");
  table.className = "grid grid--form solver-picker-table";

  const colgroup = document.createElement("colgroup");
  const checkCol = document.createElement("col");
  checkCol.className = "col-check";
  const nameCol = document.createElement("col");
  colgroup.append(checkCol, nameCol);

  const thead = document.createElement("thead");
  const headRow = document.createElement("tr");
  const checkHead = document.createElement("th");
  checkHead.textContent = "";
  const nameHead = document.createElement("th");
  nameHead.textContent = t("common.fertilizer");
  headRow.append(checkHead, nameHead);
  thead.appendChild(headRow);

  const tbody = document.createElement("tbody");
  table.append(colgroup, thead, tbody);

  if (!visibleOptions.length) {
    const emptyRow = document.createElement("tr");
    const emptyCell = document.createElement("td");
    emptyCell.colSpan = 2;
    emptyCell.textContent = t("solver.noFertilizersFound");
    emptyRow.appendChild(emptyCell);
    tbody.appendChild(emptyRow);
    solverAllowedFertilizersSelect.appendChild(table);
    updateSolverAllowedCount();
    return;
  }

  visibleOptions.forEach((fert) => {
    const name = fert.name;
    const row = document.createElement("tr");
    row.className = "solver-picker-row";
    row.setAttribute("role", "option");
    row.tabIndex = 0;

    const checkCell = document.createElement("td");
    checkCell.className = "solver-picker-check";
    const checkbox = document.createElement("input");
    checkbox.type = "checkbox";
    checkbox.value = name;
    checkbox.setAttribute("aria-label", name);
    checkbox.checked = solverAllowedFertilizers.includes(name);
    checkbox.addEventListener("change", () => {
      if (checkbox.checked) {
        updateSolverAllowedFertilizers([name], "merge", { rerenderPicker: false });
      } else {
        updateSolverAllowedFertilizers(
          solverAllowedFertilizers.filter((allowedName) => allowedName !== name),
          "replace",
          { rerenderPicker: false }
        );
      }
      setSolverAllowedRowState(row, checkbox.checked);
    });
    row.addEventListener("click", (event) => {
      if (event.target === checkbox) {
        return;
      }
      checkbox.checked = !checkbox.checked;
      checkbox.dispatchEvent(new Event("change", { bubbles: true }));
    });
    row.addEventListener("keydown", (event) => {
      if (event.key !== " " && event.key !== "Enter") {
        return;
      }
      event.preventDefault();
      checkbox.checked = !checkbox.checked;
      checkbox.dispatchEvent(new Event("change", { bubbles: true }));
    });

    const nameCell = document.createElement("td");
    nameCell.textContent = fertilizerDisplayName(fert, i18n.getLocale?.());
    checkCell.appendChild(checkbox);
    row.append(checkCell, nameCell);
    setSolverAllowedRowState(row, checkbox.checked);
    tbody.appendChild(row);
  });
  solverAllowedFertilizersSelect.appendChild(table);
  updateSolverAllowedCount();
}

function activeSolverOverrideCount() {
  return activeFixedAmountCount(solverFixedGrams);
}

function syncSolverOverridePanel({ forceOpen = false } = {}) {
  const activeCount = activeSolverOverrideCount();
  if (solverOverrideSummary) {
    solverOverrideSummary.textContent = t("status.activeCount", { count: activeCount });
  }
  if (solverOverridesDetails && (forceOpen || activeCount > 0)) {
    solverOverridesDetails.open = true;
  }
  onFixedAmountsChange(activeCount);
}

function renderSolverFixedTable() {
  if (!isActive()) return;
  renderSolverFixedAmountRows({
    table: solverFixedTable, names: solverAllowedFertilizers, fertilizerOptions,
    locale: i18n.getLocale?.(), units, t, fixedGrams: solverFixedGrams,
    invalidFixedAmounts, adjusters: solverAdjusters,
    onChange: () => renderSolverResults(null),
    onAmountChange: (amount) => syncSolverOverridePanel({ forceOpen: amount > 0 }),
  });
  syncSolverOverridePanel();
}

function renderSolverResults(data) {
  if (strictReportInput && data !== lastSolveResult) strictReportInput.checked = true;
  if (!data) {
    if (recommendationTimer) window.clearTimeout(recommendationTimer);
    lastRecommendation = null;
    recommendationRequest = null;
    if (recommendationStatus) recommendationStatus.textContent = "";
    solveRequests.invalidate();
    lastSolveRequest = null;
  }
  lastSolveResult = data || null;
  inventory.render(data?.nutrient_diagnostics?.inventory_uncertainty);
  chemistry.render(data?.nutrient_diagnostics?.solution_chemistry);
  economics.render(lastRecommendation?.cost || data?.nutrient_diagnostics?.economics);
  if (data?.delivery_checks && recommendationStatus) recommendationStatus.textContent = deliveryReviewText(data, t);
  updateSolverResultActions();
  solverTargetsResultsTableEl?.classList.toggle("is-hidden", !data);
  solverTargetsResultsEmpty?.classList.toggle("is-hidden", Boolean(data));
  if (solverModelUsed) {
    solverModelUsed.textContent = data?.solver_model
      ? `${t("solver.modelLabel")}: ${solverModelLabel(data.solver_model, t)}`
      : "";
  }
  renderSolverTables({
    data,
    fertilizersTable: solverFertilizersTable,
    targetsTable: solverTargetsResultsTable,
    noFertilizersLabel: t("solver.noFertilizersCalculated"),
    formatAmount: (fertilizer) =>
      `${units.formatDoseDisplay(Number(fertilizer.grams), fertilizer.name)} ${units.doseUnitDefinition(fertilizer.name).symbol}`,
    displayKeys: data ? solverResultDisplayKeys(data, summaryColumnOrder) : [],
    labels: {
      N_total: t("solver.nTotal"),
      N_NO3: t("solver.nNo3"),
      N_NH4: t("solver.nNh4"),
      N_UREA: t("solver.nUrea"),
      prioritySummary: (key) => targetPrioritySummary(data, key, t),
      fertilizer: t("common.fertilizer"),
      diagnosticText: t,
    },
    formatNutrient: (value) => formatNumber(value, nutrientFormatter, i18n.getLocale()),
  });
}

function solverAutoApplyEnabled() {
  return !solverAutoApplyInput || solverAutoApplyInput.checked;
}

function restoreSolverAutoApplyPreference() {
  if (!solverAutoApplyInput) {
    return;
  }
  const stored = storageGet(SOLVER_AUTO_APPLY_KEY, true);
  solverAutoApplyInput.checked = stored !== false;
}

function persistSolverAutoApplyPreference() {
  if (!solverAutoApplyInput) {
    return;
  }
  storageSet(SOLVER_AUTO_APPLY_KEY, solverAutoApplyInput.checked);
}

async function buildSolverClipboardText() {
  const result = lastSolveResult;
  const request = lastSolveRequest;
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
  if (result !== lastSolveResult) return null;
  return buildReviewedSolverPrintableText({ result, calculation, liters: calculateData.liters, osmosisPercent: calculateData.osmosis_percent, t, units, allowManualReport: strictReportInput?.checked === false });
}

async function copySolverResultsToClipboard() {
  if (!lastSolveResult || !Array.isArray(lastSolveResult.fertilizers)) {
    notifications.reportError(null, t("solver.noResult"));
    return;
  }

  try {
    const text = await buildSolverClipboardText();
    if (text === null) return;
    await notifications.copyText(text);
    notifications.setCopySolverStatus(t("status.copied"));
  } catch (error) {
    notifications.reportError(error, t("errors.copyFailed"));
    notifications.setCopySolverStatus(t("status.copyFailed"));
  }
}

async function solveRecipe(stockSettings = null) {
  const payload = buildSolvePayload();
  const data = await api.solve({ ...payload, evaluate_remedies: true, ...(stockSettings ? { stock_settings: stockSettings } : {}) }, t("errors.solveFailed"));
  return { data, payload };
}

async function runSolve({ allowAutoApply = true, stockSettings } = {}) {
  if (recommendationTimer) window.clearTimeout(recommendationTimer);
  try { if (stockSettings === undefined) stockSettings = getStockSettings(); }
  catch (error) { notifications.reportError(error, t("errors.solveFailed")); return; }
  if (!solverAllowedFertilizers.length) {
    notifications.reportError(null, t("solver.noAllowed"));
    return;
  }
  const acidSettings = manualAcidSolveSettings(stockSettings, solverAdjusters);
  renderSolverResults(null);
  const version = solveRequests.reserve();
  try {
    const { data, payload } = await solveRecipe(acidSettings);
    if (!solveRequests.isCurrent(version)) return;
    lastSolveRequest = payload;
    renderSolverResults(data);
    onSolved(data);
    if (allowAutoApply && solverAutoApplyEnabled() && resultCanApply(data)) {
      onApplyResult({ switchToCalculator: false });
    }
  } catch (error) {
    if (solveRequests.isCurrent(version)) notifications.reportError(error, t("errors.solveFailed"));
  }
}

async function recommendFromBank({ automatic = false } = {}) {
  if (recommendationTimer) window.clearTimeout(recommendationTimer);
  if (!Object.values(solverTargetValues).some((value) => Number.isFinite(value) && value > 0)) {
    if (!automatic) notifications.reportError(null, t("solver.recommendationTargetsRequired"));
    return;
  }
  renderSolverResults(null);
  const version = solveRequests.reserve();
  recommendationRequest = version;
  if (recommendationStatus) recommendationStatus.textContent = t("solver.recommendationRunning");
  try {
    const payload = JSON.parse(JSON.stringify(buildSolvePayload(true)));
    const stockSettings = getStockSettings();
    const proposal = await api.recommend({
      ...payload, ...(stockSettings ? { stock_settings: stockSettings } : {}),
    }, t("errors.solveFailed"));
    if (!solveRequests.isCurrent(version)) return;
    // In smart mode the proposal is editable; never automatically apply or save it.
    updateSolverAllowedFertilizers(proposal.recommended_names, "replace", { persist: false });
    lastSolveRequest = { ...payload, fertilizers_allowed: proposal.recommended_names };
    lastRecommendation = proposal;
    renderSolverResults({ ...proposal.result, delivery_plan: proposal.delivery_plan, delivery_error: proposal.delivery_error, delivery_checks: proposal.delivery_checks });
    renderRecommendationStatus(recommendationStatus, proposal, t, (value) => formatNumber(value, nutrientFormatter));
  } catch (error) {
    if (!solveRequests.isCurrent(version)) return;
    if (recommendationStatus) recommendationStatus.textContent = error?.message || t("errors.solveFailed");
    if (!automatic) notifications.reportError(error, t("errors.solveFailed"));
  } finally {
    if (recommendationRequest === version) recommendationRequest = null;
  }
}

function invalidateRecommendation() {
  // A delivery screen only authorizes the settings used in that proposal.
  if (lastRecommendation || recommendationRequest !== null) renderSolverResults(null);
}

function scheduleRecommendation() {
  if (recommendationTimer) window.clearTimeout(recommendationTimer);
  if (!mounted || !autoRecommendInput?.checked || inputError()) return;
  recommendationTimer = window.setTimeout(() => recommendFromBank({ automatic: true }), 700);
}

function applyNutrientSolution(solution) {
  if (Object.prototype.hasOwnProperty.call(solution || {}, "solution_chemistry")) chemistry.restore(solution.solution_chemistry);
  if (Object.prototype.hasOwnProperty.call(solution || {}, "fertilizer_prices_per_kg")) economics.restore(solution.fertilizer_prices_per_kg);
  if (Object.prototype.hasOwnProperty.call(solution || {}, "fertilizer_stock_kg")) economics.restoreStock(solution.fertilizer_stock_kg);
  if (Object.prototype.hasOwnProperty.call(solution || {}, "inventory_uncertainty")) {
    inventory.restore(solution.inventory_uncertainty);
  }
  invalidTargets.clear();
  const targets = solution?.targets_mg_per_l || solution?.targets || {};
  if (Object.prototype.hasOwnProperty.call(solution || {}, "nutrient_bounds_mg_per_l")) {
    nutrientLimitInputs = Object.fromEntries(Object.entries(solution.nutrient_bounds_mg_per_l || {})
      .map(([key, limits]) => [key, { ...limits }]));
    renderNutrientLimits();
  }
  solverTargetScaleFactor = 1.0;
  solverTargetDefinitions.forEach((field) => {
    delete solverTargetBaseValues[field.key];
    delete solverTargetValues[field.key];
    if (Number.isFinite(targets[field.key])) {
      solverTargetBaseValues[field.key] = targets[field.key];
      solverTargetValues[field.key] = targets[field.key];
    }
  });
  updateSolverTargetScaleDisplay();
  if (solution && Object.prototype.hasOwnProperty.call(solution, "solver_config")) {
    applyConfig(solution.solver_config || {});
  } else {
    renderSolverTargetsTable();
  }
  renderSolverResults(null);
}

function resetSolverTargets() {
  invalidTargets.clear();
  chemistry.restore(null);
  inventory.restore(null);
  nutrientLimitInputs = {};
  renderNutrientLimits();
  solverTargetScaleFactor = 1.0;
  solverTargetDefinitions.forEach((field) => {
    delete solverTargetValues[field.key];
    delete solverTargetBaseValues[field.key];
  });
  updateSolverTargetScaleDisplay();
  renderSolverTargetsTable();
  renderSolverResults(null);
}

function resultCanApply(result = lastSolveResult) {
  return result?.nutrient_diagnostics?.feasibility?.application_status === "verified_targets"
    && (!lastRecommendation || lastRecommendation.delivery_checks?.can_apply === true)
    && (!result.delivery_checks || result.delivery_checks.can_apply === true);
}

function updateSolverResultActions() {
  const hasResult = !!(lastSolveResult && Array.isArray(lastSolveResult.fertilizers));
  const canApply = hasResult && lastSolveResult.fertilizers.length > 0 && resultCanApply();
  const manual = hasResult && !canApply && manualReportAllowed(lastSolveResult);
  if (strictReportInput) {
    strictReportInput.disabled = !manual;
    if (!manual) strictReportInput.checked = true;
  }
  saveSolverAsRecipeButton.disabled = !canApply;
  makeSolverStocksButton.disabled = !canApply;
  applySolverToCalculatorButton.disabled = !canApply;
  if (copySolverResultsButton) {
    copySolverResultsButton.disabled = !hasResult;
    copySolverResultsButton.dataset.i18n = canApply ? "common.copyClipboard"
      : manual && strictReportInput?.checked === false ? "solver.manualCopy" : "solver.diagnosticCopy";
    copySolverResultsButton.textContent = t(copySolverResultsButton.dataset.i18n);
  }
  if (applySolverToCalculatorInlineButton) {
    applySolverToCalculatorInlineButton.disabled = !canApply;
  }
}

function pruneSolverFixedGrams() {
  for (const name of invalidFixedAmounts.keys()) if (!solverAllowedFertilizers.includes(name)) invalidFixedAmounts.delete(name);
  Object.keys(solverFixedGrams).forEach((key) => {
    if (!solverAllowedFertilizers.includes(key)) {
      delete solverFixedGrams[key];
      solverAdjusters.delete(key);
    }
  });
}

function setSolverAdjusters(names = []) {
  solverAdjusters.clear();
  for (const name of names) {
    if (solverAllowedFertilizers.includes(name) && solverFixedGrams[name] > 0) solverAdjusters.add(name);
  }
  renderSolverFixedTable();
  renderSolverResults(null);
}

function setSolverFixedGrams(values = {}) {
  invalidFixedAmounts.clear();
  solverAdjusters.clear();
  Object.keys(solverFixedGrams).forEach((key) => delete solverFixedGrams[key]);
  Object.entries(values).forEach(([name, value]) => {
    const numeric = Number(value);
    if (solverAllowedFertilizers.includes(name) && Number.isFinite(numeric) && numeric > 0) {
      solverFixedGrams[name] = numeric;
    }
  });
  renderSolverFixedTable();
  renderSolverResults(null);
}

function setSolverUreaAsNh4(value) {
  solverUreaToggle.checked = Boolean(value);
  renderSolverResults(null);
}

function missingFertilizers(names = []) {
  const available = new Set(fertilizerOptions.map((fertilizer) => fertilizer.name));
  return names.filter((name) => !available.has(name));
}

function updateSolverAllowedFertilizers(names, mode = "merge", { rerenderPicker = true, persist = true, recover = false } = {}) {
  const uniqueNames = Array.from(new Set(names.filter(Boolean)));
  if (mode === "replace") {
    solverAllowedFertilizers.length = 0;
    solverAllowedFertilizers.push(...uniqueNames);
  } else {
    uniqueNames.forEach((name) => {
      if (!solverAllowedFertilizers.includes(name)) {
        solverAllowedFertilizers.push(name);
      }
    });
  }
  pruneSolverFixedGrams();
  if (rerenderPicker) {
    renderSolverAllowedOptions();
  } else {
    updateSolverAllowedCount();
  }
  renderSolverFixedTable();
  if (persist) persistSolverAllowedToStorage(recover);
  renderSolverResults(null);
}

function normalizeSolverAllowedContext(context) {
  if (typeof context !== "string") {
    return "global";
  }
  const trimmed = context.trim();
  return trimmed || "global";
}

function solverAllowedStorageKey(context = solverAllowedContext) {
  const normalized = normalizeSolverAllowedContext(context);
  return `${LAST_FERTILIZERS_ALLOWED_CONTEXT_KEY_PREFIX}${normalized}`;
}

function persistSolverAllowedToStorage(recover = false) {
  try { saveCatalogueSelection(fertilizerOptions, solverAllowedStorageKey(), solverAllowedFertilizers, { recover }); }
  catch (error) { notifications.reportError(error, t("catalogue.migrationFailed")); }
}

function syncSolverAllowedWithSelection(mode = "merge") {
  const names = getSelectedFertilizers();
  if (!names.length) {
    return false;
  }
  updateSolverAllowedFertilizers(names, mode);
  return true;
}

function restoreSolverAllowedFromStorage(context = solverAllowedContext) {
  let filtered;
  try { filtered = readCatalogueSelection(fertilizerOptions, solverAllowedStorageKey(context)); }
  catch (error) { notifications.reportError(error, t("catalogue.migrationFailed")); return false; }
  if (filtered === null) return false;
  solverAllowedFertilizers.length = 0;
  solverAllowedFertilizers.push(...filtered);
  renderSolverAllowedOptions();
  renderSolverFixedTable();
  return true;
}

function setFertilizers(fertilizers, { persist = true } = {}) {
  const next = remapSolverCatalogueState(fertilizerOptions, fertilizers || [], solverAllowedFertilizers, solverFixedGrams, solverAdjusters);
  fertilizerOptions = fertilizers || [];
  economics.setCatalogue(fertilizerOptions);
  Object.keys(solverFixedGrams).forEach((name) => delete solverFixedGrams[name]);
  Object.assign(solverFixedGrams, next.fixed);
  solverAdjusters.clear();
  next.adjusters.forEach((name) => solverAdjusters.add(name));
  updateSolverAllowedFertilizers(next.allowed, "replace", { persist });
}

function setAllowedContext(context) {
  solverAllowedContext = normalizeSolverAllowedContext(context);
  return restoreSolverAllowedFromStorage(solverAllowedContext);
}

function scaleFixedAmounts(previousLiters, nextLiters) {
  Object.assign(
    solverFixedGrams,
    scaleAmountsByVolume(solverFixedGrams, previousLiters, nextLiters),
  );
  renderSolverFixedTable();
}

function bindConfigEvents() {
  solverConfigDefinitions.forEach((definition) => {
    const input = solverConfigControls[definition.key];
    if (!input || input.dataset.solverBound === "true") return;
    input.dataset.solverBound = "true";
    const eventName = definition.type === "boolean"
      || definition.type === "string"
      || definition.key === "nitrogen_objective_mode"
      ? "change"
      : "input";
    input.addEventListener(eventName, () => {
      if (definition.type !== "boolean"
        && definition.type !== "string"
        && definition.key !== "nitrogen_objective_mode"
        && parseDecimalInput(input.value) === null) return;
      if (definition.key === "solver_model") {
        syncSolverModelControls();
        renderSolverTargetsTable();
      }
      renderSolverResults(null);
      persistSolverConfig();
    });
    if (definition.type !== "boolean"
      && definition.type !== "string"
      && definition.key !== "nitrogen_objective_mode") {
      input.addEventListener("change", () => {
        normalizeDecimalInputElement(input, parseDecimalInput(input.value));
      });
    }
  });
}

function mount({ configDefinitions = [], config = {} } = {}) {
  solverConfigDefinitions = normalizeSolverConfigDefinitions(
    configDefinitions,
    FALLBACK_SOLVER_CONFIG_DEFINITIONS,
    (key) => Boolean(solverConfigControls[key]),
  );
  setTargetPriorities(config.target_priorities, config.ignored_elements);
  applySolverConfig(solverConfigDefinitions, solverConfigControls, config);
  syncSolverModelControls();
  bindConfigEvents();
  if (mounted) return;
  mounted = true;
  restoreSolverAutoApplyPreference();
  inventory.mount();
  if (autoRecommendInput) autoRecommendInput.checked = storageGet(AUTO_RECOMMEND_KEY, false) === true;
  recommendButton.addEventListener("click", () => recommendFromBank());
  autoRecommendInput?.addEventListener("change", () => {
    storageSet(AUTO_RECOMMEND_KEY, autoRecommendInput.checked);
    if (!autoRecommendInput.checked) {
      if (recommendationTimer) window.clearTimeout(recommendationTimer);
      solveRequests.invalidate();
      if (!lastRecommendation && recommendationStatus) recommendationStatus.textContent = "";
      return;
    }
    scheduleRecommendation();
  });
  renderSolverTargetsTable();
  renderNutrientLimits();
  updateSolverTargetScaleDisplay();
  updateSolverResultActions();
  bindScaleButtons(
    solverTargetScaleDownButton,
    solverTargetScaleUpButton,
    () => solverTargetScaleFactor,
    applySolverTargetScaleFactor,
  );
  solverAllowedSearchInput?.addEventListener("input", (event) => {
    solverAllowedFilter = event.target.value || "";
    if (searchTimer) clearTimeout(searchTimer);
    searchTimer = window.setTimeout(renderSolverAllowedOptions, 150);
  });
  solverAllowedFromRecipeButton?.addEventListener("click", () => syncSolverAllowedWithSelection("merge"));
  solverAllowedAllButton?.addEventListener("click", () => {
    updateSolverAllowedFertilizers(fertilizerOptions.map(({ name }) => name), "replace");
  });
  solverAllowedHideInactiveInput?.addEventListener("change", (event) => {
    solverAllowedHideInactive = event.target.checked;
    renderSolverAllowedOptions();
  });
  solverAllowedClearButton?.addEventListener("click", () => updateSolverAllowedFertilizers([], "replace", { recover: true }));
  solverAutoApplyInput?.addEventListener("change", persistSolverAutoApplyPreference);
  solverConfigResetDefaultsButton?.addEventListener("click", async () => {
    setTargetPriorities();
    applySolverConfig(solverConfigDefinitions, solverConfigControls);
    syncSolverModelControls();
    renderSolverTargetsTable();
    renderSolverResults(null);
    if (await persistSolverConfig({})) notifications.setSolverApplyStatus(t("solver.configResetDone"));
  });
  solverUreaToggle.addEventListener("change", () => renderSolverResults(null));
  solveButton.addEventListener("click", () => runSolve());
  strictReportInput?.addEventListener("change", updateSolverResultActions);
  copySolverResultsButton?.addEventListener("click", copySolverResultsToClipboard);
  applySolverToCalculatorInlineButton?.addEventListener("click", () => onApplyResult({ switchToCalculator: true }));
}

function activate() {
  refreshLocalized();
}

function deactivate() {
  solverAllowedFertilizersSelect.replaceChildren();
  solverFixedTable.replaceChildren();
}

function refreshLocalized() {
  renderTissueContext();
  economics.refresh();
  renderNutrientLimits();
  renderSolverAllowedOptions();
  renderSolverFixedTable();
  renderSolverTargetsTable();
  renderSolverResults(lastSolveResult);
  renderRecommendationStatus(recommendationStatus, lastRecommendation, t, (value) => formatNumber(value, nutrientFormatter));
}

return {
  activate,
  applyConfig,
  applyNutrientSolution,
  buildConfigPayload: buildCurrentSolverConfig,
  buildNutrientLimits,
  requireValidInputs,
  buildInventoryOptions: () => inventory.options(units.liters),
  buildFertilizerPrices: () => economics.prices(solverAllowedFertilizers),
  buildFertilizerStock: economics.stock,
  buildSolutionChemistry: chemistry.options,
  deactivate,
  get allowedFertilizers() { return [...solverAllowedFertilizers]; },
  get fixedGrams() { return { ...solverFixedGrams }; },
  get phAdjusterNames() { return [...solverAdjusters]; },
  get lastResult() { return lastSolveResult; },
  get canApplyResult() { return resultCanApply(); },
  get resultRecipe() {
    if (!lastSolveResult || !lastSolveRequest || !resultCanApply()) return null;
    return JSON.parse(JSON.stringify({
      liters: lastSolveRequest.liters,
      fertilizers: lastSolveResult.fertilizers,
      urea_as_nh4: lastSolveRequest.urea_as_nh4,
      ph_adjuster_names: lastSolveRequest.ph_adjuster_names || [],
      water_mg_l: lastSolveRequest.water_profile?.mg_per_l || {},
      ro_mg_per_l: lastSolveRequest.water_profile?.ro_mg_per_l,
      inventory_uncertainty: lastSolveRequest.inventory_uncertainty,
      solution_chemistry: lastSolveRequest.solution_chemistry,
      osmosis_percent: lastSolveRequest.water_profile?.osmosis_percent || 0,
      ...((lastSolveResult.delivery_plan?.settings || lastRecommendation?.delivery_plan?.settings) ? { stock_solution: lastSolveResult.delivery_plan?.settings || lastRecommendation.delivery_plan.settings } : {}),
    }));
  },
  get targets() { return { ...solverTargetValues }; },
  get ureaAsNh4() { return solverUreaToggle.checked; },
  get activeFixedAmountCount() { return activeSolverOverrideCount(); },
  missingFertilizers,
  mount,
  refreshDoseUnits() { renderSolverFixedTable(); if (lastSolveResult) renderSolverResults(lastSolveResult); },
  refreshLocalized,
  renderResults: renderSolverResults,
  resetTargets: resetSolverTargets,
  scheduleRecommendation,
  runSolve,
  invalidateRecommendation,
  scaleFixedAmounts,
  setAllowedContext,
  setAllowedFertilizers: updateSolverAllowedFertilizers,
  setFixedGrams: setSolverFixedGrams,
  setPhAdjusters: setSolverAdjusters,
  setFertilizers,
  setUreaAsNh4: setSolverUreaAsNh4,
  setTissueContext,
};
}
