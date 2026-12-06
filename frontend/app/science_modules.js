import { createFarmerReportActions } from "./farmer_report.js";
import { soilNutritionContext } from "./science_context_view.js";
import { parseAssayInput } from "./formatting.js";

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
  function number(input) {
    const value = parseAssayInput(input.value);
    if (value !== null && !Number.isFinite(value)) throw new Error(t("invalid"));
    return value;
  }
  function invalidate() {
    soilRevision++;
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
      method.append(...spec.methods.map((item) => option(item === "unknown" ? t("none") : item, item)));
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
    root.replaceChildren(node("h3", i18n.t("tissue.reportTitle")), node("p", i18n.t("tissue.soilCaution")), node("h4", i18n.t("tissue.sampleContext")));
    root.append(node("p", [t("crop") + ": " + (soilInput.crop || "—"), t("stage") + ": " + (soilInput.stage || "—"), t("reference") + ": " + (soilInput.profile || "—"), t("depth") + ": " + (soilInput.sample_depth_cm || []).join("–")].join(" | ")), node("h4", i18n.t("tissue.measuredResults")));
    for (const [key, row] of Object.entries(soilInput.measurements || {})) root.append(node("p", key + ": " + row.value + " " + row.unit + " | " + row.method));
    root.append(node("h3", t("findings")));
    if (i18n.getLocale() !== "fa") {
      const en = report.report_en;
      root.append(node("p", t("englishScope")));
      for (const item of en.findings) root.append(node("p", item.priority + " | " + item.text));
      root.append(node("h3", t("thresholds")));
      for (const row of en.thresholds) {
        const bounds = row.bands.map((band) => (band.upper === null ? "∞" : (band.upper_inclusive ? "≤ " : "< ") + band.upper) + ": " + band.label).join(" | ");
        root.append(node("p", row.element + ": " + row.value + " " + row.unit + " — " + row.status + " — " + row.applicability + " | " + bounds));
      }
      root.append(node("h3", t("recommendations")));
      for (const item of en.actions) root.append(node("p", item.element + " — " + item.status + " — " + item.action));
      for (const item of en.tasks) root.append(node("p", item.when + " — " + item.action));
      root.append(node("p", t("sodicity") + ": " + en.sodicity));
      for (const item of en.limitations) root.append(node("p", item));
      farmerReport.ready();
      return;
    }
    for (const item of report.findings || []) root.append(node("p", item.priority + " | " + item.message_fa));
    root.append(node("h3", t("thresholds")));
    for (const row of report.operational_assessment || []) {
      root.append(node("p", row.key + ": " + row.value + " " + row.unit + " | " + row.status_fa + " — " + row.action_fa));
      if (row.ranges_fa) root.append(node("p", row.ranges_fa + " | " + row.context_fa));
      for (const risk of row.possible_toxicity_screens || []) root.append(node("p", row.key + " — " + risk.label_fa + " > " + risk.threshold + " " + row.unit));
    }
    root.append(node("h3", t("recommendations")));
    for (const item of report.professional_report.tasks || []) {
      root.append(node("h4", item.when + " — " + item.title_fa));
      for (const field of ["evidence_fa", "do_fa", "avoid_fa", "check_fa"]) root.append(node("p", item[field]));
    }
    for (const item of report.next_steps_fa || []) root.append(node("p", item));
    // Sources remain in the full JSON export, not repeated in the farmer view.
    farmerReport.ready();
  }
  function resetSoil() {
    for (const id of ["soilReference", "soilCrop", "soilStage", "soilDepthStart", "soilDepthEnd"]) q(id).value = "";
    for (const { input, method } of soilRows.values()) { input.value = ""; method.value = "unknown"; }
    invalidate();
  }
  async function activateSoil() {
    if (soilSchema || opening) return;
    opening = true;
    try {
      soilSchema = await api.getJson("/soil-test/schema", t("invalid"));
      drawSoil();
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
  q("soilExport").addEventListener("click", () => exportReport(soilReport, "horticalc-soil-report.json"));
  mountClimateWorkspace({ api, i18n, exportReport });
  i18n.onLocaleChange(() => {
    for (const [key, { spec, label, method }] of soilRows) {
      label.textContent = (i18n.getLocale() === "fa" ? spec.name_fa : spec.name_en) + " (" + spec.unit + ")";
      method.options[0].textContent = t("none");
      method.setAttribute("aria-label", key + " " + t("method"));
    }
    if (soilReport) renderSoil(soilReport);
  });
  syncNutrition();
  return { activateSoil };
}
