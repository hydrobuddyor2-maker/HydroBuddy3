import {
  ION_NITROGEN_EXPANDED_KEY,
  ION_FORMATTER,
  NUTRIENT_FORMATTER,
  NUTRIENT_INTEGER_FORMATTER,
  NITROGEN_COLUMNS,
  SUMMARY_COLUMN_ORDER,
  SUMMARY_VIEW_KEY,
} from "./constants.js";
import { qs, qsa, syncSelectedOptionTitle } from "./dom.js";
import { formatNumber, parseAssayInput, sidebarRatioRows } from "./formatting.js";
import { createLatestRequestGate } from "../request_gate.js";
import { storageGet, storageSet } from "./storage.js";

export function createWaterController({ api, i18n, notifications, onChange }) {
  const waterTableBody = qs("#waterValuesTable tbody");
  const roWaterTableBody = qs("#roWaterValuesTable tbody");
  const useMeasuredRo = qs("#useMeasuredRo");
  const roAnalysisPanel = qs("#roAnalysisPanel");
  const waterSourceBreakdown = qs("#waterSourceBreakdown");
  const waterSourceRows = qs("tbody", waterSourceBreakdown);
  const waterProfileSelect = qs("#waterProfileSelect");
  const waterProfileNameInput = qs("#waterProfileName");
  const loadWaterProfileButton = qs("#loadWaterProfile");
  const saveWaterProfileButton = qs("#saveWaterProfile");
  const resetWaterProfileButton = qs("#resetWaterProfile");
  const osmosisPercentInput = qs("#osmosisPercent");
  const osmosisError = qs("#osmosisPercentError");
  const waterUnitToggle = qs("#waterUnitToggle");
  const waterSummaryTable = qs("#waterSummaryTable");
  const oxideSummaryTable = qs("#oxideSummaryTable");
  const ionSummaryTable = qs("#ionSummaryTable");
  const waterSummaryBadge = qs("#waterSummaryBadge");
  const oxideSummaryBadge = qs("#oxideSummaryBadge");
  const ionSummaryBadge = qs("#ionSummaryBadge");
  const summaryViewToggle = qs("#summaryViewToggle");
  const summaryPanels = qsa(".summary-panel[data-summary-panel]");
  const ionMeqList = qs("#ionMeqList");
  const ionBalanceList = qs("#ionBalanceList");
  const npkAllPctValue = qs("#npkAllPct");
  const npkPNormValue = qs("#npkPNorm");
  const npkNpkPctValue = qs("#npkNpkPct");
  const caMgRatioValue = qs("#caMgRatio");
  const ionRatioList = qs("#ionRatioList");
  const ec18Value = qs("#ec18Value");
  const ec25Value = qs("#ec25Value");
  const ecWater18Value = qs("#ecWater18Value");
  const ecWater25Value = qs("#ecWater25Value");
  const nutrientFormatter = NUTRIENT_FORMATTER;
  const nutrientIntegerFormatter = NUTRIENT_INTEGER_FORMATTER;
  const ionFormatter = ION_FORMATTER;
  const summaryColumnOrder = SUMMARY_COLUMN_ORDER;
  const nutrientIntegerKeys = new Set(["N_total", "P", "K", "Ca", "Mg", "S"]);
  const nutrientTraceKeys = new Set(["Fe", "Mn", "Cu", "Zn", "B", "Mo", "Si"]);
  const oxideIntegerKeys = new Set(["N_total", "P2O5", "K2O", "CaO", "MgO", "SO4"]);
  const oxideTraceKeys = new Set(["Fe", "Mn", "Cu", "Zn", "B", "Mo", "SiO2"]);
  const waterHelperKeys = new Set(["S", "CaCO3", "KH"]);
  const waterFieldDefinitions = [
    ["NH4", "waterField.NH4", "Ammonium as NH4"], ["NO3", "waterField.NO3", "Nitrate as NO3"],
    ["PO4", "waterField.PO4", "Phosphate as PO4"], ["P", "waterField.P", "Phosphorus as P"],
    ["K", "waterField.K", "Potassium as K"], ["Ca", "waterField.Ca", "Calcium as Ca"],
    ["Mg", "waterField.Mg", "Magnesium as Mg"], ["Na", "waterField.Na", "Sodium as Na"],
    ["SO4", "waterField.SO4", "Sulfate as SO4"], ["S", "waterField.S", "Sulfur as S"],
    ["Fe", "waterField.Fe", "Iron as Fe"], ["Mn", "waterField.Mn", "Manganese as Mn"],
    ["Cu", "waterField.Cu", "Copper as Cu"], ["Zn", "waterField.Zn", "Zinc as Zn"],
    ["B", "waterField.B", "Boron as B"], ["Mo", "waterField.Mo", "Molybdenum as Mo"],
    ["Cl", "waterField.Cl", "Chloride as Cl"], ["HCO3", "waterField.HCO3", "Bicarbonate (as HCO3)"],
    ["CO3", "waterField.CO3", "Carbonate as CO3"], ["CaCO3", "waterField.CaCO3", "Carbonate hardness (as CaCO3)"],
    ["KH", "waterField.KH", "Carbonate hardness as °KH"], ["SiO2", "waterField.SiO2", "Silicon as SiO2"],
  ].map(([key, labelKey, label]) => ({ key, labelKey, label }));
  const waterValues = {};
  const waterProfileRequests = createLatestRequestGate();
  let molarMasses = {};
  let waterProfiles = [];
  let roValues = {};
  let waterUnit = "mg_l";
  let summaryView = storageGet(SUMMARY_VIEW_KEY, "ion");
  let ionNitrogenExpanded = storageGet(ION_NITROGEN_EXPANDED_KEY, false);
  let mounted = false;

  const t = (key, params) => i18n.t(key, params);
  const scheduleRecalculate = () => onChange();
  function readOsmosisPercent() {
    const value = parseAssayInput(osmosisPercentInput.value);
    return Number.isFinite(value) && value >= 0 && value <= 100 ? value : null;
  }

  function showOsmosisValidity() {
    const invalid = readOsmosisPercent() === null;
    osmosisPercentInput.setAttribute("aria-invalid", String(invalid));
    osmosisError.hidden = !invalid;
  }

  function requireOsmosisPercent() {
    const value = readOsmosisPercent();
    if (value === null) throw new Error(t("water.invalidOsmosisPercent"));
    return value;
  }

  function setOsmosisPercent(value) {
    osmosisPercentInput.value = value ?? "0";
    showOsmosisValidity();
  }

  const getMolarMass = (key) => Number.isFinite(molarMasses[key]) ? molarMasses[key] : null;
  const convertWaterUnitValue = (key, value, convert) => {
    if (!Number.isFinite(value) || key === "KH") return Number.isFinite(value) ? value : 0;
    const mass = getMolarMass(key);
    return mass ? convert(value, mass) : value;
  };
  const mgToMol = (key, value) => convertWaterUnitValue(key, value, (amount, mass) => amount / mass);
  const molToMg = (key, value) => convertWaterUnitValue(key, value, (amount, mass) => amount * mass);
  const unitLabelForKey = (key) => key === "KH" ? "°dKH" : waterUnit === "mol_l" ? "mmol/L" : "mg/L";

function applyWaterHelpers(values) {
  const updatedKeys = new Set();
  if (!values || typeof values !== "object") {
    return updatedKeys;
  }

  const mm = (key) => getMolarMass(key) || null;
  const hco3FromCaco3 = (mgPerL) => {
    const mmCaco3 = mm("CaCO3");
    const mmHco3 = mm("HCO3");
    return Number.isFinite(mgPerL) && mgPerL && mmCaco3 && mmHco3 ? (mgPerL * mmHco3) / (mmCaco3 / 2) : 0;
  };
  const hco3FromKh = (dkh) => (dkh ? hco3FromCaco3(dkh * 17.848) : 0);
  const so4FromS = (mgPerL) => {
    const mmSo4 = mm("SO4");
    const mmS = mm("S");
    return Number.isFinite(mgPerL) && mgPerL && mmSo4 && mmS ? (mgPerL * mmSo4) / mmS : 0;
  };

  const helperHco3 = hco3FromCaco3(values.CaCO3) + hco3FromKh(values.KH);
  if (helperHco3 > 0) {
    values.HCO3 = helperHco3;
    delete values.CaCO3;
    delete values.KH;
    updatedKeys.add("HCO3");
    updatedKeys.add("CaCO3");
    updatedKeys.add("KH");
  }

  const so4Value = so4FromS(values.S || 0);
  if (Number.isFinite(values.S) && !Object.prototype.hasOwnProperty.call(values, "SO4")) {
    values.SO4 = so4Value;
    delete values.S;
    updatedKeys.add("SO4");
    updatedKeys.add("S");
  }

  return updatedKeys;
}

function handleWaterValueInput(key, rawValue, isRo) {
  waterProfileRequests.invalidate();
  const values = isRo ? roValues : waterValues;
  const token = String(rawValue ?? "").trim();
  const parsed = parseAssayInput(token);
  const toCanonical = (value) => waterUnit === "mol_l" ? molToMg(key, value) : value;
  const limit = token.startsWith("<") ? parseAssayInput(token.slice(1)) : null;
  if (!token) delete values[key];
  else if (Number.isFinite(parsed) && parsed >= 0) values[key] = toCanonical(parsed);
  else if (Number.isFinite(limit) && limit > 0) values[key] = "<" + toCanonical(limit);
  else values[key] = token;
  if (!isRo) {
    const updatedKeys = applyWaterHelpers(values);
    updatedKeys.forEach((updatedKey) => {
      if (updatedKey !== key) updateWaterInputValue(updatedKey, false);
    });
  }
  scheduleRecalculate();
}

function waterInputDisplay(key, rawValue) {
  if (Number.isFinite(rawValue)) {
    const value = waterUnit === "mol_l" ? mgToMol(key, rawValue) : rawValue;
    return String(value);
  }
  if (typeof rawValue === "string" && rawValue.startsWith("<") && waterUnit === "mol_l") {
    const limit = parseAssayInput(rawValue.slice(1));
    if (Number.isFinite(limit) && limit > 0) return "<" + mgToMol(key, limit);
  }
  return rawValue === null ? "unknown" : (rawValue ?? "");
}

function renderWaterSourceTable(body, values, isRo) {
  body.innerHTML = "";
  waterFieldDefinitions.forEach((field) => {
    const row = document.createElement("tr");
    const labelCell = document.createElement("td");
    labelCell.textContent = t(field.labelKey);
    const valueCell = document.createElement("td");
    const input = document.createElement("input");
    input.type = "text";
    input.inputMode = "text";
    input.min = "0";
    input.step = waterUnit === "mol_l" && field.key !== "KH" ? "0.001" : "0.01";
    input.value = waterInputDisplay(field.key, values[field.key]);
    input.placeholder = t("water.analysisPlaceholder");
    input.setAttribute("aria-label", labelCell.textContent);
    if (isRo) input.dataset.roWaterKey = field.key;
    else input.dataset.waterKey = field.key;
    if (!isRo && waterHelperKeys.has(field.key)) input.classList.add("is-helper");
    input.addEventListener("input", () => {
      handleWaterValueInput(field.key, input.value, isRo);
    });
    input.addEventListener("change", () => {
      updateWaterInputValue(field.key, isRo);
    });
    input.addEventListener("keydown", (event) => {
      if (event.key !== "Enter") return;
      event.preventDefault();
      updateWaterInputValue(field.key, isRo);
    });
    valueCell.appendChild(input);

    const unitCell = document.createElement("td");
    unitCell.textContent = unitLabelForKey(field.key);
    row.append(labelCell, valueCell, unitCell);
    body.appendChild(row);
  });
}

function renderWaterTable() {
  renderWaterSourceTable(waterTableBody, waterValues, false);
  roAnalysisPanel.hidden = !useMeasuredRo.checked;
  renderWaterSourceTable(roWaterTableBody, roValues, true);
}

function updateWaterInputValue(key, isRo) {
  const input = isRo
    ? qs(`input[data-ro-water-key="${key}"]`, roWaterTableBody)
    : qs(`input[data-water-key="${key}"]`, waterTableBody);
  if (input) input.value = waterInputDisplay(key, (isRo ? roValues : waterValues)[key]);
}

function renderIonCompactList(container, entries) {
  container.innerHTML = "";
  const cations = [];
  const anions = [];

  entries.forEach(([key, value]) => {
    const numericValue = Number(value);
    if (!Number.isFinite(numericValue)) {
      return;
    }
    const item = { key, value: numericValue };
    if (numericValue >= 0) {
      cations.push(item);
    } else {
      anions.push(item);
    }
  });

  const maxCols = Math.max(cations.length, anions.length, 1);
  const table = document.createElement("table");
  table.classList.add("compact-ion-table");
  table.style.setProperty("--ion-cols", `${maxCols}`);

  const colgroup = document.createElement("colgroup");
  const labelCol = document.createElement("col");
  labelCol.classList.add("compact-ion-label-col");
  colgroup.appendChild(labelCol);
  for (let i = 0; i < maxCols; i += 1) {
    const col = document.createElement("col");
    col.classList.add("compact-ion-value-col");
    colgroup.appendChild(col);
  }
  table.appendChild(colgroup);

  const tbody = document.createElement("tbody");
  tbody.appendChild(buildIonRow(t("chem.cations"), cations, maxCols));
  tbody.appendChild(buildIonRow(t("chem.anions"), anions, maxCols));
  table.appendChild(tbody);
  container.appendChild(table);
}

function buildIonRow(label, items, maxCols) {
  const row = document.createElement("tr");

  const labelCell = document.createElement("th");
  labelCell.classList.add("compact-label");
  labelCell.textContent = label;
  row.appendChild(labelCell);

  for (let i = 0; i < maxCols; i += 1) {
    const cell = document.createElement("td");
    cell.classList.add("compact-ion-cell");
    const item = items[i];
    if (item) {
      cell.textContent = `${item.key} ${ionFormatter.format(Math.abs(item.value))}`;
    } else {
      cell.textContent = "";
    }
    row.appendChild(cell);
  }

  return row;
}

function renderIonBalanceCompact(container, entries) {
  container.innerHTML = "";
  const labelMap = {
    cations_meq_per_l: t("calculator.ionBalance.cations"),
    anions_meq_per_l: t("calculator.ionBalance.anions"),
    raw_cbe_percent_signed: t("calculator.ionBalance.cbeRaw"),
    din_38402_62_percent_signed: t("calculator.ionBalance.dinRaw"),
  };
  const unitMap = {
    cations_meq_per_l: "meq/L",
    anions_meq_per_l: "meq/L",
    raw_cbe_percent_signed: "%",
    din_38402_62_percent_signed: "%",
  };
  const rows = [
    ["cations_meq_per_l", "anions_meq_per_l"],
    ["raw_cbe_percent_signed", "din_38402_62_percent_signed"],
  ];
  const values = new Map(entries.map(([key, value]) => [key, value]));
  if (!values.has("raw_cbe_percent_signed") && values.has("error_percent_signed")) {
    values.set("raw_cbe_percent_signed", values.get("error_percent_signed"));
  }
  if (!values.has("din_38402_62_percent_signed")) {
    const rawCbe = Number(values.get("raw_cbe_percent_signed"));
    if (Number.isFinite(rawCbe)) {
      values.set("din_38402_62_percent_signed", rawCbe * 2.0);
    }
  }

  const table = document.createElement("table");
  table.classList.add("compact-ion-table", "compact-balance-table");
  table.style.setProperty("--ion-cols", "2");

  const colgroup = document.createElement("colgroup");
  const labelCol = document.createElement("col");
  labelCol.classList.add("compact-ion-label-col");
  colgroup.appendChild(labelCol);
  for (let i = 0; i < 2; i += 1) {
    const col = document.createElement("col");
    col.classList.add("compact-ion-value-col");
    colgroup.appendChild(col);
  }
  table.appendChild(colgroup);

  const tbody = document.createElement("tbody");
  rows.forEach((rowKeys) => {
    const row = document.createElement("tr");
    const unit = unitMap[rowKeys[0]];
    const labelCell = document.createElement("th");
    labelCell.classList.add("compact-label");
    labelCell.textContent = unit.toUpperCase();
    row.appendChild(labelCell);

    rowKeys.forEach((key) => {
      const cell = document.createElement("td");
      cell.classList.add("compact-ion-cell");
      const value = Number(values.get(key));
      cell.textContent = Number.isFinite(value)
        ? `${labelMap[key]} ${ionFormatter.format(value)} ${unitMap[key]}`
        : "";
      row.appendChild(cell);
    });
    tbody.appendChild(row);
  });
  table.appendChild(tbody);

  container.appendChild(table);
}

function buildSummaryColumns(extraColumns = []) {
  const columns = [];
  summaryColumnOrder.forEach((column) => {
    columns.push({ type: "base", column });
    if (column.element === "N_total" && extraColumns.length) {
      extraColumns.forEach((extra) => {
        columns.push({ type: "extra", column: extra });
      });
    }
  });
  return columns;
}

function buildSummaryColgroup(summaryColumns) {
  const colgroup = document.createElement("colgroup");
  const labelCol = document.createElement("col");
  labelCol.classList.add("col-row-label");
  colgroup.appendChild(labelCol);
  summaryColumns.forEach((columnGroup) => {
    const col = document.createElement("col");
    if (columnGroup.type === "extra") {
      const key = columnGroup.column.key;
      col.classList.add(`col-${normalizeColumnKey(key)}`, "ion-n-extra");
    } else {
      col.classList.add(`col-${normalizeColumnKey(columnGroup.column.oxide)}`);
    }
    colgroup.appendChild(col);
  });
  return colgroup;
}

function renderSummaryTable({
  table,
  headerLabels,
  rowLabel,
  rowLabelClass,
  valueMap,
  valueKey,
  formatter,
  extraColumns = [],
  extraFormatter,
}) {
  table.innerHTML = "";
  const summaryColumns = buildSummaryColumns(extraColumns);
  table.appendChild(buildSummaryColgroup(summaryColumns));

  const thead = document.createElement("thead");
  const headerRow = document.createElement("tr");
  const spacer = document.createElement("th");
  spacer.textContent = "";
  headerRow.appendChild(spacer);
  summaryColumns.forEach((columnGroup) => {
    const th = document.createElement("th");
    if (columnGroup.type === "extra") {
      const key = columnGroup.column.key;
      th.textContent = columnGroup.column.labelKey ? t(columnGroup.column.labelKey) : columnGroup.column.label;
      th.classList.add(`col-${normalizeColumnKey(key)}`, "ion-n-extra");
    } else {
      const column = columnGroup.column;
      const label = document.createElement("span");
      label.textContent = headerLabels(column);
      th.appendChild(label);
      th.classList.add(`col-${normalizeColumnKey(column.oxide)}`);
      if (column.element === "N_total" && extraColumns.length) {
        th.classList.add("has-expander");
        const toggleButton = document.createElement("button");
        toggleButton.type = "button";
        toggleButton.classList.add("column-expander");
        toggleButton.dataset.ionNToggle = "true";
        toggleButton.setAttribute("aria-label", t("aria.toggleNDetails"));
        toggleButton.setAttribute("aria-expanded", ionNitrogenExpanded ? "true" : "false");
        toggleButton.textContent = ionNitrogenExpanded ? "‹" : "›";
        th.appendChild(toggleButton);
      }
    }
    headerRow.appendChild(th);
  });
  thead.appendChild(headerRow);
  table.appendChild(thead);

  const tbody = document.createElement("tbody");
  const tr = document.createElement("tr");
  const labelCell = document.createElement("th");
  labelCell.textContent = rowLabel;
  labelCell.classList.add("row-label");
  if (rowLabelClass) {
    labelCell.classList.add(rowLabelClass);
  }
  labelCell.scope = "row";
  tr.appendChild(labelCell);

  summaryColumns.forEach((columnGroup) => {
    if (columnGroup.type === "extra") {
      const key = columnGroup.column.key;
      const rawValue = valueMap.get(key);
      const formatted = extraFormatter
        ? extraFormatter(key, Number(rawValue))
        : formatter({ element: key }, Number(rawValue));
      const extraCell = document.createElement("td");
      extraCell.textContent = formatted;
      extraCell.classList.add(`col-${normalizeColumnKey(key)}`, "ion-n-extra");
      tr.appendChild(extraCell);
      return;
    }
    const column = columnGroup.column;
    const rawValue = valueMap.get(valueKey(column));
    const td = document.createElement("td");
    const formatted = formatter(column, Number(rawValue));
    td.textContent = formatted;
    td.classList.add(`col-${normalizeColumnKey(column.oxide)}`);
    tr.appendChild(td);
  });
  tbody.appendChild(tr);
  table.appendChild(tbody);
}

function renderWaterSummaryTable(table, waterElements, status = {}) {
  const waterMap = new Map(Object.entries(waterElements || {}));
  Object.entries(status).forEach(([key, state]) => {
    if (state === "reported" || state === "assumed_zero_ro") {
      if (!waterMap.has(key)) waterMap.set(key, 0);
    } else if (!waterMap.get(key)) waterMap.delete(key);
  });
  if (waterSummaryBadge) {
    waterSummaryBadge.textContent = waterUnit === "mol_l" ? "mmol/L" : "mg/L";
  }
  renderSummaryTable({
    table,
    headerLabels: (column) => t(column.ionHeaderLabelKey || column.ionHeaderLabel),
    valueKey: (column) => column.element,
    rowLabel: t("water.rowWaterValues"),
    valueMap: waterMap,
    formatter: (column, value) => {
      const formatted = waterUnit === "mol_l" ? formatTraceValue(value) : formatNutrientValue(column.element, value);
      return status[column.element] === "partial" && Number.isFinite(value) ? `≥${formatted}` : formatted;
    },
  });
}

function renderOxideSummaryTable(table, oxides) {
  const oxideMap = new Map(Object.entries(oxides || {}));
  if (oxideSummaryBadge) {
    oxideSummaryBadge.textContent = t("unit.mgLoxide");
  }
  renderSummaryTable({
    table,
    headerLabels: (column) => t(column.oxideHeaderLabelKey || column.oxideHeaderLabel),
    valueKey: (column) => column.oxide,
    rowLabel: t("calculator.oxideForms"),
    valueMap: oxideMap,
    formatter: (column, value) => formatOxideValue(column.oxide, value),
  });
}

function renderIonSummaryTable(table, elements) {
  const elementMap = new Map(Object.entries(elements || {}));
  if (ionSummaryBadge) {
    ionSummaryBadge.textContent = "mg/L";
  }

  renderSummaryTable({
    table,
    headerLabels: (column) => t(column.ionHeaderLabelKey || column.ionHeaderLabel),
    valueKey: (column) => column.element,
    rowLabel: t("water.rowDissolvedIons"),
    rowLabelClass: "row-label--ion",
    valueMap: elementMap,
    formatter: (column, value) => formatNutrientValue(column.element, value),
    extraColumns: NITROGEN_COLUMNS,
    extraFormatter: (key, value) => formatNutrientValue(key, value),
  });
  table.classList.toggle("is-n-expanded", ionNitrogenExpanded);
  table.classList.toggle("is-n-collapsed", !ionNitrogenExpanded);
  const toggleButton = qs("[data-ion-n-toggle]", table);
  if (toggleButton) {
    toggleButton.addEventListener("click", () => {
      ionNitrogenExpanded = !ionNitrogenExpanded;
      storageSet(ION_NITROGEN_EXPANDED_KEY, ionNitrogenExpanded);
      table.classList.toggle("is-n-expanded", ionNitrogenExpanded);
      table.classList.toggle("is-n-collapsed", !ionNitrogenExpanded);
      toggleButton.textContent = ionNitrogenExpanded ? "‹" : "›";
      toggleButton.setAttribute("aria-expanded", ionNitrogenExpanded ? "true" : "false");
    });
  }
}

function setSummaryView(nextView) {
  const allowed = new Set(["water", "oxide", "ion"]);
  const view = allowed.has(nextView) ? nextView : "ion";
  summaryView = view;
  storageSet(SUMMARY_VIEW_KEY, view);

  if (summaryViewToggle) {
    qsa("button[data-summary-view]", summaryViewToggle).forEach((button) => {
      const isActive = button.dataset.summaryView === view;
      button.classList.toggle("is-active", isActive);
      button.setAttribute("aria-selected", isActive ? "true" : "false");
      button.tabIndex = isActive ? 0 : -1;
    });
  }

  summaryPanels.forEach((panel) => {
    const panelView = panel.dataset.summaryPanel;
    panel.hidden = panelView !== view;
  });

  if (summaryViewToggle) {
    const activePanel = qs(`.summary-panel[data-summary-panel="${view}"]`);
    const activeTitle = activePanel ? qs(".table-card-title", activePanel) : null;
    if (activeTitle && !activeTitle.contains(summaryViewToggle)) {
      activeTitle.prepend(summaryViewToggle);
    }
  }

  const summaryScroll = qs("#summaryScroll");
  if (summaryScroll) {
    summaryScroll.scrollLeft = 0;
  }
}

function normalizeColumnKey(key) {
  return key.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/(^-|-$)/g, "");
}

function formatTraceValue(value) {
  if (!Number.isFinite(value)) {
    return "-";
  }

  const absValue = Math.abs(value);
  let maxDecimals = 2;
  if (absValue < 0.01) {
    maxDecimals = 4;
  } else if (absValue < 1) {
    maxDecimals = 3;
  }

  const formatter = new Intl.NumberFormat("en-US", {
    minimumFractionDigits: 0,
    maximumFractionDigits: maxDecimals,
    useGrouping: false,
  });
  return formatter.format(value);
}

function formatNutrientValue(key, value) {
  if (!Number.isFinite(value)) {
    return "-";
  }

  if (nutrientIntegerKeys.has(key)) {
    return nutrientIntegerFormatter.format(value);
  }

  if (nutrientTraceKeys.has(key)) {
    return formatTraceValue(value);
  }

  return nutrientFormatter.format(value);
}

function formatOxideValue(key, value) {
  if (!Number.isFinite(value)) {
    return "-";
  }

  if (oxideIntegerKeys.has(key)) {
    return nutrientIntegerFormatter.format(value);
  }

  if (oxideTraceKeys.has(key)) {
    return formatTraceValue(value);
  }

  return nutrientFormatter.format(value);
}

function waterElementsForDisplay(elements) {
  if (waterUnit !== "mol_l") {
    return elements;
  }
  const converted = {};
  const mm = (key) => getMolarMass(key) || null;
  Object.entries(elements).forEach(([key, value]) => {
    let molKey = key;
    if (key === "N_total") {
      molKey = "N";
    }
    const molarMass = mm(molKey);
    converted[key] = molarMass ? value / molarMass : value;
  });
  return converted;
}

function renderEcPair(ecValues, el18, el25) {
  const ec18 = ecValues["18.0"];
  const ec25 = ecValues["25.0"];
  el18.textContent = Number.isFinite(ec18) ? formatNumber(ec18) : "-";
  el25.textContent = Number.isFinite(ec25) ? formatNumber(ec25) : "-";
}

function renderIonRatios(metrics) {
  const [[, calciumMagnesium], ...entries] = sidebarRatioRows(metrics);
  if (caMgRatioValue) caMgRatioValue.textContent = calciumMagnesium;
  if (!ionRatioList) return;
  ionRatioList.innerHTML = "";
  entries.forEach(([name, ratio, titleKey]) => {
    const item = document.createElement("div");
    item.className = "ion-ratio-pill";
    if (titleKey) {
      item.dataset.i18nTitle = titleKey;
      item.title = t(titleKey);
    }

    const label = document.createElement("span");
    label.textContent = name;
    const value = document.createElement("strong");
    value.textContent = ratio;

    item.append(label, value);
    ionRatioList.appendChild(item);
  });
}

function applyWaterProfile(profile) {
  waterProfileRequests.invalidate();
  const mg = profile.mg_per_l || {};
  setRoAnalysis(profile.ro_mg_per_l);
  const normalized = profile.normalized_mg_per_l || {};
  const aliases = { P: ["P", "PO4", "P2O5"], K: ["K", "K2O"], Ca: ["Ca", "CaO"], Mg: ["Mg", "MgO"], Na: ["Na", "Na2O"] };
  waterFieldDefinitions.forEach(({ key }) => {
    delete waterValues[key];
    if (Object.prototype.hasOwnProperty.call(mg, key)) waterValues[key] = mg[key];
  });
  // Canonicalize equivalent units using the core's existing normalization.
  // Omitted fields remain omitted; a measured zero is retained.
  Object.entries(aliases).forEach(([key, forms]) => {
    if (Number.isFinite(mg[key]) && forms.slice(1).every(form => !Object.prototype.hasOwnProperty.call(mg, form))) return;
    if (!forms.some((form) => Number.isFinite(mg[form]))) return;
    if (Number.isFinite(normalized[key]) || forms.every((form) => !Number.isFinite(mg[form]) || mg[form] === 0)) {
      waterValues[key] = normalized[key] ?? 0;
      if (key === "P") delete waterValues.PO4;
    } else if (key !== "P" && !Number.isFinite(mg[key]) && Number.isFinite(mg[forms[1]])) {
      const elementMass = getMolarMass(key);
      const oxideMass = getMolarMass(forms[1]);
      if (elementMass && oxideMass) waterValues[key] = mg[forms[1]] * elementMass * (["K", "Na"].includes(key) ? 2 : 1) / oxideMass;
    }
  });
  // The server has validated equivalent forms; keep one displayed basis.
  if (Number.isFinite(mg.S) && Number.isFinite(mg.SO4) && profile.normalized_mg_per_l) {
    waterValues.SO4 = normalized.SO4 ?? 0;
    delete waterValues.S;
  }
  applyWaterHelpers(waterValues);

  waterProfileNameInput.value = profile.name || "";
  setOsmosisPercent(profile.osmosis_percent);
  renderWaterTable();
  scheduleRecalculate();
}

function renderWaterProfileOptions() {
  const selected = waterProfileSelect.value;
  waterProfileSelect.innerHTML = "";
  const empty = document.createElement("option");
  empty.value = "";
  empty.textContent = t("common.selectEmpty");
  waterProfileSelect.appendChild(empty);

  waterProfiles.forEach((profile) => {
    const option = document.createElement("option");
    option.value = profile.filename;
    option.textContent = profile.name || profile.filename;
    waterProfileSelect.appendChild(option);
  });
  waterProfileSelect.value = selected;
  syncSelectedOptionTitle(waterProfileSelect);
}

  function setResources({ profiles = [], masses = {} } = {}) {
    waterProfiles = profiles;
    molarMasses = masses;
    renderWaterProfileOptions();
  }

  function setProfiles(profiles) {
    waterProfiles = profiles || [];
    renderWaterProfileOptions();
  }

  function getPayload() {
    return { ...waterValues };
  }

  function setRoAnalysis(analysis) {
    useMeasuredRo.checked = analysis != null;
    roValues = { ...analysis };
  }

  function getRoPayload() {
    return useMeasuredRo.checked ? { ...roValues } : null;
  }

  function getSnapshot() {
    return {
      water_profile_value: waterProfileSelect.value || "",
      osmosis_percent: requireOsmosisPercent(),
      water_unit: waterUnit,
      water_values: { ...waterValues },
      ...(!useMeasuredRo.checked ? {} : { ro_mg_per_l: getRoPayload() }),
    };
  }

  function restoreSnapshot(snapshot = {}) {
    waterProfileRequests.invalidate();
    setRoAnalysis(snapshot.ro_mg_per_l);
    waterUnit = snapshot.water_unit === "mol_l" ? "mol_l" : "mg_l";
    waterUnitToggle.checked = waterUnit === "mol_l";
    setOsmosisPercent(snapshot.osmosis_percent);
    waterProfileSelect.value = snapshot.water_profile_value || "";
    syncSelectedOptionTitle(waterProfileSelect);
    waterFieldDefinitions.forEach(({ key }) => {
      delete waterValues[key];
      if (Object.prototype.hasOwnProperty.call(snapshot.water_values || {}, key)) waterValues[key] = snapshot.water_values[key];
    });
    applyWaterHelpers(waterValues);
    renderWaterTable();
  }

  function renderSourceBreakdown(sources) {
    waterSourceRows.replaceChildren();
    waterSourceBreakdown.hidden = !sources?.well || !sources?.ro;
    if (waterSourceBreakdown.hidden) return;
    const sourceValue = (source, key) => {
      const status = source.data_status?.[key];
      if (status === "not_used") return t("solver.sourceNotUsed");
      const verified = source.verified_contribution_mg_per_l?.[key];
      if (Number.isFinite(verified)) {
        const amount = formatNumber(verified, nutrientFormatter, i18n.getLocale());
        return status === "assumed_zero_ro" ? `${amount} (${t("solver.assumedPureRo")})` : amount;
      }
      const reason = status === "trace" ? "solver.sourceTrace"
        : status === "below_detection_limit" ? "solver.sourceLod" : "solver.sourceUnknown";
      const known = source.known_contribution_mg_per_l?.[key];
      return known > 0 ? `≥${formatNumber(known, nutrientFormatter, i18n.getLocale())} (${t(reason)})` : t(reason);
    };
    const keys = new Set([...Object.keys(sources.well.data_status || {}), ...Object.keys(sources.ro.data_status || {})]);
    for (const key of keys) {
      const row = waterSourceRows.insertRow();
      row.dataset.waterContribution = key;
      for (const value of [key, sourceValue(sources.well, key), sourceValue(sources.ro, key)]) {
        row.insertCell().textContent = value;
      }
    }
  }

  function renderCalculation(data) {
    renderSourceBreakdown(data.contribution_balance?.water_sources);
    const oxides = data.oxides_mg_per_l || {};
    const elements = data.final_elements_verified_mg_per_l
      ? Object.fromEntries(Object.entries(data.final_elements_verified_mg_per_l).filter(([, value]) => value !== null))
      : (data.elements_mg_per_l || {});
    const metrics = data.npk_metrics || {};
    renderWaterSummaryTable(waterSummaryTable, waterElementsForDisplay(data.water_elements_mg_per_l || {}), data.water_data_status || {});
    // Oxide and EC totals are provisional when any water analyte is unknown.
    renderOxideSummaryTable(oxideSummaryTable, data.water_calculation_provisional ? {} : oxides);
    renderIonSummaryTable(ionSummaryTable, elements);
    renderIonCompactList(ionMeqList, Object.entries(data.ions_meq_per_l || {}));
    renderIonBalanceCompact(ionBalanceList, Object.entries(data.ion_balance || {}));
    npkAllPctValue.textContent = metrics.npk_all_pct || "-";
    npkPNormValue.textContent = metrics.npk_p_norm || "-";
    npkNpkPctValue.textContent = metrics.npk_npk_pct || "-";
    renderIonRatios(metrics);
    renderEcPair(data.water_calculation_provisional ? {} : (data.ec?.ec_mS_per_cm || {}), ec18Value, ec25Value);
    renderEcPair(data.water_calculation_provisional ? {} : (data.ec_water?.ec_mS_per_cm || {}), ecWater18Value, ecWater25Value);
  }

  function renderEmptyCalculation() {
    renderCalculation({});
  }

  async function loadSelectedProfile() {
    const filename = waterProfileSelect.value;
    if (!filename) {
      notifications.reportError(null, t("errors.waterProfileRequired"));
      return;
    }
    const version = waterProfileRequests.reserve();
    try {
      const profile = await api.fetchWaterProfileData(filename, t("errors.loadWaterProfile"));
      if (!waterProfileRequests.isCurrent(version) || waterProfileSelect.value !== filename) return;
      applyWaterProfile(profile);
      await api.persistPreferences({ last_water_profile: filename })
        .catch((error) => notifications.reportError(error, t("errors.saveFailed")));
    } catch (error) {
      if (waterProfileRequests.isCurrent(version) && waterProfileSelect.value === filename) {
        notifications.reportError(error, t("errors.loadWaterProfile"));
      }
    }
  }

  async function resetProfile() {
    const version = waterProfileRequests.reserve();
    try {
      const profile = await api.fetchWaterProfileData("default", t("errors.loadWaterProfile"));
      if (!waterProfileRequests.isCurrent(version)) return;
      waterProfileSelect.value = "default.yml";
      syncSelectedOptionTitle(waterProfileSelect);
      applyWaterProfile(profile);
      await api.persistPreferences({ last_water_profile: "default.yml" })
        .catch((error) => notifications.reportError(error, t("errors.saveFailed")));
    } catch (error) {
      if (waterProfileRequests.isCurrent(version)) notifications.reportError(error, t("errors.loadWaterProfile"));
    }
  }

  async function saveProfile() {
    const name = waterProfileNameInput.value.trim();
    if (!name) {
      notifications.reportError(null, t("errors.profileNameRequired"));
      return;
    }
    try {
      await api.saveWaterProfileData({
        name,
        source: "Horticalc UI",
        mg_per_l: getPayload(),
        ...(!useMeasuredRo.checked ? {} : { ro_mg_per_l: getRoPayload() }),
        osmosis_percent: requireOsmosisPercent(),
      }, t("errors.saveFailed"));
      setProfiles(await api.fetchWaterProfiles(t("errors.loadWaterProfiles")));
    } catch (error) {
      notifications.reportError(error, t("errors.saveFailed"));
    }
  }

  function mount() {
    if (mounted) return;
    mounted = true;
    loadWaterProfileButton.addEventListener("click", loadSelectedProfile);
    waterProfileSelect.addEventListener("change", () => {
      waterProfileRequests.invalidate();
      syncSelectedOptionTitle(waterProfileSelect);
    });
    resetWaterProfileButton.addEventListener("click", resetProfile);
    saveWaterProfileButton.addEventListener("click", saveProfile);
    osmosisPercentInput.addEventListener("input", () => {
      waterProfileRequests.invalidate();
      showOsmosisValidity();
      scheduleRecalculate();
    });
    osmosisPercentInput.addEventListener("change", () => {
      const percent = readOsmosisPercent();
      if (percent !== null) osmosisPercentInput.value = String(percent);
      showOsmosisValidity();
    });
    useMeasuredRo.addEventListener("change", () => {
      waterProfileRequests.invalidate();
      roAnalysisPanel.hidden = !useMeasuredRo.checked;
      scheduleRecalculate();
    });
    waterUnitToggle.addEventListener("change", (event) => {
      waterUnit = event.target.checked ? "mol_l" : "mg_l";
      renderWaterTable();
    });
    summaryViewToggle?.addEventListener("click", (event) => {
      const button = event.target.closest("button[data-summary-view]");
      if (button) setSummaryView(button.dataset.summaryView);
    });
    setSummaryView(summaryView);
  }

  function refreshLocalized() {
    renderWaterProfileOptions();
    renderWaterTable();
  }

  return {
    applyProfile: applyWaterProfile,
    buildWaterPayload: getPayload,
    buildRoPayload: getRoPayload,
    formatOxideValue,
    get osmosisPercent() { return readOsmosisPercent(); },
    get inputUnit() { return waterUnit; },
    requireOsmosisPercent,
    get selectedProfile() { return waterProfileSelect.value || ""; },
    getSnapshot,
    loadProfile: (filename) => api.fetchWaterProfileData(filename, t("errors.loadWaterProfile")),
    mount,
    refreshLocalized,
    renderCalculation,
    renderEmptyCalculation,
    renderTable: renderWaterTable,
    restoreSnapshot,
    setResources,
    setOsmosisPercent,
    setSelectedProfile(filename) {
      waterProfileSelect.value = filename || "";
      syncSelectedOptionTitle(waterProfileSelect);
    },
  };
}
