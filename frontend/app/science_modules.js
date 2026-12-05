import { parseAssayInput } from "./formatting.js";

const climateFields = [
  ["air_temp_c", "°C"], ["rh_percent", "%"], ["leaf_temp_c", "°C"],
  ["ppfd_umol_m2_s", "µmol/m²/s"], ["illuminance_lux", "lux"], ["co2_ppm", "ppm"],
  ["outside_temp_c", "°C"], ["outside_rh_percent", "%"],
  ["outside_radiation_w_m2", "W/m²"], ["wind_m_s", "m/s"],
  ["rootzone_temp_c", "°C"], ["rootzone_vwc_percent", "%"],
];

export function mountScienceModules({ api, i18n }) {
  const q = (id) => document.getElementById(id);
  const t = (key) => i18n.t("science." + key);
  const soilRows = new Map();
  const climateInputs = new Map();
  let soilSchema;
  let soilReport;
  let climateReport;
  let soilRevision = 0;
  let climateRevision = 0;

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
  function invalidate(kind) {
    if (kind === "soil") { soilRevision++; soilReport = null; }
    else { climateRevision++; climateReport = null; }
    q(kind + "Result").replaceChildren();
    q(kind + "Status").textContent = "";
    q(kind + "Export").disabled = true;
  }
  function makeInput(kind) {
    const input = document.createElement("input");
    input.inputMode = "decimal";
    input.addEventListener("input", () => invalidate(kind));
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
      const input = makeInput("soil");
      input.setAttribute("aria-label", key);
      row.insertCell().append(input);
      const method = document.createElement("select");
      method.setAttribute("aria-label", key + " " + t("method"));
      method.append(...spec.methods.map((item) => option(item === "unknown" ? t("none") : item, item)));
      method.addEventListener("change", () => invalidate("soil"));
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
    root.replaceChildren(node("h3", t("findings")));
    if (i18n.getLocale() !== "fa") {
      const en = report.report_en;
      root.append(node("p", t("englishScope")));
      for (const item of en.findings) root.append(node("p", item.priority + " | " + item.text));
      root.append(node("h3", t("thresholds")));
      for (const row of en.thresholds) {
        const bounds = row.bands.map((band) => (band.upper === null ? "∞" : (band.upper_inclusive ? "≤ " : "< ") + band.upper) + ": " + band.label).join(" | ");
        root.append(node("p", row.element + ": " + row.value + " " + row.unit + " — " + row.status + " — " + row.applicability + " | " + bounds + " | " + row.source));
      }
      root.append(node("h3", t("recommendations")));
      for (const item of en.actions) root.append(node("p", item.element + " — " + item.status + " — " + item.action));
      for (const item of en.tasks) root.append(node("p", item.when + " — " + item.action));
      root.append(node("p", t("sodicity") + ": " + en.sodicity));
      for (const item of en.limitations) root.append(node("p", item));
      return;
    }
    for (const item of report.findings || []) root.append(node("p", item.priority + " | " + item.message_fa));
    root.append(node("h3", t("thresholds")));
    for (const row of report.operational_assessment || []) {
      root.append(node("p", row.key + ": " + row.value + " " + row.unit + " | " + row.status_fa + " — " + row.action_fa));
    }
    root.append(node("h3", t("recommendations")));
    for (const item of report.professional_report.tasks || []) {
      root.append(node("h4", item.when + " — " + item.title_fa));
      for (const field of ["evidence_fa", "do_fa", "avoid_fa", "check_fa"]) root.append(node("p", item[field]));
    }
    for (const item of report.next_steps_fa || []) root.append(node("p", item));
  }
  function resetSoil() {
    for (const id of ["soilReference", "soilCrop", "soilStage", "soilDepthStart", "soilDepthEnd"]) q(id).value = "";
    for (const { input, method } of soilRows.values()) { input.value = ""; method.value = "unknown"; }
    invalidate("soil");
  }
  q("openSoilTest").addEventListener("click", async () => {
    q("soilTestDialog").showModal();
    if (soilSchema) return;
    try {
      soilSchema = await api.getJson("/soil-test/schema", t("invalid"));
      drawSoil();
    } catch (error) { q("soilStatus").textContent = t("invalid") + ": " + error.message; }
  });
  for (const id of ["soilReference", "soilCrop", "soilStage", "soilDepthStart", "soilDepthEnd"]) q(id).addEventListener("input", () => invalidate("soil"));
  q("soilCalculate").addEventListener("click", async () => {
    invalidate("soil");
    const revision = soilRevision;
    try {
      const data = await api.postJson("/soil-test/diagnose", soilPayload(), t("invalid"));
      if (revision !== soilRevision) return;
      soilReport = data;
      renderSoil(data);
      q("soilExport").disabled = false;
      q("soilStatus").textContent = t("done");
    } catch (error) { if (revision === soilRevision) q("soilStatus").textContent = t("invalid") + ": " + error.message; }
  });
  q("soilReset").addEventListener("click", resetSoil);

  function setNow() {
    const now = new Date();
    q("climateTimestamp").value = new Date(now.getTime() - now.getTimezoneOffset() * 60000).toISOString().slice(0, 16);
  }
  for (const [key, unit] of climateFields) {
    const label = document.createElement("label");
    const title = node("span", t(key) + " (" + unit + ")");
    const input = makeInput("climate");
    input.setAttribute("aria-label", key);
    label.append(title, input);
    q("climateFields").append(label);
    climateInputs.set(key, { input, title, unit });
  }
  setNow();
  function climatePayload() {
    const stamp = new Date(q("climateTimestamp").value);
    if (!Number.isFinite(stamp.getTime())) throw new Error(t("invalid"));
    const data = { timestamp: stamp.toISOString(), zone_id: q("climateZone").value.trim() };
    for (const [key, { input }] of climateInputs) {
      const value = number(input);
      if (value !== null) data[key] = value;
    }
    return data;
  }
  function renderClimate(report) {
    const root = q("climateResult");
    root.replaceChildren(node("h3", t("findings")));
    for (const [key, unit] of [["air_vpd_kpa", "kPa"], ["leaf_vpd_kpa", "kPa"], ["dewpoint_c", "°C"], ["leaf_dewpoint_margin_c", "°C"]]) {
      const value = report.physics[key];
      root.append(node("p", t(key) + ": " + (Number.isFinite(value) ? new Intl.NumberFormat(i18n.getLocale(), { maximumFractionDigits: 3 }).format(value) + " " + unit : "—")));
    }
    for (const advice of report.decision_support.advice || []) {
      root.append(node("p", i18n.getLocale() === "fa" ? advice.message_fa : t(advice.code)));
    }
  }
  q("openClimate").addEventListener("click", () => q("climateDialog").showModal());
  for (const id of ["climateZone", "climateTimestamp"]) q(id).addEventListener("input", () => invalidate("climate"));
  q("climateCalculate").addEventListener("click", async () => {
    invalidate("climate");
    const revision = climateRevision;
    try {
      const data = await api.postJson("/climate/manual-reading", climatePayload(), t("invalid"));
      if (revision !== climateRevision) return;
      climateReport = data;
      renderClimate(data);
      q("climateExport").disabled = false;
      q("climateStatus").textContent = t("done");
    } catch (error) { if (revision === climateRevision) q("climateStatus").textContent = t("invalid") + ": " + error.message; }
  });
  q("climateReset").addEventListener("click", () => {
    for (const { input } of climateInputs.values()) input.value = "";
    q("climateZone").value = "A";
    setNow();
    invalidate("climate");
  });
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
  q("climateExport").addEventListener("click", () => exportReport(climateReport, "horticalc-climate-report.json"));
  i18n.onLocaleChange(() => {
    for (const [key, { spec, label, method }] of soilRows) {
      label.textContent = (i18n.getLocale() === "fa" ? spec.name_fa : spec.name_en) + " (" + spec.unit + ")";
      method.options[0].textContent = t("none");
      method.setAttribute("aria-label", key + " " + t("method"));
    }
    for (const [key, { title, unit }] of climateInputs) title.textContent = t(key) + " (" + unit + ")";
    if (soilReport) renderSoil(soilReport);
    if (climateReport) renderClimate(climateReport);
  });
}
