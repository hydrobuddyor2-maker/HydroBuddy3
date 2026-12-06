import { copyText } from "./notifications.js";
import { parseAssayInput } from "./formatting.js";
import { mountLightPlanner } from "./climate_light_planner.js";
import { mountClimateEngineering } from "./climate_engineering.js";
import { mountClimateCloud } from "./climate_cloud.js";
import { mountClimateSensors } from "./climate_sensors.js";
import { printFarmerReport } from "./farmer_report.js";

const fields = [
  ["air_temp_c", "°C"], ["rh_percent", "%"], ["leaf_temp_c", "°C"],
  ["ppfd_umol_m2_s", "µmol/m²/s"], ["illuminance_lux", "lux"], ["co2_ppm", "ppm"],
  ["outside_temp_c", "°C"], ["outside_rh_percent", "%"], ["outside_radiation_w_m2", "W/m²"],
  ["wind_m_s", "m/s"], ["rootzone_temp_c", "°C"], ["rootzone_vwc_percent", "%"],
  ["leaf_vpd_target_min_kpa", "kPa"], ["leaf_vpd_target_max_kpa", "kPa"],
];

function element(tag, value) {
  const node = document.createElement(tag);
  if (value !== undefined) node.textContent = value;
  return node;
}

function localTime(date) {
  return new Date(date.getTime() - date.getTimezoneOffset() * 60000).toISOString().slice(0, 16);
}

function readingTime(value) {
  const date = new Date(value);
  if (!Number.isFinite(date.getTime()) || localTime(date) !== value) return null;
  const offset = -date.getTimezoneOffset();
  const hours = String(Math.floor(Math.abs(offset) / 60)).padStart(2, "0");
  const minutes = String(Math.abs(offset) % 60).padStart(2, "0");
  return `${value}:00${offset < 0 ? "-" : "+"}${hours}:${minutes}`;
}

function drawTimeline(canvas, entries, formatNumber) {
  const ctx = canvas.getContext("2d");
  if (!ctx) return;
  const styles = window.getComputedStyle(canvas);
  const W = canvas.width;
  const H = canvas.height;
  const left = 44, right = W - 19, top = 16, bottom = H - 31;
  const series = [
    { key: "air_vpd_kpa", color: styles.getPropertyValue("--app-teal").trim() || "#327d86" },
    { key: "leaf_vpd_kpa", color: styles.getPropertyValue("--app-green").trim() || "#287a53" },
  ];
  const values = entries.flatMap(({ physics }) => series.map(({ key }) => physics[key])).filter(Number.isFinite);
  const low = Math.min(0, ...values), high = Math.max(1, ...values);
  const y = value => bottom - ((value - low) / (high - low)) * (bottom - top);
  const x = time => left + time * (right - left) / 1440;
  ctx.clearRect(0, 0, W, H);
  ctx.font = "13px system-ui";
  ctx.fillStyle = styles.color;
  ctx.strokeStyle = styles.getPropertyValue("--app-border").trim() || "#dce6dc";
  ctx.lineWidth = 1;
  for (const value of [low, (low + high) / 2, high]) {
    const row = y(value);
    ctx.beginPath();
    ctx.moveTo(left, row);
    ctx.lineTo(right, row);
    ctx.stroke();
    ctx.fillText(formatNumber(value, 1), 2, row + 4);
  }
  ctx.textAlign = "center";
  for (const hour of [0, 6, 12, 18, 24]) {
    ctx.fillText(`${String(hour).padStart(2, "0")}:00`, x(hour * 60), bottom + 21);
  }
  ctx.textAlign = "start";
  for (const { key, color } of series) {
    ctx.fillStyle = color;
    for (const { reading, physics } of entries) {
      if (!Number.isFinite(physics[key])) continue;
      const [hour, minute] = reading.timestamp.slice(11, 16).split(":").map(Number);
      ctx.beginPath();
      ctx.arc(x(hour * 60 + minute), y(physics[key]), 4, 0, 2 * Math.PI);
      ctx.fill();
    }
  }
}

export function mountClimateWorkspace({ api, i18n, exportReport }) {
  const q = id => document.getElementById(id);
  const t = key => i18n.t("science." + key);
  const inputs = new Map();
  let report;
  let cloud;
  let onlineMode = false;
  let dayReport;
  let readingRevision = 0;
  let journalRevision = 0;
  let busy = false;

  function formatNumber(value, digits = 3) {
    return Number.isFinite(value)
      ? new Intl.NumberFormat(i18n.getLocale(), { maximumFractionDigits: digits }).format(value)
      : "—";
  }

  function clearReport() {
    readingRevision++;
    report = null;
    cloud?.invalidate();
    q("climateResult").replaceChildren();
    q("climateStatus").textContent = "";
    q("climateExport").disabled = q("climateCopy").disabled = q("climatePrint").disabled = true;
  }

  function clearHistory() {
    journalRevision++;
    dayReport = null;
    q("climateHistoryResult").replaceChildren();
    q("climateHistoryStatus").textContent = "";
    q("climateHistoryExport").disabled = q("climateHistoryPrint").disabled = true;
  }

  fields.forEach(([key, unit], index) => {
    const label = element("label");
    const title = element("span", `${t(key)} (${unit})`);
    const input = element("input");
    input.inputMode = "decimal";
    input.setAttribute("aria-label", key);
    input.addEventListener("input", clearReport);
    label.append(title, input);
    q(index < 3 ? "climateFields" : index < 12 ? "climateExtraFields" : "climateTargetFields").append(label);
    inputs.set(key, { title, input, unit });
  });

  function reset() {
    for (const { input } of inputs.values()) input.value = "";
    q("climateTargetReference").value = "";
    q("climateTimestamp").value = localTime(new Date());
    clearReport();
  }
  reset();
  q("climateHistoryDate").value = q("climateTimestamp").value.slice(0, 10);

  function payload() {
    const timestamp = readingTime(q("climateTimestamp").value);
    const zone_id = q("climateZone").value.trim();
    const station_id = q("climateStation").value.trim();
    if (!timestamp || !zone_id) throw new Error(t("invalid"));
    const data = { timestamp, zone_id };
    if (q("climateExpertCrop").value) {
      data.crop = q("climateExpertCrop").value;
      data.period = q("climateExpertPeriod").value;
    }
    if (station_id) data.station_id = station_id;
    for (const [key, { input }] of inputs) {
      const value = parseAssayInput(input.value);
      if (value === null) continue;
      if (!Number.isFinite(value)) throw new Error(t(key));
      data[key] = value;
    }
    const reference = q("climateTargetReference").value.trim();
    if (reference) data.leaf_vpd_target_reference = reference;
    return data;
  }

  function renderReading(data) {
    const root = q("climateResult");
    const metric = data.vpd_chart.metric;
    const value = data.physics[metric];
    const summary = element("div");
    summary.className = "climate-reading-summary";
    const dial = element("div");
    dial.className = "climate-dial";
    const meter = element("meter");
    meter.min = Math.min(0, value);
    meter.max = Math.max(3, value);
    meter.value = value;
    meter.setAttribute("aria-label", t(metric));
    const range = element("span", `${formatNumber(meter.min)}–${formatNumber(meter.max)}`);
    range.className = "climate-dial-range";
    const ring = element("canvas");
    ring.width = ring.height = 240;
    ring.setAttribute("aria-hidden", "true");
    dial.append(ring, element("strong", formatNumber(value)), element("span", "kPa"), range, meter);
    const metrics = element("div");
    metrics.append(element("h3", t(metric)));
    for (const [key, unit] of [
      ["air_vpd_kpa", "kPa"], ["leaf_vpd_kpa", "kPa"], ["dewpoint_c", "°C"],
      ["leaf_dewpoint_margin_c", "°C"],
    ]) {
      metrics.append(element("p", `${t(key)} · ${formatNumber(data.physics[key])} ${unit}`));
    }
    summary.append(dial, metrics);
    root.replaceChildren(summary);
    const ctx = ring.getContext("2d");
    if (ctx) {
      const colors = window.getComputedStyle(dial);
      const start = -Math.PI / 2;
      ctx.lineWidth = 17;
      for (const [fraction, variable, fallback] of [
        [1, "--app-border", "#dce6dc"],
        [(value - meter.min) / (meter.max - meter.min), "--app-green", "#287a53"],
      ]) {
        ctx.beginPath();
        ctx.strokeStyle = colors.getPropertyValue(variable).trim() || fallback;
        ctx.arc(120, 120, 110, start, start + fraction * 2 * Math.PI);
        ctx.stroke();
      }
    }
    for (const advice of data.decision_support.advice) {
      const item = element("p", i18n.getLocale() === "fa" ? advice.message_fa : t(advice.code));
      if (advice.code === "condensation") item.className = "climate-warning";
      root.append(item);
    }
    const expert = data.expert;
    if (expert) renderExpert(expert, root);
    const target = data.vpd_chart.conditional_target_rh;
    if (target) {
      root.append(element("p", `${t("conditionalRh")} · ${formatNumber(target.min_percent, 1)}–${formatNumber(target.max_percent, 1)} %`));
    }
    renderVpdTable(data.vpd_chart, root);
  }

  function renderVpdTable(chart, root) {
    const details = element("details");
    details.dataset.reportExclude = "true";
    details.append(element("summary", t("vpdMatrix")));
    const wrapper = element("div");
    wrapper.className = "climate-table-scroll";
    const table = element("table");
    table.createCaption().textContent = t(chart.metric) + " (kPa)";
    const head = table.createTHead().insertRow();
    head.append(element("th", "°C / RH %"));
    for (const rh of chart.rh_percent) head.append(element("th", formatNumber(rh, 1)));
    const body = table.createTBody();
    for (const row of chart.rows) {
      const tr = body.insertRow();
      tr.append(element("th", formatNumber(row.air_temp_c, 1)));
      for (const cell of row.cells) {
        const td = tr.insertCell();
        td.textContent = formatNumber(cell.vpd_kpa);
        td.dataset.vpdState = cell.state;
        td.title = t("vpdState_" + cell.state);
        if (cell.state === "condensation") td.className = "climate-warning";
        if (cell.state === "within_target") td.style.fontWeight = "bold";
      }
    }
    wrapper.append(table);
    details.append(wrapper);
    root.append(details);
  }

  function renderExpert(expert, root) {
    if (expert.diagnoses.length || expert.actions.length) root.append(element("h3", t("expertTitle")));
    for (const row of expert.diagnoses) {
      root.append(element("p", t(row.metric) + ": " + formatNumber(row.value) + " " + row.unit +
        " | " + t("expert_" + row.status) + " | " + formatNumber(row.min) + "–" + formatNumber(row.max)));
    }
    for (const row of expert.actions) {
      const relation = row.relation === "greater_than" ? "> " : "";
      root.append(element("p", t("expert_" + row.code) + " · " + t(row.metric) + ": " +
        formatNumber(row.current) + " → " + relation + formatNumber(row.target) + " " + row.unit));
    }
    if (expert.constraint_conflict) root.append(element("p", t("expertConflict")));
  }

  function renderHistory(data) {
    const root = q("climateHistoryResult");
    root.replaceChildren();
    if (!data.entries.length) {
      root.append(element("p", t("journalEmpty")));
      return;
    }
    const legend = element("p", `${t("air_vpd_kpa")} · ${t("leaf_vpd_kpa")} (kPa)`);
    legend.className = "climate-legend";
    const canvas = element("canvas");
    canvas.width = 610;
    canvas.height = 192;
    canvas.setAttribute("aria-hidden", "true");
    const table = element("table");
    table.createCaption().textContent = t("journalReadings");
    const header = table.createTHead().insertRow();
    for (const key of ["timestamp", "air_temp_c", "rh_percent", "air_vpd_kpa", "leaf_vpd_kpa"]) {
      header.append(element("th", t(key)));
    }
    const body = table.createTBody();
    for (const { reading, physics } of data.entries) {
      const row = body.insertRow();
      const values = [
        reading.timestamp.slice(11, 16), `${formatNumber(reading.air_temp_c)} °C`,
        `${formatNumber(reading.rh_percent)} %`, formatNumber(physics.air_vpd_kpa), formatNumber(physics.leaf_vpd_kpa),
      ];
      values.forEach(value => row.insertCell().append(value));
    }
    const scroller = element("div");
    scroller.className = "climate-table-scroll";
    scroller.append(table);
    root.append(legend, canvas, scroller);
    drawTimeline(canvas, data.entries, formatNumber);
  }

  async function loadHistory() {
    clearHistory();
    const revision = journalRevision;
    const day = q("climateHistoryDate").value;
    const zone = q("climateZone").value.trim();
    const station = q("climateStation").value.trim();
    if (!day || !zone) return;
    const query = new window.URLSearchParams({ day, zone, station });
    try {
      const data = await api.getJson(`/climate/journal?${query}`, t("journalError"));
      if (revision !== journalRevision) return;
      dayReport = data;
      renderHistory(data);
      q("climateHistoryExport").disabled = q("climateHistoryPrint").disabled = !data.entries.length;
    } catch (error) {
      if (revision === journalRevision) q("climateHistoryStatus").textContent = `${t("journalError")} · ${error.message}`;
    }
  }

  async function calculate(save) {
    if (busy) return;
    clearReport();
    const revision = readingRevision;
    busy = true;
    q("climateCalculate").disabled = q("climateSave").disabled = true;
    try {
      const endpoint = save ? "/climate/journal" : "/climate/manual-reading";
      const data = await api.postJson(endpoint, payload(), t("invalid"));
      if (revision !== readingRevision) return;
      report = data;
      renderReading(data);
      q("climateExport").disabled = q("climateCopy").disabled = q("climatePrint").disabled = false;
      q("climateStatus").textContent = t(save ? (data.inserted ? "readingSaved" : "alreadySaved") : "done");
      if (save) {
        q("climateHistoryDate").value = data.reading.timestamp.slice(0, 10);
        if (q("climateHistory").open) void loadHistory();
      }
    } catch (error) {
      if (revision === readingRevision) q("climateStatus").textContent = error.status === 409
        ? t("readingConflict") : `${t("invalid")} · ${error.message}`;
    } finally {
      busy = false;
      q("climateCalculate").disabled = q("climateSave").disabled = false;
    }
  }

  function refreshCropLabels() {
    for (const option of q("climateExpertCrop").options) {
      if (option.value) option.textContent = t("lightCrop_" + option.value);
    }
  }
  void api.getJson("/climate/reference-bank", t("invalid")).then(bank => {
    for (const key of Object.keys(bank.greenhouse_climate_profiles)) {
      const option = element("option", t("lightCrop_" + key));
      option.value = key;
      q("climateExpertCrop").append(option);
    }
  }).catch(error => { q("climateStatus").textContent = error.message; });
  q("climateExpertCrop").addEventListener("change", clearReport);
  q("climateExpertPeriod").addEventListener("change", clearReport);
  q("climateCopy").addEventListener("click", async () => {
    if (!report) return;
    try {
      await copyText("Agrinest NutriLab\n" + t("expertTitle") + "\n" + q("climateResult").innerText, i18n.t("errors.copyFailed"));
    } catch (error) { q("climateStatus").textContent = error.message; }
  });
  mountLightPlanner({ api, i18n, exportReport });
  mountClimateEngineering({ api, i18n, exportReport });
  cloud = mountClimateCloud({ api, i18n, getReading: () => report?.reading });
  mountClimateSensors({ api, i18n, exportReport });
  function setMode(online) {
    onlineMode = online;
    q("climateOfflineMode").setAttribute("aria-pressed", String(!online));
    q("climateOnlineMode").setAttribute("aria-pressed", String(online));
    q("climateModeNotice").removeAttribute("data-i18n");
    q("climateModeNotice").textContent = t(online ? "modeOnlineNotice" : "localNotice");
    for (const id of ["climateLightPlanner","climateEngineeringPlanner","climateVentPlanner",
      "climateDynamicPlanner","climateThermalPlanner","climateSensorsPlanner","climateHistory"]) q(id).hidden = online;
    q("climateCloudPlanner").hidden = !online;
    q("climateCloudPlanner").open = online;
    if (!online) cloud.invalidate();
  }
  q("climateOfflineMode").addEventListener("click", () => setMode(false));
  q("climateOnlineMode").addEventListener("click", () => setMode(true));
  q("climatePrint").addEventListener("click", () => { if (report) printFarmerReport(q("climateResult"), i18n); });
  q("climateHistoryPrint").addEventListener("click", () => { if (dayReport?.entries.length) printFarmerReport(q("climateHistoryResult"), i18n); });
  setMode(false);
  q("openClimate").addEventListener("click", () => q("climateDialog").showModal());
  for (const id of ["climateZone", "climateStation"]) q(id).addEventListener("input", () => {
    clearReport();
    if (q("climateHistory").open) void loadHistory();
  });
  for (const id of ["climateTimestamp", "climateTargetReference"]) q(id).addEventListener("input", clearReport);
  q("climateCalculate").addEventListener("click", () => calculate(false));
  q("climateSave").addEventListener("click", () => calculate(true));
  q("climateReset").addEventListener("click", reset);
  q("climateHistory").addEventListener("toggle", () => { if (q("climateHistory").open) void loadHistory(); });
  q("climateHistoryDate").addEventListener("change", loadHistory);
  q("climateHistoryExport").addEventListener("click", () => exportReport(dayReport, "agrinest-nutrilab-climate-day.json"));
  q("climateExport").addEventListener("click", () => exportReport(report, "agrinest-nutrilab-climate-report.json"));
  i18n.onLocaleChange(() => {
    q("climateModeNotice").textContent = t(onlineMode ? "modeOnlineNotice" : "localNotice");
    refreshCropLabels();
    for (const [key, { title, unit }] of inputs) title.textContent = `${t(key)} (${unit})`;
    if (report) renderReading(report);
    if (dayReport) renderHistory(dayReport);
  });
}
