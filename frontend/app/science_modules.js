import { createFarmerReportActions } from "./farmer_report.js";
import { soilNutritionContext } from "./science_context_view.js";
import { parseAssayInput } from "./formatting.js";
import { soilAdvice } from "../i18n/soil_advice.js";

import { mountClimateWorkspace } from "./climate_workspace.js";

export function mountScienceModules({ api, i18n, onNutritionContext = () => {} }) {
  const q = (id) => document.getElementById(id);
  const t = (key) => i18n.t("science." + key);
  const soilRows = new Map();
  let soilSchema;
  let soilReport;
  let soilRevision = 0;
  let opening = false;
  let soilInput = null;
  const sampleStorageKey = "horticalc.soil.samples.v1";
  let savedSamples = [];
  const farmerReport = createFarmerReportActions({ prefix: "soil", root: q("soilResult"), i18n });
  const linkEnabled = q("soilNutritionEnabled");
  function syncNutrition() { onNutritionContext(soilNutritionContext(linkEnabled.checked, soilInput, soilReport)); }
  linkEnabled.checked = false;
  linkEnabled.addEventListener("change", syncNutrition);

  function node(tag, value) {
    const el = document.createElement(tag);
    el.textContent = value;
    return el;
  }
  function option(label, value) {
    const el = node("option", label);
    el.value = value;
    return el;
  }
  function methodLabel(method) {
    if (method === "unknown") return t("none");
    if (method === "lab_reported_atomic_absorption") return t("labAtomic");
    if (method === "lab_reported_flame_photometry") return t("labFlame");
    return t("method_" + method);
  }
  function displayNumber(value) {
    return Number.isFinite(value) ? new Intl.NumberFormat(i18n.getLocale(), { maximumFractionDigits: 8, useGrouping: false }).format(value) : "—";
  }
  function number(input) {
    const value = parseAssayInput(input.value);
    if (value !== null && !Number.isFinite(value)) throw new Error(t("invalid"));
    return value;
  }
  function invalidate() {
    soilRevision++;
    q("soilSampleSave").disabled = true;
    soilReport = null;
    soilInput = null;
    farmerReport.clear();
    syncNutrition();
    q("soilResult").replaceChildren();
    q("soilStatus").textContent = "";
    q("soilExport").disabled = true;
  }
  function makeInput() {
    const input = document.createElement("input");
    input.inputMode = "decimal";
    input.addEventListener("input", invalidate);
    return input;
  }
  function drawSoil() {
    const table = q("soilMeasurements").querySelector("tbody");
    table.replaceChildren();
    soilRows.clear();
    for (const [key, spec] of Object.entries(soilSchema.measurements)) {
      const row = table.insertRow();
      const label = row.insertCell();
      label.textContent = (i18n.getLocale() === "fa" ? spec.name_fa : spec.name_en) + " (" + spec.unit + ")";
      const input = makeInput();
      input.setAttribute("aria-label", key);
      row.insertCell().append(input);
      const method = document.createElement("select");
      method.setAttribute("aria-label", key + " " + t("method"));
      method.append(...spec.methods.map((item) => option(methodLabel(item), item)));
      method.addEventListener("change", () => invalidate());
      row.insertCell().append(method);
      soilRows.set(key, { input, method, spec, label });
    }
  }
  function soilPayload() {
    const measurements = {};
    for (const [key, { input, method, spec }] of soilRows) {
      const value = number(input);
      if (value !== null) measurements[key] = { value, method: method.value, unit: spec.unit };
    }
    const data = { measurements };
    for (const [key, id] of [["profile", "soilReference"], ["crop", "soilCrop"], ["stage", "soilStage"]]) {
      if (q(id).value.trim()) data[key] = q(id).value.trim();
    }
    const depth = [number(q("soilDepthStart")), number(q("soilDepthEnd"))];
    if (depth.some((value) => value !== null)) {
      if (depth.some((value) => value === null)) throw new Error(t("invalid"));
      data.sample_depth_cm = depth;
    }
    return { data };
  }
  function renderSoil(report) {
    const root = q("soilResult");
    const fa = i18n.getLocale() === "fa";
    const lab = report.laboratory_report;
    root.replaceChildren(node("h3", i18n.t("tissue.reportTitle")));
    root.append(node("p", [t("crop") + ": " + (soilInput.crop || "—"), t("stage") + ": " + (soilInput.stage || "—"), t("depth") + ": " + (soilInput.sample_depth_cm || []).map(displayNumber).join("–")].join(" | ")));
    const table = document.createElement("table");
    table.className = "soil-lab-report-table";
    const head = table.createTHead().insertRow();
    for (const key of ["parameter","value","method","labRange","labStatus"]) head.append(node("th", t(key)));
    const body = table.createTBody();
    for (const row of lab.rows) {
      const tr = body.insertRow();
      const bounds = row.bands.map((b, index) => {
        const previous = row.bands[index - 1];
        const lower = previous ? (previous.inclusive ? "> " : "≥ ") + displayNumber(previous.upper) : "";
        const upper = b.upper === null ? "" : (b.inclusive ? "≤ " : "< ") + displayNumber(b.upper);
        return [lower, upper].filter(Boolean).join(" / ") + ": " + (fa ? b.label_fa : t("rating_" + b.status));
      }).join(" | ");
      const values = [fa ? row.name_fa : soilRows.get(row.key)?.spec.name_en || row.key, displayNumber(row.value) + " " + row.unit, methodLabel(row.method), bounds || "—", fa ? row.status_fa : t("rating_" + row.status)];
      for (const value of values) tr.insertCell().textContent = value;
      tr.dataset.rating = row.status;
    }
    root.append(table, node("h3", t("findings")));
    for (const row of lab.rows) {
      const label = fa ? row.name_fa : soilRows.get(row.key)?.spec.name_en || row.key;
      root.append(node("p", label + " — " + soilAdvice(row, i18n.getLocale())));
      if (row.toxicity_risk) root.append(node("p", label + ": " + t("rating_possible_toxicity") + " > " + row.risk_limits.map(displayNumber).join(", ") + " " + row.unit));
    }
    root.append(node("h3", t("labSummary")));
    if (fa) root.append(node("p", lab.summary_fa || "—"));
    else {
      const statuses = [...new Set(lab.rows.map(row => row.status))];
      for (const status of statuses) root.append(node("p", t("rating_" + status) + ": " + lab.rows.filter(row => row.status === status).map(row => soilRows.get(row.key)?.spec.name_en || row.key).join(", ")));
      if (report.derived_metrics.texture_usda) root.append(node("p", t("texture") + ": " + t(report.derived_metrics.texture_usda)));
    }
    root.append(node("h3", t("recommendations")));
    if (fa) for (const item of lab.recommendations_fa) root.append(node("p", item));
    else {
      const metrics = report.derived_metrics;
      const limit = metrics.crop_ece_threshold_ds_m;
      const ec = lab.rows.find(row => row.key === "EC");
      if (Number.isFinite(limit) && ec && ec.value > limit) root.append(node("p", t("cropSalinity") + " " + displayNumber(limit) + " dS/m"));
      const recommendations = new Set(lab.rows.filter(row => !["adequate", "measured", "unknown", "non_saline", "slightly_alkaline", "lime_low"].includes(row.status)).map(row => soilAdvice(row, i18n.getLocale())));
      for (const item of recommendations) root.append(node("p", item));
      if (["sand", "loamy_sand", "sandy_loam"].includes(metrics.texture_usda)) root.append(node("p", t("coarseAdvice")));
    }
    farmerReport.ready();
  }
  function resetSoil() {
    q("soilSampleName").value = "";
    sampleOptions();
    linkEnabled.checked = false;
    for (const id of ["soilCrop", "soilStage", "soilDepthStart", "soilDepthEnd"]) q(id).value = "";
    q("soilReference").value = "iran_lab_general";
    for (const { input, method } of soilRows.values()) { input.value = ""; method.value = "unknown"; }
    invalidate();
  }
  function sampleOptions(selected = "") {
    const select = q("soilSavedSample");
    select.replaceChildren(option(t("none"), ""));
    savedSamples.forEach((sample, index) => select.add(option(sample.name, String(index))));
    select.value = selected;
    q("soilSampleLoad").disabled = !soilSchema || select.value === "";
    q("soilSampleDelete").disabled = !soilSchema || select.value === "";
  }
  function persistSamples(next) {
    localStorage.setItem(sampleStorageKey, JSON.stringify(next));
    savedSamples = next;
  }
  q("soilSavedSample").addEventListener("change", () => sampleOptions(q("soilSavedSample").value));
  q("soilSampleSave").addEventListener("click", () => {
    if (!soilReport || !soilInput) return;
    try {
      const name = q("soilSampleName").value.trim();
      if (!name || name.length > 160) throw new Error(t("invalid"));
      if (savedSamples.some(sample => sample.name === name)) throw new Error(i18n.t("tissue.duplicate"));
      persistSamples([...savedSamples, { name, input: soilInput }]);
      sampleOptions(String(savedSamples.length - 1));
      q("soilStatus").textContent = i18n.t("tissue.saved");
    } catch (error) { q("soilStatus").textContent = error.message; }
  });
  q("soilSampleLoad").addEventListener("click", () => {
    try {
      const selected = q("soilSavedSample").value;
      if (selected === "") return;
      const sample = savedSamples[Number(selected)];
      if (!sample?.input || sample.input.profile !== "iran_lab_general") throw new Error(t("invalid"));
      const data = sample.input;
      if (!data.measurements || Object.entries(data.measurements).some(([key, measurement]) =>
        !soilRows.has(key) || !soilRows.get(key).spec.methods.includes(measurement.method) ||
        soilRows.get(key).spec.unit !== measurement.unit || !Number.isFinite(measurement.value))) throw new Error(t("invalid"));
      resetSoil();
      sampleOptions(selected);
      q("soilSampleName").value = sample.name;
      q("soilCrop").value = data.crop || "";
      q("soilStage").value = data.stage || "";
      q("soilDepthStart").value = data.sample_depth_cm?.[0] ?? "";
      q("soilDepthEnd").value = data.sample_depth_cm?.[1] ?? "";
      for (const [key, measurement] of Object.entries(data.measurements)) {
        const row = soilRows.get(key);
        row.input.value = String(measurement.value);
        row.method.value = measurement.method;
      }
      q("soilCalculate").click();
    } catch (error) { q("soilStatus").textContent = error.message; }
  });
  q("soilSampleDelete").addEventListener("click", () => {
    const selected = q("soilSavedSample").value;
    if (selected === "" || !window.confirm(i18n.t("tissue.deleteConfirm"))) return;
    try {
      persistSamples(savedSamples.filter((_, index) => index !== Number(selected)));
      sampleOptions();
    } catch (error) { q("soilStatus").textContent = error.message; }
  });
  async function activateSoil() {
    if (soilSchema || opening) return;
    opening = true;
    try {
      soilSchema = await api.getJson("/soil-test/schema", t("invalid"));
      drawSoil();
      try {
        const stored = JSON.parse(localStorage.getItem(sampleStorageKey) || "[]");
        if (!Array.isArray(stored)) throw new Error(t("invalid"));
        savedSamples = stored;
      } catch (error) { q("soilStatus").textContent = t("invalid") + ": " + error.message; }
      sampleOptions();
      q("soilCalculate").disabled = false;
    } catch (error) { soilSchema = null; q("soilStatus").textContent = t("invalid") + ": " + error.message; }
    finally { opening = false; }
  }
  for (const id of ["soilReference", "soilCrop", "soilStage", "soilDepthStart", "soilDepthEnd"]) q(id).addEventListener("input", () => invalidate());
  q("soilCalculate").addEventListener("click", async () => {
    if (!soilSchema) return;
    invalidate();
    const revision = soilRevision;
    try {
      const input = soilPayload();
      const data = await api.postJson("/soil-test/diagnose", input, t("invalid"));
      if (revision !== soilRevision) return;
      soilReport = data;
      soilInput = input.data;
      renderSoil(data);
      syncNutrition();
      q("soilExport").disabled = false;
      q("soilSampleSave").disabled = false;
      q("soilStatus").textContent = t("done");
    } catch (error) { if (revision === soilRevision) { invalidate(); q("soilStatus").textContent = t("invalid") + ": " + error.message; } }
  });
  q("soilReset").addEventListener("click", resetSoil);

  function exportReport(report, filename) {
    if (!report) return;
    const url = URL.createObjectURL(new Blob([JSON.stringify(report, null, 2)], { type: "application/json" }));
    const anchor = document.createElement("a");
    anchor.href = url;
    anchor.download = filename;
    anchor.click();
    window.setTimeout(() => URL.revokeObjectURL(url), 1000);
  }
  q("soilExport").addEventListener("click", () => exportReport(soilReport, "agrinest-nutrilab-soil-report.json"));
  mountClimateWorkspace({ api, i18n, exportReport });
  i18n.onLocaleChange(() => {
    sampleOptions(q("soilSavedSample").value);
    for (const [key, { spec, label, method }] of soilRows) {
      label.textContent = (i18n.getLocale() === "fa" ? spec.name_fa : spec.name_en) + " (" + spec.unit + ")";
      for (const item of method.options) item.textContent = methodLabel(item.value);
      method.setAttribute("aria-label", key + " " + t("method"));
    }
    if (soilReport) renderSoil(soilReport);
  });
  syncNutrition();
  return { activateSoil };
}
