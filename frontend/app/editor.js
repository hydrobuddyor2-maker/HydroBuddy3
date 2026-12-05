import { createTable, fertilizerDisplayName, fertilizerMatchesQuery, qs, qsa } from "./dom.js";
import { normalizeDecimalInputElement, numericDraft, parseAssayInput } from "./formatting.js";

// Malformed user input is retained across redraws but rejected by the existing save validation.
export function editorNumberDraft(raw, divisor = 1) {
  const value = numericDraft(raw);
  return typeof value === "number" ? value / divisor : value;
}

export function editorNumberText(value, multiplier = 1) {
  if (typeof value === "string") return value;
  return Number.isFinite(value) ? String(value * multiplier) : "";
}

export function createEditorController({ api, i18n, notifications, isActive, onCatalogChange }) {
const fertilizerEditorTableWrap = qs("#fertilizerEditorTableWrap");
const fertEditorSearchInput = qs("#fertEditorSearch");
const fertEditorAddRowButton = qs("#fertEditorAddRow");
const fertEditorDeleteRowButton = qs("#fertEditorDeleteRow");
const fertEditorLoadButton = qs("#fertEditorLoad");
const fertEditorSaveButton = qs("#fertEditorSave");
const labelFamily = qs("#fertLabelFamily");
const labelTemplate = qs("#fertLabelTemplate");
const labelValues = qs("#fertLabelValues");
const labelLiquid = qs("#fertLabelLiquid");
const labelDensity = qs("#fertLabelDensity");
const labelName = qs("#fertLabelName");
const labelSource = qs("#fertLabelSource");
const labelSave = qs("#fertLabelSave");
let labelFamilies = [];
let labelTemplates = [];
let labelManualOnly = false;
const t = (key, params) => i18n.t(key, params);
let fertilizerEditorRows = [];
let fertilizerEditorSelectedIndex = 0;
let fertilizerEditorFilter = "";
let fertilizerEditorSearchTimer;
let fertilizerEditorTable;
let fertilizerEditorNameWidthPx = 288;
let fertilizerEditorCompKeys = [];
let fertilizerEditorSort = { key: "name", direction: "asc" };
let fertilizerEditorPreferredKeys = [];
let mounted = false;


function buildFertilizerCompKeys(fertilizers) {
  const keySet = new Set();
  const keyLookup = new Map();
  fertilizers.forEach((fert) => {
    Object.keys(fert.comp || {}).forEach((key) => {
      keySet.add(key);
      const normalized = key.trim().toUpperCase();
      if (!keyLookup.has(normalized)) {
        keyLookup.set(normalized, key);
      }
    });
  });
  const ordered = [];
  fertilizerEditorPreferredKeys.forEach((key) => {
    const normalized = key.trim().toUpperCase();
    const matchedKey = keyLookup.get(normalized);
    if (matchedKey && keySet.has(matchedKey)) {
      ordered.push(matchedKey);
      keySet.delete(matchedKey);
    } else if (!matchedKey) {
      ordered.push(key);
    }
  });
  ordered.push(...Array.from(keySet).sort((a, b) => a.localeCompare(b)));
  return ordered;
}

function setFertilizerEditorData(fertilizers) {
  fertilizerEditorRows = (fertilizers || []).map((fert) => ({
    name: fert.name || "",
    catalogueId: fert.catalogue_id || null,
    liquid: Boolean(fert.liquid),
    weight_factor: Number.isFinite(fert.weight_factor) ? fert.weight_factor : null,
    comp: { ...(fert.comp || {}) },
    familyId: fert.family_id || null,
    materialFamily: fert.material_family || null,
    chemicalCatalogueIdentity: fert.chemical_catalogue_identity || null,
    labelSource: fert.label_source || null,
    chemistryIdentityText: fert.chemistry_identity ? JSON.stringify(fert.chemistry_identity) : "",
    materialQuality: fert.material_quality || null,
    solubilityEvidence: fert.solubility_evidence || null,
    solver_max_dose_per_l: Number.isFinite(fert.solver_max_dose_per_l)
      ? fert.solver_max_dose_per_l
      : null,
  }));
  labelTemplates = (fertilizers || []).map((fert) => ({ ...fert, comp: { ...fert.comp } }));
  if (!labelFamilies.length) {
    labelFamilies = Array.from(new Map(labelTemplates.filter((fert) => fert.material_family)
      .map((fert) => [fert.material_family.id, fert.material_family])).values());
  }
  renderLabelFamilies();
  fertilizerEditorSelectedIndex = 0;
  fertilizerEditorCompKeys = buildFertilizerCompKeys(fertilizerEditorRows);
  if (isActive()) {
    renderFertilizerEditor();
  }
}

function focusEditorInput(rowIndex, field, compKey) {
  if (!fertilizerEditorTableWrap) {
    return;
  }
  let selector = `input[data-row-index="${rowIndex}"][data-field="${field}"]`;
  if (compKey) {
    selector += `[data-comp-key="${compKey}"]`;
  }
  const input = qs(selector, fertilizerEditorTableWrap);
  if (input) {
    input.focus();
  }
}

function setSelectedEditorRow(editorIndex) {
  fertilizerEditorSelectedIndex = editorIndex;
  if (!fertilizerEditorTable) {
    return;
  }
  const rows = Array.from(qsa("tr[data-editor-index]", fertilizerEditorTable));
  rows.forEach((row) => {
    row.classList.toggle("is-selected", Number(row.dataset.editorIndex) === editorIndex);
  });
}

function handleEditorEnterKey(event) {
  if (event.key !== "Enter") {
    return;
  }
  event.preventDefault();
  const input = event.target;
  const colIndex = Number(input.dataset.colIndex);
  const row = input.closest("tr");
  if (!row || Number.isNaN(colIndex)) {
    return;
  }
  const nextInRow = qs(`input[data-col-index="${colIndex + 1}"]`, row);
  if (nextInRow) {
    nextInRow.focus();
    return;
  }
  let nextRow = row.nextElementSibling;
  while (nextRow?.hidden) {
    nextRow = nextRow.nextElementSibling;
  }
  if (!nextRow) {
    return;
  }
  const nextRowInput = qs(`input[data-col-index="${colIndex}"]`, nextRow);
  if (nextRowInput) {
    nextRowInput.focus();
  }
}

function fertilizerEditorSortValue(row, key) {
  if (key.startsWith("comp:")) {
    const value = row.comp?.[key.slice(5)];
    return Number.isFinite(value) ? value : Number.NaN;
  }
  if (key === "weight_factor" || key === "solver_max_dose_per_l") {
    return Number.isFinite(row[key]) ? row[key] : Number.NaN;
  }
  if (key === "liquid") {
    return row.liquid ? 1 : 0;
  }
  return String(row[key] || "").trim();
}

function compareFertilizerEditorRows(left, right) {
  const { key, direction } = fertilizerEditorSort;
  const leftValue = fertilizerEditorSortValue(left.row, key);
  const rightValue = fertilizerEditorSortValue(right.row, key);
  const leftMissing = leftValue === "" || (typeof leftValue === "number" && !Number.isFinite(leftValue));
  const rightMissing = rightValue === "" || (typeof rightValue === "number" && !Number.isFinite(rightValue));
  if (leftMissing !== rightMissing) {
    return leftMissing ? 1 : -1;
  }
  let comparison = 0;
  if (typeof leftValue === "number" && typeof rightValue === "number") {
    comparison = leftValue - rightValue;
  } else {
    comparison = String(leftValue).localeCompare(String(rightValue), i18n.getLocale?.() || undefined, {
      numeric: true,
      sensitivity: "base",
    });
  }
  if (comparison === 0) {
    comparison = left.index - right.index;
  }
  return direction === "desc" ? -comparison : comparison;
}

function setFertilizerEditorSort(key) {
  fertilizerEditorSort = {
    key,
    direction: fertilizerEditorSort.key === key && fertilizerEditorSort.direction === "asc" ? "desc" : "asc",
  };
  renderFertilizerEditor();
}

function fertilizerEditorHeader(label, key, labelKey = null, title = "") {
  const active = fertilizerEditorSort.key === key;
  return {
    label: labelKey ? t(labelKey) : label,
    labelKey,
    title,
    onClick: () => setFertilizerEditorSort(key),
    sortDirection: active ? `${fertilizerEditorSort.direction}ending` : "none",
  };
}

function addFertilizerNameColumnResizer(table) {
  const header = table.querySelector("thead th:nth-child(2)");
  if (!header) {
    return;
  }
  const handle = document.createElement("span");
  handle.className = "column-resize-handle";
  handle.setAttribute("role", "separator");
  handle.setAttribute("aria-orientation", "vertical");
  handle.setAttribute("aria-label", t("editor.resizeNameColumn"));
  handle.addEventListener("pointerdown", (event) => {
    event.preventDefault();
    event.stopPropagation();
    const startX = event.clientX;
    const direction = document.documentElement.dir === "rtl" ? -1 : 1;
    const startWidth = header.getBoundingClientRect().width;
    const onPointerMove = (moveEvent) => {
      fertilizerEditorNameWidthPx = Math.min(640, Math.max(180, startWidth + direction * (moveEvent.clientX - startX)));
      table.style.setProperty("--fert-editor-name-width", `${fertilizerEditorNameWidthPx}px`);
    };
    const onPointerUp = () => {
      document.removeEventListener("pointermove", onPointerMove);
      document.removeEventListener("pointerup", onPointerUp);
    };
    document.addEventListener("pointermove", onPointerMove);
    document.addEventListener("pointerup", onPointerUp);
  });
  header.appendChild(handle);
}

function applyFertilizerEditorFilter() {
  if (!fertilizerEditorTable) {
    return;
  }
  const query = fertilizerEditorFilter.trim().toLowerCase();
  const rows = Array.from(qsa("tr[data-editor-index]", fertilizerEditorTable));
  let firstVisibleIndex = null;
  let selectedVisible = false;
  rows.forEach((row) => {
    const editorIndex = Number(row.dataset.editorIndex);
    const item = fertilizerEditorRows[editorIndex];
    const visible = fertilizerMatchesQuery({ name: item?.name, material_family: item?.materialFamily,
      chemical_catalogue_identity: item?.chemicalCatalogueIdentity }, query);
    row.hidden = !visible;
    if (visible && firstVisibleIndex === null) {
      firstVisibleIndex = editorIndex;
    }
    if (visible && editorIndex === fertilizerEditorSelectedIndex) {
      selectedVisible = true;
    }
  });
  if (!selectedVisible && firstVisibleIndex !== null) {
    setSelectedEditorRow(firstVisibleIndex);
  }
}

function materialIdentityControl(row) {
  const details = document.createElement("details");
  const summary = document.createElement("summary");
  const audit = row.materialQuality;
  summary.textContent = t("editor.chemistryIdentity") + (audit ? ": " + t(`material.quality.${audit.status}`) : "");
  details.append(summary);
  if (audit) {
    const report = document.createElement("pre");
    report.textContent = JSON.stringify({ ...audit, solubility_evidence: row.solubilityEvidence }, null, 2);
    report.style.whiteSpace = "pre-wrap";
    report.style.overflowWrap = "anywhere";
    details.append(report);
  }
  const label = document.createElement("label");
  label.textContent = t("editor.chemistryIdentityHelp");
  const input = document.createElement("textarea");
  input.rows = 3;
  input.value = row.chemistryIdentityText || "";
  input.placeholder = '{"identity_id":"idn-potassium-nitrate","source":"KNO3 reference"}';
  input.addEventListener("input", () => { row.chemistryIdentityText = input.value; });
  label.append(input);
  details.append(label);
  for (const doc of audit?.commercial_evidence?.documents || []) {
    const source = document.createElement("a");
    source.href = doc.source;
    source.target = "_blank";
    source.rel = "noopener";
    source.textContent = doc.grade;
    details.append(source);
    if (doc.assay_matches) {
      const choose = document.createElement("button");
      choose.type = "button";
      choose.textContent = doc.id;
      choose.addEventListener("click", () => {
        row.chemistryIdentityText = JSON.stringify({ product_document_id: doc.id, source: doc.source });
        input.value = row.chemistryIdentityText;
      });
      details.append(" ", choose);
    }
    details.append(document.createElement("div"));
  }
  const link = document.createElement("a");
  link.href = "/fertilizers/chemistry-identities";
  link.target = "_blank";
  link.rel = "noopener";
  link.textContent = t("editor.chemistryReferences");
  details.append(link);
  return details;
}

function renderFertilizerEditor() {
  if (!fertilizerEditorTableWrap || !isActive()) {
    return;
  }
  fertilizerEditorTableWrap.innerHTML = "";

  fertilizerEditorCompKeys = buildFertilizerCompKeys(fertilizerEditorRows);
  const sortedRows = fertilizerEditorRows
    .map((row, index) => ({ row, index }))
    .sort(compareFertilizerEditorRows);
  const indexDigitCount = String(Math.max(1, sortedRows.length)).length;
  const colgroupClasses = [
    "col-index",
    "col-name",
    "col-liquid",
    "col-weight",
    ...fertilizerEditorCompKeys.map(() => "col-nutrient"),
    "col-solver-max",
  ];
  const headerCells = [
    { label: "#" },
    fertilizerEditorHeader("Fertilizer name", "name", "editor.fertilizerName"),
    fertilizerEditorHeader("Liquid", "liquid", "common.liquid"),
    fertilizerEditorHeader("Density / factor", "weight_factor", "editor.densityFactor"),
    ...fertilizerEditorCompKeys.map((key) => fertilizerEditorHeader(key, `comp:${key}`)),
    fertilizerEditorHeader(
      "Solver max / L",
      "solver_max_dose_per_l",
      "editor.solverMaxDosePerL",
      t("editor.solverMaxDoseHint")
    ),
  ];
  const table = createTable({
    id: "fertilizerEditorTable",
    className: "grid grid--form grid--fertilizer grid--fertilizer-editor",
    colgroupClasses,
    headerCells,
  });
  fertilizerEditorTableWrap.appendChild(table.table);
  fertilizerEditorTable = table.table;
  fertilizerEditorTable.style.setProperty("--fert-editor-name-width", `${fertilizerEditorNameWidthPx}px`);
  addFertilizerNameColumnResizer(fertilizerEditorTable);
  fertilizerEditorTable.style.setProperty(
    "--fert-editor-index-width",
    `calc(${indexDigitCount}ch + (var(--space-2) * 2))`
  );

  sortedRows.forEach(({ row, index }, visibleIndex) => {
    const tr = document.createElement("tr");
    tr.dataset.editorIndex = index;
    tr.classList.toggle("is-selected", index === fertilizerEditorSelectedIndex);
    tr.addEventListener("click", () => setSelectedEditorRow(index));

    const indexCell = document.createElement("td");
    indexCell.textContent = String(visibleIndex + 1);
    tr.appendChild(indexCell);

    let colIndex = 0;
    const nameCell = document.createElement("td");
    const nameInput = document.createElement("input");
    nameInput.type = "text";
    nameInput.value = row.name;
    nameInput.dataset.rowIndex = index;
    nameInput.dataset.field = "name";
    nameInput.dataset.colIndex = colIndex;
    nameInput.addEventListener("input", (event) => {
      row.name = event.target.value;
    });
    nameInput.addEventListener("keydown", handleEditorEnterKey);
    nameCell.appendChild(nameInput);
    if (row.materialFamily) {
      const family = document.createElement("small");
      family.textContent = row.chemicalCatalogueIdentity
        ? fertilizerDisplayName({ name: row.name, chemical_catalogue_identity: row.chemicalCatalogueIdentity }, i18n.getLocale?.())
        : row.materialFamily.label_fa + " / " + row.materialFamily.label;
      nameCell.appendChild(family);
    }
    if (row.labelSource) {
      const source = document.createElement("small");
      source.textContent = row.labelSource;
      nameCell.appendChild(source);
    }
    nameCell.appendChild(materialIdentityControl(row));
    tr.appendChild(nameCell);
    colIndex += 1;

    const liquidCell = document.createElement("td");
    const liquidInput = document.createElement("input");
    liquidInput.type = "checkbox";
    liquidInput.checked = Boolean(row.liquid);
    liquidInput.dataset.rowIndex = index;
    liquidInput.dataset.field = "liquid";
    liquidInput.dataset.colIndex = colIndex;
    liquidInput.addEventListener("change", (event) => {
      row.liquid = event.target.checked;
    });
    liquidInput.addEventListener("keydown", handleEditorEnterKey);
    liquidCell.appendChild(liquidInput);
    tr.appendChild(liquidCell);
    colIndex += 1;

    const weightCell = document.createElement("td");
    const weightInput = document.createElement("input");
    weightInput.type = "text";
    weightInput.inputMode = "decimal";
    weightInput.value = editorNumberText(row.weight_factor);
    weightInput.dataset.rowIndex = index;
    weightInput.dataset.field = "weight_factor";
    weightInput.dataset.colIndex = colIndex;
    weightInput.addEventListener("input", (event) => {
      row.weight_factor = editorNumberDraft(event.target.value);
    });
    weightInput.addEventListener("change", () => {
      if (typeof row.weight_factor !== "string") normalizeDecimalInputElement(weightInput, row.weight_factor, "");
    });
    weightInput.addEventListener("keydown", handleEditorEnterKey);
    weightCell.appendChild(weightInput);
    tr.appendChild(weightCell);
    colIndex += 1;

    fertilizerEditorCompKeys.forEach((key) => {
      const cell = document.createElement("td");
      const input = document.createElement("input");
      input.type = "text";
      input.inputMode = "decimal";
      const value = row.comp?.[key];
      input.value = editorNumberText(value, 100);
      input.dataset.rowIndex = index;
      input.dataset.field = "comp";
      input.dataset.compKey = key;
      input.dataset.colIndex = colIndex;
      input.addEventListener("input", (event) => {
        const parsed = editorNumberDraft(event.target.value, 100);
        if (!row.comp) {
          row.comp = {};
        }
        if (parsed === null) {
          delete row.comp[key];
        } else {
          row.comp[key] = parsed;
        }
      });
      input.addEventListener("change", () => {
        const percentValue = Number.isFinite(row.comp?.[key]) ? row.comp[key] * 100 : null;
        if (typeof row.comp?.[key] !== "string") normalizeDecimalInputElement(input, percentValue, "");
      });
      input.addEventListener("keydown", handleEditorEnterKey);
      cell.appendChild(input);
      tr.appendChild(cell);
      colIndex += 1;
    });

    const solverMaxCell = document.createElement("td");
    const solverMaxInput = document.createElement("input");
    solverMaxInput.type = "text";
    solverMaxInput.inputMode = "decimal";
    solverMaxInput.value = editorNumberText(row.solver_max_dose_per_l);
    solverMaxInput.dataset.rowIndex = index;
    solverMaxInput.dataset.field = "solver_max_dose_per_l";
    solverMaxInput.dataset.colIndex = colIndex;
    solverMaxInput.title = t("editor.solverMaxDoseHint");
    solverMaxInput.addEventListener("input", (event) => {
      row.solver_max_dose_per_l = editorNumberDraft(event.target.value);
    });
    solverMaxInput.addEventListener("change", () => {
      if (typeof row.solver_max_dose_per_l !== "string") normalizeDecimalInputElement(solverMaxInput, row.solver_max_dose_per_l, "");
    });
    solverMaxInput.addEventListener("keydown", handleEditorEnterKey);
    solverMaxCell.appendChild(solverMaxInput);
    tr.appendChild(solverMaxCell);

    table.tbody.appendChild(tr);
  });
  applyFertilizerEditorFilter();
}

async function refreshFertilizerCatalog() {
  const refreshedFertilizers = await api.fetchFertilizers(t("errors.loadFertilizers"));
  setFertilizerEditorData(refreshedFertilizers);
  onCatalogChange(refreshedFertilizers);
}

async function saveFertilizerEditor(extra = null) {
  const payload = [];
  const seen = new Set();
  for (let index = 0; index < fertilizerEditorRows.length; index += 1) {
    const row = fertilizerEditorRows[index];
    const name = row.name.trim();
    if (!name) {
      notifications.reportError(null, t("editor.nameRequired"));
      focusEditorInput(index, "name");
      return;
    }
    if (seen.has(name)) {
      notifications.reportError(null, t("editor.uniqueNames"));
      focusEditorInput(index, "name");
      return;
    }
    seen.add(name);

    const weight = row.weight_factor ?? (row.liquid ? Number.NaN : 1);
    if (!Number.isFinite(weight) || weight <= 0 ||
        (row.solver_max_dose_per_l != null &&
          (!Number.isFinite(row.solver_max_dose_per_l) || row.solver_max_dose_per_l < 0))) {
      notifications.reportError(null, t("editor.labelInvalid"));
      return;
    }
    const comp = {};
    for (const [key, value] of Object.entries(row.comp || {})) {
      if (!Number.isFinite(value) || value < 0) {
        notifications.reportError(null, t("editor.labelInvalid"));
        focusEditorInput(index, "comp", key);
        return;
      }
      if (value > 0 || row.labelSource) comp[key] = value;
    }
    let chemistryIdentity = null;
    try {
      if (row.chemistryIdentityText?.trim()) chemistryIdentity = JSON.parse(row.chemistryIdentityText);
    } catch (error) {
      notifications.reportError(error, t("editor.chemistryIdentityInvalid"));
      return;
    }
    payload.push({
      name,
      catalogue_id: row.catalogueId || null,
      chemistry_identity: chemistryIdentity,
      family_id: row.familyId || null,
      label_source: row.labelSource || null,
      liquid: Boolean(row.liquid),
      weight_factor: weight,
      comp,
      solver_max_dose_per_l: Number.isFinite(row.solver_max_dose_per_l)
        ? row.solver_max_dose_per_l
        : null,
    });
  }
  if (extra) payload.push(extra);
  try {
    await api.putFertilizers(payload, t("errors.saveFailed"));
    await refreshFertilizerCatalog();
    return true;
  } catch (error) {
    notifications.reportError(error, t("errors.saveFailed"));
  }
}

async function reloadFertilizerEditor() {
  try {
    await refreshFertilizerCatalog();
  } catch (error) {
      notifications.reportError(error, t("errors.loadFertilizers"));
  }
}

const LABEL_FIELDS = [
  [["N_total", "Total N (optional check)"]],
  [["NO3", "NO3-N"], ["NH4", "NH4-N"], ["UREA", "Urea-N"]],
  [["P2O5", "P2O5"], ["P", "P"]],
  [["K2O", "K2O"], ["K", "K"]],
  [["CaO", "CaO"], ["Ca", "Ca"]],
  [["MgO", "MgO"], ["Mg", "Mg"]],
  [["Na2O", "Na2O"], ["Na", "Na"]],
  [["SO4", "SO4"], ["SO3", "SO3"], ["S", "S"]],
  [["SiO2", "SiO2"], ["Si", "Si"]],
  ...["Cl", "CO3", "HCO3", "Fe", "Mn", "Cu", "Zn", "B", "Mo"].map((key) => [[key, key]]),
];

function option(value, label) {
  const node = document.createElement("option");
  node.value = value;
  node.textContent = label;
  return node;
}

function renderLabelFamilies() {
  const previous = labelFamily.value;
  labelFamily.replaceChildren(option("", t("editor.labelChooseFamily")));
  labelFamilies.forEach((family) => {
    labelFamily.append(option(family.id, family.label_fa + " / " + family.label));
  });
  labelFamily.value = labelFamilies.some((family) => family.id === previous) ? previous : "";
  // Refresh after saving without wiping an in-progress bag analysis.
  const priorTemplate = labelTemplate.value;
  renderLabelTemplates(false);
  if (Array.from(labelTemplate.options).some((entry) => entry.value === priorTemplate)) {
    labelTemplate.value = priorTemplate;
  }
}

function renderLabelTemplates(reset = true) {
  const family = labelFamilies.find((entry) => entry.id === labelFamily.value);
  labelTemplate.replaceChildren(option("", t("editor.labelBlank")));
  labelTemplates.filter((fert) => fert.material_family?.id === family?.id).forEach((fert) => {
    const base = fert.name === family.base_template ? t("editor.labelBase") + ": " : "";
    labelTemplate.append(option(fert.name, base + fertilizerDisplayName(fert, i18n.getLocale?.())));
  });
  if (reset !== false) applyLabelTemplate();
  else if (!labelValues.childElementCount) buildLabelFields({});
}

function buildLabelFields(comp) {
  labelValues.replaceChildren();
  LABEL_FIELDS.flatMap((group) => group[0][0] === "NO3" ? group.map((entry) => [entry]) : [group])
    .forEach((group) => {
      const label = document.createElement("label");
      const select = document.createElement("select");
      group.forEach(([key, caption]) => {
        const total = key === "N_total";
        const entry = option(key, total ? t("editor.labelTotalNitrogen") : caption + " %");
        if (total) entry.dataset.i18n = "editor.labelTotalNitrogen";
        select.append(entry);
      });
      select.dataset.labelBasis = "";
      const input = document.createElement("input");
      input.type = "text";
      input.inputMode = "decimal";
      input.dataset.labelPercent = "";
      const value = comp[group[0][0]];
      input.value = Number.isFinite(value) ? String(Number((value * 100).toPrecision(12))) : "";
      select.addEventListener("change", () => { input.value = ""; });
      label.append(select, input);
      labelValues.append(label);
    });
}

function applyLabelTemplate() {
  const family = labelFamilies.find((entry) => entry.id === labelFamily.value);
  const template = labelTemplates.find((entry) => entry.name === labelTemplate.value);
  labelManualOnly = Boolean(family?.manual_only || template?.solver_max_dose_per_l === 0);
  labelLiquid.checked = Boolean(template?.liquid);
  labelDensity.disabled = !labelLiquid.checked;
  labelDensity.value = labelLiquid.checked ? "" : "1";
  buildLabelFields(template?.comp || {});
}

async function saveLabelProduct() {
  const name = labelName.value.trim();
  const source = labelSource.value.trim();
  if (!name || !source || !labelFamily.value || fertilizerEditorRows.some((row) =>
    row.name.trim().toLowerCase() === name.toLowerCase())) {
    notifications.reportError(null, t("editor.labelRequired"));
    return;
  }
  const percentages = {};
  for (const label of labelValues.children) {
    const input = label.querySelector("[data-label-percent]");
    if (!input.value.trim()) continue;
    const value = parseAssayInput(input.value);
    if (!Number.isFinite(value) || value < 0 || value > 100) {
      notifications.reportError(null, t("editor.labelInvalid"));
      return;
    }
    percentages[label.querySelector("[data-label-basis]").value] = value;
  }
  const density = labelLiquid.checked ? parseAssayInput(labelDensity.value) : 1;
  if (!Number.isFinite(density) || density <= 0) {
    notifications.reportError(null, t("editor.labelInvalid"));
    return;
  }
  labelSave.disabled = true;
  try {
    const saved = await saveFertilizerEditor({
      name, liquid: labelLiquid.checked, weight_factor: density, family_id: labelFamily.value,
      label_source: source, label_percent: percentages, chemistry_identity: null,
      solver_max_dose_per_l: labelManualOnly ? 0 : null,
    });
    if (saved) {
      labelName.value = "";
      labelSource.value = "";
      labelTemplate.value = "";
      applyLabelTemplate();
      fertilizerEditorFilter = name;
      fertEditorSearchInput.value = name;
      applyFertilizerEditorFilter();
    }
  } finally {
    labelSave.disabled = false;
  }
}

function addFertilizerEditorRow() {
  fertilizerEditorFilter = "";
  fertEditorSearchInput.value = "";
  if (fertilizerEditorSearchTimer) {
    clearTimeout(fertilizerEditorSearchTimer);
    fertilizerEditorSearchTimer = null;
  }
  fertilizerEditorRows.push({
    name: "",
    liquid: false,
    weight_factor: null,
    comp: {},
    solver_max_dose_per_l: null,
  });
  fertilizerEditorSelectedIndex = fertilizerEditorRows.length - 1;
  renderFertilizerEditor();
  focusEditorInput(fertilizerEditorSelectedIndex, "name");
}

function deleteFertilizerEditorRow() {
  if (!fertilizerEditorRows.length) {
    return;
  }
  fertilizerEditorRows.splice(fertilizerEditorSelectedIndex, 1);
  if (fertilizerEditorSelectedIndex >= fertilizerEditorRows.length) {
    fertilizerEditorSelectedIndex = Math.max(0, fertilizerEditorRows.length - 1);
  }
  renderFertilizerEditor();
}

function setData(fertilizers, preferredKeys = fertilizerEditorPreferredKeys) {
  fertilizerEditorPreferredKeys = preferredKeys || [];
  setFertilizerEditorData(fertilizers);
}

function mount() {
  if (mounted) return;
  mounted = true;
  fertEditorSearchInput.addEventListener("input", (event) => {
    fertilizerEditorFilter = event.target.value || "";
    if (fertilizerEditorSearchTimer) clearTimeout(fertilizerEditorSearchTimer);
    fertilizerEditorSearchTimer = window.setTimeout(() => {
      fertilizerEditorSearchTimer = null;
      applyFertilizerEditorFilter();
    }, 150);
  });
  fertEditorAddRowButton.addEventListener("click", addFertilizerEditorRow);
  fertEditorDeleteRowButton.addEventListener("click", deleteFertilizerEditorRow);
  fertEditorLoadButton.addEventListener("click", reloadFertilizerEditor);
  fertEditorSaveButton.addEventListener("click", () => saveFertilizerEditor());
  labelFamily.addEventListener("change", renderLabelTemplates);
  labelTemplate.addEventListener("change", applyLabelTemplate);
  labelLiquid.addEventListener("change", () => {
    labelDensity.disabled = !labelLiquid.checked;
    labelDensity.value = labelLiquid.checked ? "" : "1";
  });
  labelSave.addEventListener("click", saveLabelProduct);
  api.getJson("/fertilizers/families", t("errors.loadFertilizers")).then((families) => {
    labelFamilies = families;
    renderLabelFamilies();
  }).catch((error) => notifications.reportError(error, t("errors.loadFertilizers")));
}

function activate() {
  renderLabelFamilies();
  renderFertilizerEditor();
}

function deactivate() {
  fertilizerEditorTableWrap.replaceChildren();
  fertilizerEditorTable = null;
}

return {
  activate,
  deactivate,
  mount,
  refreshLocalized: activate,
  setData,
};
}
