import {
  ION_FORMATTER,
  NUTRIENT_FORMATTER,
  NITROGEN_COLUMNS,
  SUMMARY_COLUMN_ORDER,
} from "./constants.js";
import {
  appendDoseInput,
  bindNonnegativeInput,
  createSearchableCombobox,
  createTable,
  qs,
  qsa,
  renderTableRows,
} from "./dom.js";
import { buildAlignedRows, buildDoseTable, formatNumber, sidebarRatioRows } from "./formatting.js";
import { applyScaledValues, bindScaleButtons } from "./scaling.js";
import { createLatestRequestGate } from "../request_gate.js";
import { catalogueStorageReferences } from "./browser_catalogue_storage.js";
import { createSolutionChemistryView } from "./solution_chemistry_view.js";
import { createInventoryControls } from "./inventory_controls.js";

export function createCalculatorController({
  api, i18n, notifications, units, water, getSolverResult, getSolverAllowed,
  getSolverUrea, onCalculation, onShowCalculator,
  getSolverRecipe, getStockSettings = () => null, onRecipeApplied = () => {},
  onResultStateChange = () => {},
  saveSnapshot = async () => {},
}) {
const fertilizerSelectTableWrap = qs("#fertilizerSelectTableWrap");
const calculatorTableWrap = qs("#calculatorTableWrap");
const calculateButton = qs("#calculateBtn");
const copyCalculatorResultsButton = qs("#copyCalculatorResults");
const addRowButton = qs("#addFertilizerRow");
const removeRowButton = qs("#removeFertilizerRow");
const calculatorScaleDownButton = qs("#calculatorScaleDown");
const calculatorScaleUpButton = qs("#calculatorScaleUp");
const calculatorScaleValue = qs("#calculatorScaleValue");
const t = (key, params) => i18n.t(key, params);
const nutrientFormatter = NUTRIENT_FORMATTER;
const ionFormatter = ION_FORMATTER;
const summaryColumnOrder = SUMMARY_COLUMN_ORDER;
const calculationRequests = createLatestRequestGate();
let fertilizerOptions = [];
let calculatorRows = [createCalculatorRow()];
let calculatorSelectedIndex = 0;
let calculatorScaleFactor = 1;
let lastCalculation = null;
let lastCalculationRequest = null;
let ureaAsNh4 = false;
let phAdjusters = new Set();

function selectedAdjusters() {
  const names = new Set(buildSelectedFertilizerEntries().map(({ name }) => name));
  return [...phAdjusters].filter((name) => names.has(name));
}
let calculatorResultCurrent = false;
let recalculateTimer;
let fertilizerSelectTable;
let calculatorTable;
let fertilizerComboboxes = [];
let mounted = false;
const chemistry = createSolutionChemistryView({
  panel: qs("#calculatorSolutionChemistry"), t, onChange: scheduleRecalculate,
  format: (value) => formatNumber(value, nutrientFormatter),
});
const inventory = createInventoryControls({
  t,
  format: (value) => formatNumber(value, nutrientFormatter),
  onChange: () => {
    clearTimeout(recalculateTimer);
    calculationRequests.invalidate();
    setCalculatorResultCurrent(false);
  },
});

const setCalculatorResultCurrent = (current) => {
  if (!current && lastCalculation) {
    lastCalculation = null;
    lastCalculationRequest = null;
    water.renderEmptyCalculation();
    onCalculation(null);
  }
  calculatorResultCurrent = Boolean(current && lastCalculation);
  notifications.setCalculatorResultCurrent(calculatorResultCurrent);
  inventory.render(calculatorResultCurrent ? lastCalculation.inventory_uncertainty : null);
  chemistry.render(calculatorResultCurrent ? lastCalculation.solution_chemistry : null);
  onResultStateChange(calculatorResultCurrent);
};

function createCalculatorRow(name = "", grams = 0) {
  const normalizedGrams = Math.max(0, Number(grams) || 0);
  return {
    name,
    grams: normalizedGrams,
    baseGrams: normalizedGrams,
  };
}

function updateCalculatorScaleDisplay() {
  if (calculatorScaleValue) {
    calculatorScaleValue.textContent = `${calculatorScaleFactor.toFixed(2)}x`;
  }
}

function applyCalculatorScaleFactor(nextFactor) {
  calculatorScaleFactor = applyScaledValues(
    calculatorRows,
    nextFactor,
    (row) => row.baseGrams,
    (row, value) => {
      row.grams = value;
    },
  );
  updateCalculatorScaleDisplay();
  renderCalculatorTable();
  scheduleRecalculate();
}

function applySolverResultToCalculator({ switchToCalculator = false } = {}) {
  const recipe = getSolverRecipe();
  if (!recipe) {
    notifications.reportError(null, t(getSolverResult() ? "solver.diagnostic.draft_only" : "solver.noResult"));
    return false;
  }
  applyRecipe(recipe);
  scheduleRecalculate();
  notifications.setSolverApplyStatus(t("status.appliedCalculator"));

  if (switchToCalculator) {
    onShowCalculator();
  }
  return true;
}

function appendCalculatorEc(lines, calculation, t) {
  const solutionEc = calculation?.water_calculation_provisional ? {} : calculation?.ec?.ec_mS_per_cm ?? {};
  const waterEc = calculation?.water_calculation_provisional ? {} : calculation?.ec_water?.ec_mS_per_cm ?? {};
  lines.push("");
  lines.push(t("live.ec"));
  lines.push(
    ...buildAlignedRows(null, [
      [`${t("live.solution")} 25°C`, formatNumber(solutionEc["25.0"])],
      [`${t("live.solution")} 18°C`, formatNumber(solutionEc["18.0"])],
      [`${t("live.water")} 25°C`, formatNumber(waterEc["25.0"])],
      [`${t("live.water")} 18°C`, formatNumber(waterEc["18.0"])],
    ], [1])
  );
}

function buildCalculatorClipboardText() {
  const fertilizers = buildSelectedFertilizerEntries();
  const lines = [t("calculator.clipboardTitle")];
  if (lastCalculation?.water_calculation_provisional) lines.push(t("solver.diagnostic.undetermined_missing_water"));
  lines.push(
    ...buildAlignedRows(null, [
      [
        t("solver.clipboardBatchVolume", { unit: units.getVolumeUnitDefinition().symbol }),
        units.formatVolumeValue(units.litersToDisplayVolume(units.liters)),
      ],
      [t("solver.clipboardOsmosis"), formatNumber(water.osmosisPercent)],
    ], [1])
  );
  lines.push("");
  lines.push(...buildDoseTable(fertilizers, { t, units }));

  const npkMetrics = lastCalculation?.npk_metrics || {};
  lines.push("");
  lines.push(t("solver.clipboardNpk"));
  lines.push(
    ...buildAlignedRows(null, [
      [t("live.npkTotal"), npkMetrics.npk_all_pct || "-"],
      [t("live.npkPNorm"), npkMetrics.npk_p_norm || "-"],
      [t("live.npkRatio"), npkMetrics.npk_npk_pct || "-"],
    ], [1])
  );

  appendCalculatorEc(lines, lastCalculation, t);

  const elementValues = lastCalculation?.final_elements_verified_mg_per_l || lastCalculation?.elements_mg_per_l || {};
  lines.push("");
  lines.push(t("solver.clipboardIons"));
  lines.push(
    ...buildAlignedRows(
      null,
      summaryColumnOrder.flatMap((column) => [
        [t(column.ionHeaderLabelKey || column.ionHeaderLabel),
          formatNumber(elementValues[column.element], nutrientFormatter)],
        ...(column.element === "N_total" ? NITROGEN_COLUMNS.map(({ key, labelKey }) => [
          `${t(labelKey)}-N`, formatNumber(elementValues[key], nutrientFormatter),
        ]) : []),
      ]),
      [1]
    )
  );

  const oxideValues = lastCalculation?.oxides_mg_per_l || {};
  lines.push("");
  lines.push(`${t("calculator.oxideForms")} (mg/L)`);
  lines.push(
    ...buildAlignedRows(
      null,
      summaryColumnOrder.map((column) => [
        t(column.oxideHeaderLabelKey || column.oxideHeaderLabel),
        water.formatOxideValue(column.oxide, oxideValues[column.oxide]),
      ]),
      [1]
    )
  );

  const ionValues = lastCalculation?.ions_meq_per_l || {};
  lines.push("");
  lines.push(`${t("calculator.ions")} (meq/L)`);
  lines.push(
    ...buildAlignedRows(
      null,
      Object.entries(ionValues)
        .filter(([, value]) => Number.isFinite(value))
        .map(([key, value]) => [key, formatNumber(value, ionFormatter)]),
      [1]
    )
  );

  const balance = lastCalculation?.ion_balance || {};
  const rawCbe = balance.raw_cbe_percent_signed ?? balance.error_percent_signed;
  const dinCbe = balance.din_38402_62_percent_signed ?? (Number.isFinite(rawCbe) ? rawCbe * 2 : null);
  lines.push("");
  lines.push(t("calculator.ionBalance"));
  lines.push(
    ...buildAlignedRows(
      [t("common.parameter"), t("common.value"), t("common.unit")],
      [
        [t("calculator.ionBalance.cations"), formatNumber(balance.cations_meq_per_l, ionFormatter), "meq/L"],
        [t("calculator.ionBalance.anions"), formatNumber(balance.anions_meq_per_l, ionFormatter), "meq/L"],
        [t("calculator.ionBalance.cbeRaw"), formatNumber(rawCbe, ionFormatter), "%"],
        [t("calculator.ionBalance.dinRaw"), formatNumber(dinCbe, ionFormatter), "%"],
      ],
      [1]
    )
  );

  lines.push("", t("live.ionRatios"), ...buildAlignedRows(
    null, sidebarRatioRows(npkMetrics).map(([label, value]) => [label, value]), [1],
  ));

  return lines.join("\n");
}

function destroyFertilizerComboboxes() {
  fertilizerComboboxes.forEach((combobox) => combobox.destroy());
  fertilizerComboboxes = [];
}

function syncSelectedCalculatorRows() {
  qsa("#fertilizerSelectTable tbody tr, #calculatorTable tbody tr").forEach((row) => {
    const selected = Number(row.dataset.calculatorIndex) === calculatorSelectedIndex;
    row.classList.toggle("is-selected", selected);
    row.setAttribute("aria-selected", selected ? "true" : "false");
  });
}

function setSelectedCalculatorRow(index) {
  calculatorSelectedIndex = Math.min(Math.max(0, index), calculatorRows.length - 1);
  syncSelectedCalculatorRows();
}

function prepareSelectableCalculatorRow(row, index) {
  row.dataset.calculatorIndex = String(index);
  row.addEventListener("pointerdown", () => setSelectedCalculatorRow(index));
  row.addEventListener("focusin", () => setSelectedCalculatorRow(index));
  const selected = index === calculatorSelectedIndex;
  row.classList.toggle("is-selected", selected);
  row.setAttribute("aria-selected", selected ? "true" : "false");
}

async function copyCalculatorResultsToClipboard() {
  if (!lastCalculation || !calculatorResultCurrent) {
    notifications.reportError(null, t("calculator.noResult"));
    return;
  }

  try {
    await notifications.copyText(buildCalculatorClipboardText());
    notifications.setCopyCalculatorStatus(t("status.copied"));
  } catch (error) {
    notifications.reportError(error, t("errors.copyFailed"));
    notifications.setCopyCalculatorStatus(t("status.copyFailed"));
  }
}

function renderSelectionTable() {
  destroyFertilizerComboboxes();
  renderTableRows(fertilizerSelectTable, calculatorRows.length, (i) => {
    const calculatorRow = calculatorRows[i];
    const row = document.createElement("tr");
    prepareSelectableCalculatorRow(row, i);

    const indexCell = document.createElement("td");
    indexCell.textContent = `${i + 1}`;

    const selectCell = document.createElement("td");
    const combobox = createSearchableCombobox({
      id: `fertilizer-select-${i}`,
      options: fertilizerOptions,
      locale: i18n.getLocale?.(),
      value: calculatorRow.name,
      onCommit: (value) => {
        if (calculatorRow.name === value) return;
        const previous = calculatorRow.name;
        calculatorRow.name = value;
        if (!calculatorRows.some((item) => item.name === previous)) phAdjusters.delete(previous);
        renderSelectionTable();
        renderCalculatorTable();
        scheduleRecalculate();
      },
      accessibleLabel: t("aria.searchFertilizerRow", { row: i + 1 }),
      emptyLabel: t("common.selectEmpty"),
      noResultsLabel: t("calculator.noFertilizersFound"),
      placeholder: t("calculator.fertilizerSearchPlaceholder"),
    });
    fertilizerComboboxes.push(combobox);
    selectCell.appendChild(combobox.element);

    const selectedOption = fertilizerOptions.find((option) => option.name === calculatorRow.name);

    const liquidCell = document.createElement("td");
    liquidCell.textContent = calculatorRow.name
      ? selectedOption?.liquid
        ? t("common.liquid")
        : t("common.solid")
      : "-";

    const weightCell = document.createElement("td");
    if (!selectedOption) {
      weightCell.textContent = "-";
    } else if (selectedOption.liquid) {
      weightCell.textContent = `${formatNumber(selectedOption.weight_factor, nutrientFormatter)} g/mL`;
    } else if (Number(selectedOption.weight_factor) !== 1) {
      weightCell.textContent = `${formatNumber(selectedOption.weight_factor, nutrientFormatter)}×`;
    } else {
      weightCell.textContent = "—";
    }

    row.append(indexCell, selectCell, liquidCell, weightCell);
    return row;
  });
}

function renderCalculatorTable() {
  renderTableRows(calculatorTable, calculatorRows.length, (i) => {
    const calculatorRow = calculatorRows[i];
    const row = document.createElement("tr");
    prepareSelectableCalculatorRow(row, i);
    if (calculatorRow.baseGrams === undefined) {
      const currentAmount = Math.max(0, Number(calculatorRow.grams) || 0);
      calculatorRow.baseGrams =
        calculatorScaleFactor > 0 ? currentAmount / calculatorScaleFactor : 0;
    }

    const indexCell = document.createElement("td");
    indexCell.textContent = `${i + 1}`;

    const nameCell = document.createElement("td");
    nameCell.textContent = calculatorRow.name || "-";
    nameCell.colSpan = 2;
    if (calculatorRow.name) {
      const role = document.createElement("button");
      role.type = "button";
      role.textContent = t("solver.phAdjuster");
      role.dataset.phAdjuster = calculatorRow.name;
      role.setAttribute("aria-pressed", String(phAdjusters.has(calculatorRow.name)));
      role.addEventListener("click", () => {
        if (phAdjusters.has(calculatorRow.name)) phAdjusters.delete(calculatorRow.name);
        else phAdjusters.add(calculatorRow.name);
        renderCalculatorTable();
        scheduleRecalculate();
      });
      nameCell.classList.add("ph-adjuster-cell");
      nameCell.append(role);
    }

    const amountCell = document.createElement("td");
    const input = document.createElement("input");
    input.type = "text";
    input.inputMode = "decimal";
    input.min = "0";
    input.step = "any";
    bindNonnegativeInput(input, {
      invalidText: calculatorRow.invalidDose,
      message: t("calculator.invalidDose"),
      parse: (value) => units.displayDoseToCanonical(value, calculatorRow.name),
      readDisplay: () => units.formatDoseInput(calculatorRow.grams, calculatorRow.name),
      onEdit(value, invalidText) {
        calculatorRow.invalidDose = invalidText;
        if (invalidText == null) {
          calculatorRow.grams = value ?? 0;
          calculatorRow.baseGrams = calculatorScaleFactor > 0 ? calculatorRow.grams / calculatorScaleFactor : 0;
        }
        scheduleRecalculate();
      },
    });
    appendDoseInput(amountCell, input, units.doseUnitDefinition(calculatorRow.name).symbol);

    row.append(indexCell, nameCell, amountCell);
    return row;
  });
}

function scheduleRecalculate() {
  const requestVersion = calculationRequests.reserve();
  setCalculatorResultCurrent(false);
  if (recalculateTimer) {
    clearTimeout(recalculateTimer);
  }
  if (water.osmosisPercent === null || !chemistry.valid() || hasInvalidDose()) return;
  recalculateTimer = setTimeout(async () => {
    try {
      await calculateAndRender(null, requestVersion);
    } catch (error) {
      notifications.reportError(error, t("errors.calculateFailed"));
    }
  }, 250);
}

function hasInvalidDose() {
  return calculatorRows.some(({ invalidDose }) => invalidDose != null);
}

function requireValidDoses() {
  if (hasInvalidDose()) throw new RangeError(t("calculator.invalidDose"));
}

function buildPayload() {
  requireValidDoses();
  const bounds = inventory.options(units.liters);
  const solutionChemistry = chemistry.options();
  return {
    ...(bounds ? { inventory_uncertainty: bounds } : {}),
    ...(solutionChemistry ? { solution_chemistry: solutionChemistry } : {}),
    liters: units.liters,
    fertilizers: buildSelectedFertilizerEntries(),
    ph_adjuster_names: selectedAdjusters(),
    water_mg_l: water.buildWaterPayload(),
    ro_mg_per_l: water.buildRoPayload?.() ?? undefined,
    osmosis_percent: water.requireOsmosisPercent(),
    urea_as_nh4: ureaAsNh4,
  };
}

async function calculateAndRender(payloadOverride = null, requestVersion = null) {
  const activeVersion = requestVersion ?? calculationRequests.reserve();
  if (!calculationRequests.isCurrent(activeVersion)) return null;
  setCalculatorResultCurrent(false);
  const payload = payloadOverride || buildPayload();
  const data = await api.calculate(payload, t("errors.calculateFailed")).catch((error) => {
    if (calculationRequests.isCurrent(activeVersion)) throw error;
    return null;
  });
  if (!calculationRequests.isCurrent(activeVersion)) return null;
  lastCalculationRequest = JSON.parse(JSON.stringify(payload));
  renderCalculation(data);
  return data;
}


function buildSelectedFertilizerEntries({ allowZeroGrams = false } = {}) {
  return calculatorRows
    .map((row) => ({
      name: row.name,
      grams: Number(row.grams) || 0,
    }))
    .filter((entry) => entry.name && (allowZeroGrams || entry.grams > 0));
}

function renderCalculation(data) {
  lastCalculation = data;
  water.renderCalculation(data);
  onCalculation(data);
  setCalculatorResultCurrent(true);
}

function applyRecipe(recipe, { applyLiters = true } = {}) {
  ureaAsNh4 = Boolean(recipe.urea_as_nh4);
  phAdjusters = new Set(recipe.ph_adjuster_names || []);
  inventory.restore(recipe.inventory_uncertainty);
  chemistry.restore(recipe.solution_chemistry);
  onRecipeApplied(recipe);
  if (applyLiters && recipe && recipe.liters !== undefined && recipe.liters !== null) {
    units.setLiters(recipe.liters, { scaleBatch: false, recalculate: false, invalidateSolver: false });
  }
  const fertilizers = Array.isArray(recipe.fertilizers) ? recipe.fertilizers : [];
  calculatorRows.length = 0;
  calculatorScaleFactor = 1.0;

  fertilizers.forEach((entry) => {
    const name = entry.name || "";
    const grams = Math.max(0, Number(entry.grams) || 0);
    calculatorRows.push(createCalculatorRow(name, grams));
  });

  if (!calculatorRows.length) {
    calculatorRows.push(createCalculatorRow());
  }
  calculatorSelectedIndex = 0;

  updateCalculatorScaleDisplay();
  renderSelectionTable();
  renderCalculatorTable();
}

function collectSelectedFertilizerNames() {
  const names = calculatorRows.map((row) => row.name).filter(Boolean);
  return Array.from(new Set(names));
}

function addFertilizerRow() {
  calculatorRows.push(createCalculatorRow());
  calculatorSelectedIndex = calculatorRows.length - 1;
  renderSelectionTable();
  renderCalculatorTable();
}

function removeFertilizerRow() {
  if (calculatorRows.length <= 1) {
    return;
  }

  const [removedRow] = calculatorRows.splice(calculatorSelectedIndex, 1);
  if (!calculatorRows.some((row) => row.name === removedRow.name)) phAdjusters.delete(removedRow.name);
  calculatorSelectedIndex = Math.min(calculatorSelectedIndex, calculatorRows.length - 1);
  renderSelectionTable();
  renderCalculatorTable();
  if (removedRow.name || removedRow.grams > 0 || removedRow.invalidDose != null) scheduleRecalculate();
}

function buildRecipePayloadFromSelection(name) {
  requireValidDoses();
  const fertilizers = buildSelectedFertilizerEntries();
  const payload = buildRecipePayload(name, fertilizers, ureaAsNh4);
  payload.ph_adjuster_names = selectedAdjusters();
  const bounds = inventory.options(units.liters);
  if (bounds) payload.inventory_uncertainty = bounds;
  const solutionChemistry = chemistry.options();
  if (solutionChemistry) payload.solution_chemistry = solutionChemistry;
  const stockSettings = getStockSettings();
  if (stockSettings) payload.stock_solution = stockSettings;
  return payload;
}

function buildRecipePayloadFromSolver(name) {
  const lastSolveResult = getSolverResult();
  const recipe = getSolverRecipe();
  if (!recipe || lastSolveResult?.nutrient_diagnostics?.feasibility?.application_status !== "verified_targets") {
    throw new Error(t("solver.diagnostic.draft_only"));
  }
  const fertilizers = Array.isArray(lastSolveResult?.fertilizers) ? lastSolveResult.fertilizers : [];
  return {
    ...buildRecipePayload(name, fertilizers, getSolverUrea()),
    ph_adjuster_names: recipe.ph_adjuster_names || [],
    ...(recipe.inventory_uncertainty ? { inventory_uncertainty: recipe.inventory_uncertainty } : {}),
    ...(recipe.solution_chemistry ? { solution_chemistry: recipe.solution_chemistry } : {}),
    ...(recipe.stock_solution ? { stock_solution: recipe.stock_solution } : {}),
  };
}

function buildRecipePayload(name, fertilizers, ureaAsNh4) {
  const payload = {
    name,
    liters: units.liters,
    fertilizers,
    fertilizers_allowed: getSolverAllowed(),
    urea_as_nh4: ureaAsNh4,
  };
  payload.water_mg_l = water.buildWaterPayload();
  const ro = water.buildRoPayload();
  if (ro != null) payload.ro_mg_per_l = ro;
  payload.osmosis_percent = water.requireOsmosisPercent();
  return payload;
}

function buildSolutionSnapshot() {
  requireValidDoses();
  const bounds = inventory.options(units.liters);
  const solutionChemistry = chemistry.options();
  const fertilizers = buildSelectedFertilizerEntries({ allowZeroGrams: true });
  return {
    ...water.getSnapshot(),
    ...(bounds ? { inventory_uncertainty: bounds } : {}),
    ...(solutionChemistry ? { solution_chemistry: solutionChemistry } : {}),
    liters: units.liters,
    fertilizers,
    ph_adjuster_names: selectedAdjusters(),
    urea_as_nh4: ureaAsNh4,
    stock_solution: getStockSettings(),
  };
}

function initializeTables() {
  destroyFertilizerComboboxes();
  const selectTable = createTable({
    id: "fertilizerSelectTable",
    className: "grid grid--form grid--fertilizer",
    colgroupClasses: ["col-index", "col-name", "col-liquid", "col-weight"],
    headerCells: [
      { label: "#" },
      { labelKey: "calculator.fertilizerDropdown", label: t("calculator.fertilizerDropdown") },
      { labelKey: "common.productType", label: t("common.productType") },
      { labelKey: "editor.densityFactor", label: t("editor.densityFactor") },
    ],
  });
  fertilizerSelectTableWrap.replaceChildren(selectTable.table);
  fertilizerSelectTable = selectTable.tbody;
  const calculator = createTable({
    id: "calculatorTable",
    className: "grid grid--form grid--fertilizer",
    colgroupClasses: ["col-index", "col-name", "col-form", "col-amount"],
    headerCells: [
      { label: "#" },
      { labelKey: "editor.fertilizerName", label: t("editor.fertilizerName"), colSpan: 2 },
      { labelKey: "common.amount", label: t("common.amount") },
    ],
  });
  calculatorTableWrap.replaceChildren(calculator.table);
  calculatorTable = calculator.tbody;
}

function scaleBatch(previousLiters, nextLiters) {
  const factor = nextLiters / previousLiters;
  calculatorRows.forEach((row) => {
    const scaled = (Number(row.grams) || 0) * factor;
    row.grams = scaled;
    row.baseGrams = calculatorScaleFactor > 0
      ? scaled / calculatorScaleFactor
      : scaled;
  });
  renderCalculatorTable();
}

function setFertilizers(fertilizers) {
  const previous = catalogueStorageReferences(fertilizerOptions);
  fertilizerOptions = fertilizers || [];
  const refs = catalogueStorageReferences(fertilizerOptions);
  const available = new Set(fertilizerOptions.map(({ name }) => name));
  const resolveName = (name) => refs.restored(previous.stable(name));
  phAdjusters = new Set([...phAdjusters].map(resolveName).filter((name) => available.has(name)));
  calculatorRows.forEach((row, index) => {
    row.name = resolveName(row.name);
    if (row.name && !available.has(row.name)) calculatorRows[index] = createCalculatorRow();
  });
  if (!calculatorRows.length) calculatorRows.push(createCalculatorRow());
  calculatorSelectedIndex = Math.min(calculatorSelectedIndex, calculatorRows.length - 1);
  units.setFertilizers(fertilizerOptions);
  if (fertilizerSelectTable) renderSelectionTable();
  if (calculatorTable) renderCalculatorTable();
}

function mount() {
  if (mounted) return;
  mounted = true;
  inventory.mount();
  initializeTables();
  addRowButton.addEventListener("click", addFertilizerRow);
  removeRowButton.addEventListener("click", removeFertilizerRow);
  calculateButton.addEventListener("click", async () => {
    try {
      clearTimeout(recalculateTimer);
      if (await calculateAndRender()) await saveSnapshot(buildSolutionSnapshot());
    } catch (error) {
      notifications.reportError(error, t("errors.calculateFailed"));
    }
  });
  copyCalculatorResultsButton?.addEventListener("click", copyCalculatorResultsToClipboard);
  bindScaleButtons(
    calculatorScaleDownButton,
    calculatorScaleUpButton,
    () => calculatorScaleFactor,
    applyCalculatorScaleFactor,
  );
  renderSelectionTable();
  renderCalculatorTable();
}

function refreshLocalized() {
  initializeTables();
  renderSelectionTable();
  renderCalculatorTable();
  if (lastCalculation) renderCalculation(lastCalculation);
  else water.renderEmptyCalculation();
}

return {
  applyRecipe,
  applySolverResult: applySolverResultToCalculator,
  buildRecipePayloadFromSelection,
  buildRecipePayloadFromSolver,
  buildSolutionSnapshot,
  calculateAndRender,
  collectSelectedFertilizerNames,
  get lastCalculation() { return lastCalculation; },
  get currentRequest() { return calculatorResultCurrent ? JSON.parse(JSON.stringify(lastCalculationRequest)) : null; },
  mount,
  refreshDoseUnits() { renderSelectionTable(); renderCalculatorTable(); },
  refreshLocalized,
  scaleBatch,
  scheduleRecalculate,
  setFertilizers,
};
}
