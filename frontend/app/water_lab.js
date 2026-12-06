import { createLatestRequestGate } from "../request_gate.js";
import { createFarmerReportActions } from "./farmer_report.js";
import { parseAssayInput } from "./formatting.js";
import { storageGet, storageSet } from "./storage.js";

const SAMPLE_KEY = "horticalc.waterLab.samples.v1";
const labels = {
  ECw: "EC", pH: "pH", TDS: "TDS", NO3_N: "NO₃–N", NH4_N: "NH₄–N",
  SAR: "SAR", RSC: "RSC", ECw_iran_historical: "EC (Iran)",
  hardness_calculated: "CaCO₃", SAR_calculated: "SAR", RSC_meq_L: "RSC",
};

export function mountWaterLab({ api, i18n }) {
  const q = (name) => document.getElementById("waterLab" + name);
  const t = (key) => i18n.t("waterLab." + key);
  const gate = createLatestRequestGate();
  const output = q("Result");
  const actions = createFarmerReportActions({ prefix: "waterLab", root: output, i18n });
  const fields = new Map();
  let schema;
  let opening = false;
  let report;
  let lastInput;
  let samples = storageGet(SAMPLE_KEY, []);
  if (!Array.isArray(samples)) samples = [];

  function node(tag, value) {
    const element = document.createElement(tag);
    if (value !== undefined) element.textContent = value;
    return element;
  }

  function fieldLabel(key) {
    const localKey = "waterLab.field." + key;
    const local = i18n.t(localKey, {}, { optional: true });
    if (local !== localKey) return local;
    const ion = "waterField." + key;
    const label = i18n.t(ion, {}, { optional: true });
    return label === ion ? labels[key] || key : label;
  }

  function display(value) {
    return typeof value === "number"
      ? new Intl.NumberFormat(i18n.getLocale(), { maximumSignificantDigits: 9 }).format(value)
      : value ?? "—";
  }

  function sampleOptions(selected = "") {
    q("Samples").replaceChildren(new window.Option(i18n.t("common.selectEmpty"), ""));
    samples.forEach((sample, index) => q("Samples").append(new window.Option(sample.name, String(index))));
    q("Samples").value = selected;
    const enabled = q("Samples").value !== "";
    q("Load").disabled = !enabled;
    q("Delete").disabled = !enabled;
  }

  function persist(next, selected) {
    if (!storageSet(SAMPLE_KEY, next)) {
      q("Status").textContent = i18n.t("errors.saveFailed");
      return;
    }
    samples = next;
    sampleOptions(selected);
    q("Status").textContent = i18n.t("tissue.saved");
  }

  function invalidate() {
    gate.invalidate();
    report = undefined;
    lastInput = undefined;
    actions.clear();
    q("Status").textContent = "";
    q("Save").disabled = true;
    q("Interpret").disabled = !schema;
  }

  function addTable(headers, rows) {
    const wrap = node("div");
    wrap.className = "table-wrap";
    const table = node("table");
    const header = table.createTHead().insertRow();
    headers.forEach((text) => header.append(node("th", text)));
    const body = table.createTBody();
    for (const cells of rows) {
      const row = body.insertRow();
      for (const value of cells) {
        const cell = row.insertCell();
        if (value instanceof window.Node) cell.append(value);
        else cell.textContent = value;
      }
    }
    wrap.append(table);
    output.append(wrap);
  }

  function statusLabel(status) {
    const label = i18n.t("waterLab.status." + status, {}, { optional: true });
    return label === "waterLab.status." + status ? status : label;
  }

  function referenceRanges(row) {
    if (row.maximum !== undefined) return "≤ " + display(row.maximum) + " " + row.unit;
    if (row.usual_range) return row.usual_range.map(display).join("–") + " " + row.unit;
    let previous;
    return (row.bands || []).map((band) => {
      const lower = previous ? (previous.inclusive ? "> " : "≥ ") + display(previous.max) : "";
      const upper = band.max === null ? "" : (band.inclusive ? "≤ " : "< ") + display(band.max);
      previous = band;
      return statusLabel(band.status) + " · " + [lower, upper].filter(Boolean).join(" / ");
    }).join(" | ");
  }

  function render() {
    output.replaceChildren(node("h3", lastInput.name || t("title")), node("p", t(report.use)));
    output.append(node("h4", t("measurements")));
    addTable([i18n.t("tissue.element"), i18n.t("science.value"), t("unit"), t("interpretation")],
      report.measurements.map(({ key, value, unit, status }) => [
        fieldLabel(key), value === "Trace" || value === "unknown" ? statusLabel(status) : display(value), unit, statusLabel(status),
      ]));
    output.append(node("h4", t("interpretation")));
    if (report.results.length) {
      addTable([i18n.t("tissue.element"), i18n.t("science.value"), t("interpretation"), t("limits"), t("reference")],
        report.results.map((row) => {
          const { key, value, unit, status, source } = row;
          const link = node("a", source);
          link.href = source;
          link.dir = "ltr";
          link.style.overflowWrap = "anywhere";
          link.target = "_blank";
          link.rel = "noopener noreferrer";
          return [fieldLabel(key), display(value) + " " + unit, statusLabel(status), referenceRanges(row), link];
        }));
    } else output.append(node("p", t(report.use === "hydroponic" ? "hydroScope" : "noRating")));
    if (report.results.some((row) => row.maximum !== undefined)) output.append(node("p", t("traceScope")));
    if (report.results.some((row) => ["severe", "restriction", "above_trace_max", "rsc_high", "outside_usual", "trace_limit_unresolved"].includes(row.status))) {
      output.append(node("p", t("followUp")));
    }
    const rated = new Set(report.results.map((row) => row.key));
    const unclassified = report.measurements.filter((row) => !rated.has(row.key)).map((row) => fieldLabel(row.key));
    if (unclassified.length) output.append(node("p", t("unclassified") + " " + unclassified.join(", ")));
    for (const [key, unit] of [["SAR_calculated", ""], ["RSC_meq_L", "meq/L"], ["hardness_calculated", "mg/L CaCO₃"]]) {
      if (key in report.metrics) {
        output.append(node("p", fieldLabel(key) + " · " + display(report.metrics[key]) + " " + unit));
      }
    }
    if (report.conflicts.length) {
      output.append(node("p", t("conflict") + " " + report.conflicts.map(fieldLabel).join(", ")));
    }
    actions.ready();
    q("Save").disabled = false;
  }

  function refreshLocalized() {
    sampleOptions(q("Samples").value);
    for (const [key, field] of fields) field.label.textContent = fieldLabel(key);
    for (const option of q("Use").options) option.textContent = t(option.value);
    if (report) render();
  }

  async function activate() {
    if (schema || opening) return;
    opening = true;
    try {
      schema = await api.getJson("/water-test/schema", t("loadError"));
      const tbody = q("Measurements").tBodies[0];
      tbody.replaceChildren();
      fields.clear();
      for (const [key, unit] of Object.entries(schema.measurements)) {
        const row = tbody.insertRow();
        const label = node("label");
        const input = node("input");
        input.id = "waterLabMeasure-" + key;
        input.maxLength = 48;
        label.htmlFor = input.id;
        row.insertCell().append(label);
        row.insertCell().append(input);
        row.insertCell().textContent = unit;
        fields.set(key, { input, label });
      }
      q("Use").replaceChildren(...schema.uses.map((use) => new window.Option(t(use), use)));
      q("Use").value = "unspecified";
      q("Interpret").disabled = false;
      q("Status").textContent = "";
      refreshLocalized();
    } catch (error) {
      schema = undefined;
      q("Status").textContent = error.message;
    } finally {
      opening = false;
    }
  }

  q("Form").addEventListener("input", invalidate);
  q("Form").addEventListener("submit", async (event) => {
    event.preventDefault();
    if (!schema) return;
    invalidate();
    const version = gate.reserve();
    const measurements = {};
    for (const [key, { input }] of fields) {
      const raw = input.value.trim();
      if (!raw) continue;
      const limit = raw.startsWith("<");
      const value = parseAssayInput(limit ? raw.slice(1) : raw);
      measurements[key] = Number.isFinite(value) ? limit ? "<" + value : value : raw;
    }
    const payload = { measurements, use: q("Use").value };
    const name = q("Name").value.trim();
    q("Interpret").disabled = true;
    q("Status").textContent = t("working");
    try {
      const result = await api.postJson("/water-test/diagnose", payload, t("interpretError"));
      if (!gate.isCurrent(version)) return;
      lastInput = { name, ...payload };
      report = result;
      render();
      q("Status").textContent = "";
    } catch (error) {
      if (gate.isCurrent(version)) q("Status").textContent = error.message;
    } finally {
      if (gate.isCurrent(version)) q("Interpret").disabled = false;
    }
  });
  q("Reset").addEventListener("click", () => {
    q("Form").reset();
    q("Use").value = "unspecified";
    sampleOptions();
    invalidate();
    if (!schema) activate();
  });
  q("Samples").addEventListener("change", () => sampleOptions(q("Samples").value));
  q("Save").addEventListener("click", () => {
    if (!lastInput) return;
    if (!lastInput.name) {
      q("Status").textContent = i18n.t("errors.profileNameRequired");
      q("Name").focus();
      return;
    }
    persist([...samples, lastInput], String(samples.length));
  });
  q("Load").addEventListener("click", () => {
    const sample = samples[q("Samples").value];
    if (!schema || !sample) return;
    q("Name").value = sample.name;
    q("Use").value = sample.use;
    for (const [key, { input }] of fields) input.value = sample.measurements[key] ?? "";
    q("Form").requestSubmit();
  });
  q("Delete").addEventListener("click", () => {
    const index = q("Samples").value;
    if (index !== "") persist(samples.filter((_, position) => String(position) !== index), "");
  });
  refreshLocalized();
  return { activate, refreshLocalized };
}
