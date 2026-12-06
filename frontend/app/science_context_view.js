export function soilNutritionContext(enabled, input, result) {
  if (!enabled || !input || !result || result.field_use_approved !== false || !result.measurements || !result.professional_report) return null;
  return JSON.parse(JSON.stringify({ input, result }));
}

export function createTissueContextView(t, getLocale, onWueChange = () => {}) {
let tissueContext = null;
const tissueContextPanel = document.querySelector("#solverTissueContext");
const tissueContextRows = document.querySelector("#solverTissueContextRows");

function wueDraft() {
  if (tissueContext?.mode !== "tissue") return null;
  const { input, result } = tissueContext;
  if (result.method !== "hydrobuddy-tissue-wue-dry-mass" || result.field_use_approved !== false) return null;
  const targets = Object.fromEntries(Object.entries(result.targets_mg_per_l || {}).filter(([, value]) => value != null));
  if (!Object.keys(targets).length || Object.values(targets).some(value => !Number.isFinite(value) || value < 0)) return null;
  return { input, targets };
}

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
      append(row.element + ": " + (row.value ?? "—") + " " + row.unit + " — " + t("tissue." + row.status) + (row.action ? " — " + t("tissue." + row.action) : ""));
    }
  } else {
    append(t("tissue.wueDraft"));
    append("WUE: " + tissueContext.input.wue_g_dry_per_l + " g/L");
    for (const [key, value] of Object.entries(result.targets_mg_per_l || {})) {
      append(key + ": " + (value ?? "—") + " mg/L");
    }
  }
}

function setTissueContext(context) {
  const previous = tissueContext;
  tissueContext = context ? JSON.parse(JSON.stringify(context)) : null;
  renderTissueContext();
  if (previous || tissueContext) onWueChange();
}

let soilContext = null;
function renderSoilContext() {
  const panel = document.querySelector("#solverSoilContext");
  const rows = document.querySelector("#solverSoilContextRows");
  if (!panel || !rows) return;
  panel.hidden = !soilContext;
  rows.replaceChildren();
  if (!soilContext) return;
  const { input, result } = soilContext;
  const append = (value) => {
    const line = document.createElement("p");
    line.textContent = value;
    rows.append(line);
  };
  append([input.crop, input.stage, input.profile, (input.sample_depth_cm || []).join("–")].filter(Boolean).join(" | "));
  for (const [key, row] of Object.entries(input.measurements || {})) {
    append(key + ": " + row.value + " " + row.unit + " | " + row.method);
  }
  if (result.laboratory_report) {
    const fa = getLocale() === "fa";
    for (const row of result.laboratory_report.rows) append(row.key + " — " + (fa ? row.status_fa + " — " + row.action_fa : row.status_en + " — " + row.action_en));
    if (fa) append(result.laboratory_report.summary_fa);
  } else if (getLocale() === "fa") {
    for (const row of result.operational_assessment || []) append(row.key + " — " + row.status_fa + " — " + row.action_fa);
  } else {
    for (const row of result.report_en?.actions || []) append(row.element + " — " + row.status + " — " + row.action);
  }
}
function setSoilContext(context) {
  const previous = soilContext;
  soilContext = context ? JSON.parse(JSON.stringify(context)) : null;
  renderSoilContext();
  if (previous || soilContext) onWueChange();
}
function labPayload() {
  const soil = soilContext?.input;
  const tissue = tissueContext?.mode === "diagnosis" ? tissueContext.input : null;
  return soil || tissue ? { lab_context: { ...(soil ? { soil } : {}), ...(tissue ? { tissue } : {}) } } : {};
}
function reportText() {
  renderTissueContext();
  renderSoilContext();
  const sections = [];
  if (soilContext) sections.push([t("contextTools.soil"), t("tissue.soilCaution"), ...Array.from(document.querySelector("#solverSoilContextRows").children, row => row.textContent)].join("\n"));
  if (tissueContext) sections.push([t("contextTools.tissue"), t("tissue.linkHint"), ...Array.from(tissueContextRows.children, row => row.textContent)].join("\n"));
  return sections.join("\n\n");
}
return {
  render() { renderTissueContext(); renderSoilContext(); },
  reportText,
  labPayload,
  wueDraft,
  renderTargetScale(value, down, up, factor) {
    const draft = Boolean(wueDraft());
    if (value) value.textContent = `${(draft ? 1 : factor).toFixed(2)}x`;
    if (down) down.disabled = draft;
    if (up) up.disabled = draft;
  },
  actions: { setTissueContext, setSoilContext },
};
}
