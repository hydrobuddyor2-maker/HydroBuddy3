import { qs, qsa } from "./dom.js";
import { parseAssayInput } from "./formatting.js";

const fields = {
  temperature_c: { min: 5, max: 45 },
  solvent_kg_per_l: { min: 0, exclusive: true },
  inorganic_carbon_mmol_per_l: { min: 0 },
  measured_final_ph: { min: 0, max: 14, optional: true },
  residual_charge_eq_per_kg_water: { min: -Infinity, optional: true },
};

export function createSolutionChemistryView({ panel, t, format, onChange }) {
  const enabled = qs("[data-chemistry-enabled]", panel);
  const scope = qs("[data-chemistry-scope]", panel);
  const allocate = qs("[data-chemistry-allocate]", panel);
  const output = qs("[data-chemistry-output]", panel);
  const invalidMessage = qs("[data-chemistry-invalid]", panel);
  const inputs = qsa("[data-chemistry-key]", panel);

  function sync() {
    for (const control of [...inputs, scope, allocate]) control.disabled = !enabled.checked;
  }

  function options() {
    if (!enabled.checked) return null;
    const values = { phase_scope: scope.value, allocate_solids: allocate.checked };
    for (const input of inputs) {
      const key = input.dataset.chemistryKey;
      const { min, max = Infinity, optional, exclusive } = fields[key];
      const value = parseAssayInput(input.value);
      if (value === null && optional) continue;
      if (!Number.isFinite(value) || value < min || value > max || (exclusive && value === min)) {
        throw new RangeError(t("chemistry.invalidInput"));
      }
      values[key] = value;
    }
    return values;
  }

  function valid() {
    try {
      options();
      return true;
    } catch (error) {
      if (!(error instanceof RangeError)) throw error;
      return false;
    }
  }

  function showValidity() {
    invalidMessage.hidden = valid();
  }

  function render(report) {
    output.replaceChildren();
    output.hidden = !report;
    if (!report) return;
    const lines = [t("stock.chemistryStatus." + report.status)];
    if (Number.isFinite(report.ph)) {
      const label = report.ph_basis === "measured_final_solution" ? "stock.chemistryPh" : "chemistry.modelPh";
      lines.push(`${t(label)} ${format(report.ph)}`);
    }
    if (report.missing?.length) lines.push(`${t("stock.chemistryMissing")} · ${report.missing.join(", ")}`);
    if (report.reason) lines.push(`${t("stock.chemistryLimit")} · ${report.details || report.reason}`);
    for (const [phase, info] of Object.entries(report.phases || {})) {
      if (Number.isFinite(info.saturation_index)) lines.push(`${phase} · SI ${format(info.saturation_index)}`);
    }
    for (const line of lines) {
      const text = document.createElement("p");
      text.textContent = line;
      output.append(text);
    }
  }

  function restore(values) {
    enabled.checked = values != null;
    for (const input of inputs) input.value = values?.[input.dataset.chemistryKey] ?? "";
    scope.value = values?.phase_scope ?? "selected";
    allocate.checked = values?.allocate_solids === true;
    sync();
    showValidity();
    render(null);
  }

  panel.addEventListener("input", () => {
    sync();
    showValidity();
    render(null);
    onChange();
  });
  sync();
  return { options, restore, render, valid };
}
