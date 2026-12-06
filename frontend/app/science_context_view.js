export function createTissueContextView(t) {
let tissueContext = null;
const tissueContextPanel = document.querySelector("#solverTissueContext");
const tissueContextRows = document.querySelector("#solverTissueContextRows");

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
      append(row.element + ": " + (row.value ?? "—") + " " + row.unit + " — " + t("tissue." + row.status));
    }
  } else {
    append("WUE: " + tissueContext.input.wue_g_dry_per_l + " g/L");
    for (const [key, value] of Object.entries(result.targets_mg_per_l || {})) {
      append(key + ": " + (value ?? "—") + " mg/L");
    }
  }
}

function setTissueContext(context) {
  tissueContext = context ? JSON.parse(JSON.stringify(context)) : null;
  renderTissueContext();
}

return { render: renderTissueContext, set: setTissueContext };
}
