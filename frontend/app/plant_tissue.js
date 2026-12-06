import { createFarmerReportActions } from "./farmer_report.js";
import { parseAssayInput } from "./formatting.js";

const macro = ["N", "P", "K", "Mg", "Ca", "S", "Si"];
const trace = ["Fe", "Mn", "Zn", "B", "Cu", "Mo", "Na", "Cl"];
const commercial = ["N_NO3", "N_NH4", "P", "K", "Mg", "Ca", "S", "Fe", "Mn", "Zn", "B", "Cu", "Si", "Mo", "Na", "Cl"];
const storageKey = "horticalc.tissue.profiles.v1";
const diagnosisStorageKey = "horticalc.tissue.diagnoses.v1";

// Session-only opt-in: diagnosis supplies optimizer priorities; WUE supplies temporary, unapproved targets.
export function tissueNutritionContext(enabled, mode, result, input) {
  if (!enabled || !result || !input || !["tissue", "diagnosis"].includes(mode)) return null;
  if (mode === "tissue" && result.method !== "hydrobuddy-tissue-wue-dry-mass") return null;
  if (mode === "diagnosis" && (!Array.isArray(result.rows) || !result.reference_id)) return null;
  return JSON.parse(JSON.stringify({ mode, input, result }));
}

export function mountPlantTissue({ api, i18n, onNutritionContext = () => {} }) {
  const q = (id) => document.getElementById(id);
  const t = (key) => i18n.t("tissue." + key);
  const linkEnabled = q("tissueNutritionEnabled");
  const mode = q("tissueMode");
  const profile = q("tissueProfile");
  const name = q("tissueName");
  const table = q("tissueTable").querySelector("tbody");
  const inputs = new Map();
  const cells = new Map();
  let factory = [];
  let wueReferences = [];
  const wueSelect = q("tissueWueReference");
  let diagnosisRefs = [];
  const diagnosisSelect = q("tissueDiagnosisReference");
  let custom = [];
  let savedDiagnoses = [];
  let result = null;
  let comparisons = [];
  let generation = 0;
  let opened = false;
  let opening = false;
  let resultInput = null;
  const farmerReport = createFarmerReportActions({ prefix: "tissue", root: q("tissueDiagnosisReport"), i18n });
  function syncNutrition() {
    onNutritionContext(tissueNutritionContext(linkEnabled.checked, mode.value, result, resultInput));
  }
  linkEnabled.checked = false;
  linkEnabled.addEventListener("change", syncNutrition);

  function status(message) { q("tissueStatus").textContent = message; }
  function invalidate() {
    q("tissueDiagnosisSave").disabled = true;
    generation += 1;
    farmerReport.clear();
    result = null;
    resultInput = null;
    syncNutrition();
    cells.forEach((cell) => { cell.textContent = ""; });
    for (const id of ["tissueCompare", "tissueExport"]) q(id).disabled = true;
    q("tissueDiagnosisReport").replaceChildren();
    status("");
  }
  function activeKeys() { return mode.value === "commercial" ? commercial : [...macro, ...trace]; }
  function drawRows() {
    table.replaceChildren();
    inputs.clear();
    cells.clear();
    for (const key of activeKeys()) {
      const row = table.insertRow();
      const label = row.insertCell();
      label.textContent = key + (mode.value !== "commercial" && !macro.includes(key) ? " (mg/kg)" : " (%)");
      const input = document.createElement("input");
      input.inputMode = "decimal";
      input.dataset.tissueElement = key;
      input.setAttribute("aria-label", label.textContent);
      input.addEventListener("input", invalidate);
      row.insertCell().append(input);
      inputs.set(key, input);
      cells.set(key, row.insertCell());
    }
    invalidate();
  }
  function option(label, value) {
    const item = document.createElement("option");
    item.textContent = label;
    item.value = value;
    return item;
  }
  function options(selected = "") {
    profile.replaceChildren(option(t("manual"), ""));
    factory.forEach((item, index) => profile.add(option(item.name, "f:" + index)));
    custom.forEach((item, index) => profile.add(option(item.name, "u:" + index)));
    profile.value = selected;
    const editable = profile.value.startsWith("u:");
    q("tissueUpdate").disabled = !editable;
    q("tissueDelete").disabled = !editable;
  }
  function wueOptions(selected = "") {
    const kind = profile.value.split(":")[0];
    const index = Number(profile.value.split(":")[1]);
    const factoryProfile = kind === "f" ? factory[index] : null;
    const available = factoryProfile ? wueReferences.filter(ref => factoryProfile.wue_reference_ids?.includes(ref.id)) : wueReferences;
    wueSelect.replaceChildren(option(t("manual"), ""));
    for (const ref of available) {
      const value = ref.value_g_dry_per_l ?? ref.range_g_dry_per_l?.join("–");
      wueSelect.add(option(t(ref.crop) + " | " + value + " g/L", ref.id));
    }
    wueSelect.value = available.some(ref => ref.id === selected) ? selected : "";
    const ref = available.find(item => item.id === wueSelect.value);
    q("tissueWueContext").textContent = ref ? t(ref.context_key) : "";
  }
  wueSelect.addEventListener("change", () => {
    const ref = wueReferences.find(item => item.id === wueSelect.value);
    q("tissueWue").value = ref?.value_g_dry_per_l == null ? "" : String(ref.value_g_dry_per_l);
    wueOptions(wueSelect.value);
    invalidate();
  });
  function choose() {
    const [kind, index] = profile.value.split(":");
    const selected = kind === "f" ? factory[Number(index)] : custom[Number(index)];
    inputs.forEach((input, key) => {
      const value = selected?.composition?.[key];
      input.value = value == null || (kind === "f" && value === 0) ? "" : String(value);
    });
    name.value = selected?.name || "";
    q("tissueWue").value = selected?.wue == null ? "" : String(selected.wue);
    options(profile.value);
    wueOptions(selected?.wue_reference_id || "");
    invalidate();
  }
  function readNumber(id, optional = false) {
    const value = parseAssayInput(q(id).value);
    if ((value === null && !optional) || Number.isNaN(value)) throw new Error(t("invalid"));
    return value;
  }
  function assays() {
    return Object.fromEntries([...inputs].map(([key, input]) => {
      const value = parseAssayInput(input.value);
      if (Number.isNaN(value)) throw new Error(t("invalid"));
      return [key, value];
    }));
  }
  function requestData() {
    if (mode.value === "diagnosis") {
      const ref = diagnosisRefs.find((item) => item.id === diagnosisSelect.value);
      if (!ref) throw new Error(t("invalid"));
      return { composition: assays(), reference_id: ref.id, cultivar: q("tissueCultivar").value.trim() || null,
        crop: ref.crop, stage: ref.stage, organ: ref.organ, sample_basis: ref.sample_basis,
        sample_matches_reference: q("tissueSampleMatch").checked, possible_spray_contamination: q("tissueSprayed").checked };
    }
    if (mode.value === "tissue") {
      return { composition: assays(), wue_g_dry_per_l: readNumber("tissueWue") };
    }
    return {
      assay_percent: assays(),
      dose: readNumber("tissueDose"),
      volume_l: readNumber("tissueVolume") * Number(q("tissueVolumeUnit").value),
      dose_unit: q("tissueDoseUnit").value,
      assay_basis: q("tissueBasis").value,
      density_g_ml: readNumber("tissueDensity", true),
    };
  }
  function errorMessage(error) {
    status(t("invalid") + (typeof error?.detail === "string" ? ": " + error.detail : ""));
  }
  function formatDiagnosticNumber(value) {
    return Number.isFinite(value) ? new Intl.NumberFormat(i18n.getLocale(), { maximumFractionDigits: 6, useGrouping: false }).format(value) : "—";
  }
  function reportLine(root, value, tag = "p") {
    const node = document.createElement(tag);
    node.textContent = value;
    root.append(node);
  }
  function showBalance(root, label, balance) {
    reportLine(root, label, "h3");
    if (!balance.available) {
      reportLine(root, t(balance.reason));
      return;
    }
    if (balance.preliminary) reportLine(root, t("preliminary"));
    reportLine(root, Object.entries(balance.indices).map(([key, value]) => key + ": " + formatDiagnosticNumber(value)).join(" | "));
    reportLine(root, (label === "DRIS" ? "NBI: " : "CND D²: ") + formatDiagnosticNumber(balance.nbi ?? balance.distance_squared));
    reportLine(root, t("relativeRanking") + ": " + balance.ranking.join(" → "));
    reportLine(root, balance.source);
  }
  function renderDiagnosis(data) {
    const root = q("tissueDiagnosisReport");
    root.replaceChildren();
    reportLine(root, t("reportTitle"), "h3");
    reportLine(root, t("sampleContext"), "h4");
    const context = data.context || {};
    const selected = diagnosisRefs.find((ref) => ref.id === data.reference_id);
    reportLine(root, [selected?.label_en ? referenceLabel(selected) : [context.crop && t(context.crop), context.stage && t(context.stage), context.organ && t(context.organ)].filter(Boolean).join(" | "), data.sample_cultivar || context.cultivar, data.reference_id].filter(Boolean).join(" | "));
    if (resultInput.possible_spray_contamination) reportLine(root, t("sprayed"));
    reportLine(root, t("measuredResults"), "h4");
    for (const row of data.rows) {
      const range = row.rule ? " (" + formatDiagnosticNumber(row.rule[1]) + "–" + formatDiagnosticNumber(row.rule[2]) + ")" : "";
      const delta = Number.isFinite(row.deviation_percent) ? " | Δ " + formatDiagnosticNumber(row.deviation_percent) + "%" : "";
      const risk = row.toxicity_screen_basis === "provisional"
        ? " | " + t("provisionalToxicity") + " > " + formatDiagnosticNumber(row.toxicity_screen_threshold)
        : "";
      const exceedance = row.toxicity_screen_exceeded && Number.isFinite(row.toxicity_exceedance_percent)
        ? " | " + t("toxicityExceedance") + " " + formatDiagnosticNumber(row.toxicity_exceedance_percent) + "%"
        : "";
      cells.get(row.element).textContent = t(row.status) + range + delta + risk + exceedance;
      const limits = row.rule ? [
        row.rule[0] == null ? "" : t("deficient") + " < " + formatDiagnosticNumber(row.rule[0]),
        t("sufficient") + " " + formatDiagnosticNumber(row.rule[1]) + "–" + formatDiagnosticNumber(row.rule[2]),
        row.rule[3] == null ? "" : t("excess") + " > " + formatDiagnosticNumber(row.rule[3]),
        row.rule[4] == null ? (risk ? risk.slice(3) : t("toxicity") + ": —") : t("toxicity") + " > " + formatDiagnosticNumber(row.rule[4]),
      ].filter(Boolean).join(" | ") : "";
      reportLine(root, row.element + ": " + formatDiagnosticNumber(row.value) + " " + row.unit + " — " + t(row.status) + delta + (limits ? " | " + limits : "") + exceedance);
    }
    reportLine(root, t("priorityTitle"), "h3");
    const rows = new Map(data.rows.map((row) => [row.element, row]));
    for (const key of data.priorities) {
      const row = rows.get(key);
      reportLine(root, formatDiagnosticNumber(row.priority) + ". " + key + " — " + t(row.status) + " | Δ " + formatDiagnosticNumber(row.deviation) + " " + row.unit + " (" + formatDiagnosticNumber(row.deviation_percent) + "%) — " + t(row.action));
    }
    for (const row of data.rows.filter((item) => item.action === "resample")) {
      reportLine(root, row.element + " — " + t(row.action));
    }
    reportLine(root, t("noDoseInference"));
    showBalance(root, "DRIS", data.dris);
    showBalance(root, "CND", data.cnd);
    // Provenance is retained in the response and CSV; the farmer report stays concise.
    reportLine(root, t("fieldCaution"));
    farmerReport.ready();
  }
  function renderCalculationReport(data) {
    const root = q("tissueDiagnosisReport");
    root.replaceChildren();
    reportLine(root, t("reportTitle"), "h3");
    reportLine(root, mode.value === "tissue" ? t("scope") : t("commercial"));
    if (mode.value === "tissue") {
      reportLine(root, "WUE: " + formatDiagnosticNumber(resultInput.wue_g_dry_per_l) + " g/L");
      const ref = wueReferences.find(item => item.id === wueSelect.value);
      if (ref) reportLine(root, t(ref.context_key));
      reportLine(root, t("wueCaution"));
    }
    else reportLine(root, [formatDiagnosticNumber(resultInput.dose) + " " + resultInput.dose_unit, formatDiagnosticNumber(resultInput.volume_l) + " L", resultInput.assay_basis].join(" | "));
    reportLine(root, t("measuredResults") + " / mg/L", "h4");
    for (const [key, value] of Object.entries(data.targets_mg_per_l || {})) reportLine(root, key + ": " + formatDiagnosticNumber(value));
    reportLine(root, t("fieldCaution"));
    farmerReport.ready();
  }
  async function calculate() {
    if (!opened) return null;
    q("tissueDiagnosisSave").disabled = true;
    const version = ++generation;
    farmerReport.clear();
    result = null;
    resultInput = null;
    syncNutrition();
    cells.forEach((cell) => { cell.textContent = ""; });
    for (const id of ["tissueCompare", "tissueExport"]) q(id).disabled = true;
    try {
      const tissue = mode.value === "tissue";
      const endpoint = mode.value === "diagnosis" ? "/plant-tissue/diagnose" : tissue ? "/plant-tissue/calculate" : "/plant-tissue/commercial";
      const input = requestData();
      const data = await api.postJson(endpoint, input, t("invalid"));
      if (version !== generation) return null;
      result = data;
      resultInput = input;
      if (data.rows) {
        renderDiagnosis(data);
        q("tissueDiagnosisSave").disabled = false;
        syncNutrition();
        q("tissueExport").disabled = false;
        status(t("done"));
        return data;
      }
      cells.forEach((cell, key) => {
        const value = data.targets_mg_per_l[tissue && key === "N" ? "N_total" : key];
        cell.textContent = formatDiagnosticNumber(value);
      });
      renderCalculationReport(data);
      syncNutrition();
      q("tissueCompare").disabled = false;
      q("tissueExport").disabled = false;
      status(t("done"));
      return data;
    } catch (error) {
      if (version === generation) { invalidate(); errorMessage(error); }
      return null;
    }
  }
  function persist(next) {
    localStorage.setItem(storageKey, JSON.stringify(next));
    custom = next;
  }
  async function save(update) {
    try {
      const label = name.value.trim();
      if (!label || label.length > 160) throw new Error(t("invalid"));
      const input = requestData();
      const index = update && profile.value.startsWith("u:") ? Number(profile.value.slice(2)) : -1;
      if (factory.some((item) => item.name === label) || custom.some((item, i) => i !== index && item.name === label)) {
        status(t("duplicate")); return;
      }
      const version = generation;
      const data = await api.postJson("/plant-tissue/calculate", input, t("invalid"));
      if (version !== generation || data.method !== "hydrobuddy-tissue-wue-dry-mass") return;
      const next = [...custom];
      const entry = { name: label, composition: input.composition, wue: input.wue_g_dry_per_l, wue_reference_id: wueSelect.value || null };
      if (index >= 0) next[index] = entry; else next.push(entry);
      persist(next);
      options("u:" + (index < 0 ? next.length - 1 : index));
      status(t("saved"));
    } catch (error) { errorMessage(error); }
  }
  function reset() {
    linkEnabled.checked = false;
    q("tissueDiagnosisName").value = "";
    q("tissueCultivar").value = "";
    q("tissueSampleMatch").checked = false;
    q("tissueSprayed").checked = false;
    savedDiagnosisOptions();
    profile.value = "";
    name.value = "";
    for (const id of ["tissueWue", "tissueDose", "tissueDensity"]) q(id).value = "";
    q("tissueVolume").value = "1";
    q("tissueVolumeUnit").value = "1";
    q("tissueDoseUnit").value = "g";
    q("tissueBasis").value = "w/w";
    options();
    wueOptions();
    drawRows();
  }
  function changeMode() {
    q("tissueScope").hidden = mode.value !== "tissue";
    q("tissueProfilePanel").hidden = mode.value !== "tissue";
    q("tissueCommercialPanel").hidden = mode.value !== "commercial";
    q("tissueDiagnosisPanel").hidden = mode.value !== "diagnosis";
    q("tissueResultHeading").textContent = mode.value === "diagnosis" ? t("diagnosis") : "mg/L";
    q("tissueSampleMatch").checked = false;
    q("tissueSprayed").checked = false;
    reset();
  }
  function comparisonRows() {
    const root = q("tissueComparisons");
    root.replaceChildren();
    if (!comparisons.length) return;
    const grid = document.createElement("table");
    const head = grid.createTHead().insertRow();
    head.insertCell().textContent = "mg/L";
    comparisons.forEach((item) => { head.insertCell().textContent = item.name; });
    const body = grid.createTBody();
    for (const key of [...new Set(comparisons.flatMap((item) => Object.keys(item.targets)))]) {
      const row = body.insertRow();
      row.insertCell().textContent = key;
      comparisons.forEach((item) => { row.insertCell().textContent = formatDiagnosticNumber(item.targets[key]); });
    }
    root.append(grid);
  }
  function exportCsv() {
    if (!result) return;
    const rows = result.rows
      ? [["element", "value", "unit", "status", "deviation", "deviation_percent", "priority", "action", "DRIS", "CND", "source", "toxicity_screen_threshold", "toxicity_screen_basis", "toxicity_screen_exceeded", "toxicity_exceedance_percent"],
        ...result.rows.map((row) => [row.element, row.value, row.unit, row.status, row.deviation, row.deviation_percent, row.priority, row.action, result.dris.indices?.[row.element], result.cnd.indices?.[row.element], result.source, row.toxicity_screen_threshold, row.toxicity_screen_basis, row.toxicity_screen_exceeded, row.toxicity_exceedance_percent])]
      : [["element", "mg/L"], ...Object.entries(result.targets_mg_per_l)];
    const csvCell = (value) => {
      const raw = String(value ?? "");
      return /[",\r\n]/.test(raw) ? '"' + raw.replaceAll('"', '""') + '"' : raw;
    };
    const file = new Blob([rows.map((row) => row.map(csvCell).join(",")).join("\r\n")], { type: "text/csv;charset=utf-8" });
    const url = URL.createObjectURL(file);
    const link = document.createElement("a");
    link.href = url;
    link.download = "agrinest-nutrilab-plant-tissue.csv";
    link.click();
    window.setTimeout(() => URL.revokeObjectURL(url), 1000);
  }
  function savedDiagnosisOptions(selected = "") {
    const select = q("tissueSavedDiagnosis");
    select.replaceChildren(option(t("manual"), ""));
    savedDiagnoses.forEach((entry, index) => select.add(option(entry.name, String(index))));
    select.value = selected;
    const valid = select.value !== "";
    q("tissueDiagnosisLoad").disabled = !valid;
    q("tissueDiagnosisDelete").disabled = !valid;
  }
  function writeDiagnoses(next) {
    localStorage.setItem(diagnosisStorageKey, JSON.stringify(next));
    savedDiagnoses = next;
  }
  function saveDiagnosis() {
    try {
      if (mode.value !== "diagnosis" || !result?.rows || !resultInput) return;
      const label = q("tissueDiagnosisName").value.trim();
      if (!label || label.length > 160) throw new Error(t("invalid"));
      if (savedDiagnoses.some(entry => entry.name === label)) { status(t("duplicate")); return; }
      writeDiagnoses([...savedDiagnoses, { name: label, input: resultInput }]);
      savedDiagnosisOptions(String(savedDiagnoses.length - 1));
      status(t("saved"));
    } catch (error) { errorMessage(error); }
  }
  async function restoreDiagnosis() {
    try {
      const selected = q("tissueSavedDiagnosis").value;
      if (selected === "") return;
      const entry = savedDiagnoses[Number(selected)];
      const input = entry?.input;
      if (!input || !diagnosisRefs.some(ref => ref.id === input.reference_id)) throw new Error(t("invalid"));
      linkEnabled.checked = false;
      diagnosisSelect.value = input.reference_id;
      showReference();
      q("tissueDiagnosisName").value = entry.name;
      q("tissueCultivar").value = input.cultivar || "";
      q("tissueSampleMatch").checked = input.sample_matches_reference === true;
      q("tissueSprayed").checked = input.possible_spray_contamination === true;
      inputs.forEach((field, key) => { field.value = input.composition[key] == null ? "" : String(input.composition[key]); });
      await calculate();
    } catch (error) { invalidate(); errorMessage(error); }
  }
  q("tissueSavedDiagnosis").addEventListener("change", () => savedDiagnosisOptions(q("tissueSavedDiagnosis").value));
  q("tissueDiagnosisSave").addEventListener("click", saveDiagnosis);
  q("tissueDiagnosisLoad").addEventListener("click", restoreDiagnosis);
  q("tissueDiagnosisDelete").addEventListener("click", () => {
    const selected = q("tissueSavedDiagnosis").value;
    if (selected === "" || !window.confirm(t("deleteConfirm"))) return;
    try {
      writeDiagnoses(savedDiagnoses.filter((_, index) => index !== Number(selected)));
      savedDiagnosisOptions();
    } catch (error) { errorMessage(error); }
  });
  async function activate() {
    if (opened || opening) return;
    opening = true;
    try {
      const [bank, diagnoses] = await Promise.all([api.getJson("/plant-tissue/profiles", t("invalid")), api.getJson("/plant-tissue/diagnosis-references", t("invalid"))]);
      factory = bank.profiles;
      wueReferences = bank.wue_references || [];
      wueOptions();
      diagnosisRefs = diagnoses.references;
      diagnosisOptions();
      const saved = JSON.parse(localStorage.getItem(storageKey) || "[]");
      if (!Array.isArray(saved)) throw new Error(t("invalid"));
      custom = saved;
      const history = JSON.parse(localStorage.getItem(diagnosisStorageKey) || "[]");
      if (!Array.isArray(history)) throw new Error(t("invalid"));
      savedDiagnoses = history;
      savedDiagnosisOptions();
      options();
      drawRows();
      opened = true;
      q("tissueCalculate").disabled = false;
    } catch (error) { errorMessage(error); }
    finally { opening = false; }
  }
  function referenceLabel(ref) {
    const locale = i18n.getLocale();
    if (locale === "fa" && ref.label_fa) return ref.label_fa;
    if (locale === "en" && ref.label_en) return ref.label_en;
    return t(ref.label_key);
  }
  function showReference(clear = true) {
    const selected = diagnosisRefs.find((ref) => ref.id === diagnosisSelect.value);
    q("tissueReferenceScope").textContent = selected ? t(selected.scope_key) + " — " + selected.source : "";
    q("tissueContextDetails").textContent = selected ? (selected.label_en ? referenceLabel(selected) : [t(selected.crop), t(selected.stage), t(selected.organ)].join(" | ")) + " | " + (selected.cultivar || t("pooledCultivar")) : "";
    if (clear) { q("tissueSampleMatch").checked = false; invalidate(); }
  }
  function diagnosisOptions(clear = true) {
    const selected = diagnosisSelect.value;
    diagnosisSelect.replaceChildren(...diagnosisRefs.map((ref) => option(referenceLabel(ref), ref.id)));
    if (diagnosisRefs.some((ref) => ref.id === selected)) diagnosisSelect.value = selected;
    showReference(clear);
  }
  diagnosisSelect.addEventListener("change", () => showReference());
  q("tissueCultivar").addEventListener("input", invalidate);
  for (const id of ["tissueSampleMatch", "tissueSprayed"]) q(id).addEventListener("change", invalidate);
  profile.addEventListener("change", choose);
  mode.addEventListener("change", changeMode);
  q("tissueWue").addEventListener("input", () => {
    const ref = wueReferences.find(item => item.id === wueSelect.value);
    if (ref?.value_g_dry_per_l != null && parseAssayInput(q("tissueWue").value) !== ref.value_g_dry_per_l) wueOptions();
    invalidate();
  });
  for (const id of ["tissueDose", "tissueVolume", "tissueVolumeUnit", "tissueDoseUnit", "tissueBasis", "tissueDensity"]) q(id).addEventListener("input", invalidate);
  q("tissueCalculate").addEventListener("click", calculate);
  q("tissueSave").addEventListener("click", () => save(false));
  q("tissueUpdate").addEventListener("click", () => save(true));
  q("tissueDelete").addEventListener("click", () => {
    if (!profile.value.startsWith("u:") || !window.confirm(t("deleteConfirm"))) return;
    try {
      const index = Number(profile.value.slice(2));
      persist(custom.filter((_, i) => i !== index));
      reset();
    } catch (error) { errorMessage(error); }
  });
  q("tissueReset").addEventListener("click", reset);
  q("tissueCompare").addEventListener("click", () => {
    if (!result?.targets_mg_per_l) return;
    if (comparisons.length >= 12) { status(t("limit")); return; }
    comparisons.push({ name: mode.value === "tissue" ? name.value || t("manual") : t("commercialName"), targets: { ...result.targets_mg_per_l } });
    comparisonRows();
  });
  q("tissueClearCompare").addEventListener("click", () => { comparisons = []; comparisonRows(); });
  q("tissueExport").addEventListener("click", exportCsv);
  i18n.onLocaleChange(() => { savedDiagnosisOptions(q("tissueSavedDiagnosis").value); options(profile.value); wueOptions(wueSelect.value); diagnosisOptions(false); q("tissueResultHeading").textContent = mode.value === "diagnosis" ? t("diagnosis") : "mg/L"; if (result?.rows) renderDiagnosis(result); else if (result) { cells.forEach((cell, key) => { cell.textContent = formatDiagnosticNumber(result.targets_mg_per_l[mode.value === "tissue" && key === "N" ? "N_total" : key]); }); renderCalculationReport(result); } comparisonRows(); });
  syncNutrition();
  return { activate };
}
