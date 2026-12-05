import { numericDraft } from "./formatting.js";

export const temperatureFields = [
  ["temperature_min_c", "stock.temperatureMin"],
  ["temperature_c", "stock.temperatureCurrent"],
  ["temperature_max_c", "stock.temperatureMax"],
];
export const chemistryFields = [
  ["solvent_kg_per_l", "stock.chemistrySolvent"],
  ["inorganic_carbon_mmol_per_l", "stock.chemistryCarbon"],
  ["measured_ph", "stock.chemistryPh"],
  ["residual_charge_eq_per_kg_water", "stock.chemistryCharge"],
];

export function stockNumericDraftValid(settings) {
  const numeric = (value) => value == null || Number.isFinite(value);
  const fieldsValid = (record, fields) => fields.every(key => numeric(record?.[key]));
  const liquidValid = (liquid) => fieldsValid(liquid, temperatureFields.map(([key]) => key))
    && fieldsValid(liquid?.chemistry_evidence, chemistryFields.map(([key]) => key));
  return numeric(settings.final_flow_l_per_h)
    && liquidValid(settings.carrier_temperature) && liquidValid(settings.final_temperature)
    && Object.values(settings.tanks || {}).every(tank => liquidValid(tank)
      && fieldsValid(tank, ["liters", "factor", "preparation_water_mass_kg", "preparation_water_liters", "injection_flow_l_per_h"])
      && fieldsValid(tank.prepared, ["actual_liters", "available_liters"])
      && Object.values(tank.prepared?.amounts_per_l || {}).every(numeric));
}

// Same analytical component names as the existing equilibrium model.
// Blank is not zero; explicit carbon and charge must be entered.
export const CHEMISTRY_BASES = ["Ca+2","Mg+2","K+","Na+","Cl-","NO3-","NH4+","SO4-2","CO3-2","PO4-3","Fe+3","Fe+2","Mn+2","Zn+2","Cu+2","H3BO3","MoO4-2","Edta-4","Citrate-3","Dtp-5","Edd-4","Ure"];
export function explicitChemistryPointsValid(points) {
  if (points == null) return true;
  if (typeof points !== "object" || Array.isArray(points) || Object.keys(points).length > 16) return false;
  return Object.values(points).every(point => point != null && Number.isFinite(point.temperature_c)
    && point.temperature_c >= 5 && point.temperature_c <= 45
    && (point.measured_ph == null || Number.isFinite(point.measured_ph) && point.measured_ph >= 0 && point.measured_ph <= 14)
    && ["selected", "all_supported"].includes(point.phase_scope)
    && Array.isArray(point.streams) && point.streams.length >= 1 && point.streams.length <= 13
    && point.streams.every(stream => stream != null && Number.isFinite(stream.solvent_kg) && stream.solvent_kg > 0
      && Number.isFinite(stream.residual_charge_eq_per_kg_water)
      && Number.isFinite(stream.totals_mol_per_kg_water?.["CO3-2"])
      && Object.entries(stream.totals_mol_per_kg_water).every(([key, value]) =>
        CHEMISTRY_BASES.includes(key) && Number.isFinite(value) && value >= 0)));
}
const blankStream = () => ({ solvent_kg: null, residual_charge_eq_per_kg_water: null, totals_mol_per_kg_water: {} });
const blankPoint = () => ({ temperature_c: null, measured_ph: null, allocate_solids: false, phase_scope: "selected", streams: [blankStream()] });
export function renderExplicitChemistryPoints({ parent, settings, t, changed, rerender }) {
  const details = document.createElement("details");
  details.id = "stockExplicitPoints";
  const summary = document.createElement("summary");
  summary.textContent = t("stock.explicitPoint");
  const hint = document.createElement("p");
  hint.className = "hint";
  hint.textContent = t("stock.chemistryLocal") + " " + t("pointForm.hint");
  details.append(summary, hint);
  const points = settings.chemistry_points || {};
  details.open = Object.keys(points).length > 0;
  function button(target, key, action, disabled = false) {
    const b = document.createElement("button");
    b.type = "button";
    b.className = "btn btn--outline";
    b.dataset.pointAction = key;
    b.textContent = t(key);
    b.disabled = disabled;
    b.addEventListener("click", () => { action(); changed(); rerender(); });
    target.append(b);
  }
  function field(target, labelText, record, key, optional = false) {
    const label = document.createElement("label");
    label.textContent = labelText;
    const input = document.createElement("input");
    input.type = "text";
    input.inputMode = "decimal";
    input.className = "input-field";
    input.dataset.pointField = key;
    input.value = record[key] ?? "";
    input.addEventListener("input", () => {
      const value = numericDraft(input.value);
      if (value === null && optional) delete record[key];
      else record[key] = value;
      changed();
    });
    label.append(input);
    target.append(label);
  }
  for (const [name, point] of Object.entries(points)) {
    const group = document.createElement("fieldset");
    group.dataset.chemistryPoint = name;
    const legend = document.createElement("legend");
    legend.textContent = name;
    group.append(legend);
    field(group, t("stock.temperatureCurrent") + " (°C)", point, "temperature_c");
    field(group, t("stock.chemistryPh"), point, "measured_ph", true);
    const allocation = document.createElement("label");
    allocation.textContent = t("stock.chemistryAllocation");
    const select = document.createElement("select");
    for (const [value, key] of [["screen", "screen"], ["selected", "selected"], ["all_supported", "all"]]) {
      select.add(new window.Option(t("stock.chemistryAllocation." + key), value));
    }
    select.value = point.allocate_solids ? point.phase_scope || "selected" : "screen";
    select.addEventListener("change", () => {
      point.allocate_solids = select.value !== "screen";
      point.phase_scope = select.value === "all_supported" ? "all_supported" : "selected";
      changed();
    });
    allocation.append(select);
    group.append(allocation);
    for (const [index, stream] of point.streams.entries()) {
      const streamGroup = document.createElement("fieldset");
      streamGroup.dataset.chemistryStream = String(index);
      const streamLegend = document.createElement("legend");
      streamLegend.textContent = t("pointForm.stream") + " " + (index + 1);
      streamGroup.append(streamLegend);
      field(streamGroup, t("pointForm.solvent") + " (kg)", stream, "solvent_kg");
      field(streamGroup, t("stock.chemistryCharge") + " (eq/kg)", stream, "residual_charge_eq_per_kg_water");
      for (const key of CHEMISTRY_BASES) field(streamGroup, key + " (mol/kg)", stream.totals_mol_per_kg_water, key, key !== "CO3-2");
      button(streamGroup, "pointForm.removeStream", () => point.streams.splice(index, 1), point.streams.length === 1);
      group.append(streamGroup);
    }
    button(group, "pointForm.addStream", () => point.streams.push(blankStream()), point.streams.length >= 13);
    button(group, "pointForm.removePoint", () => {
      delete points[name];
      if (!Object.keys(points).length) delete settings.chemistry_points;
    });
    details.append(group);
  }
  button(details, "pointForm.addPoint", () => {
    let index = 1;
    while (Object.prototype.hasOwnProperty.call(points, "P" + index)) index++;
    points["P" + index] = blankPoint();
    settings.chemistry_points = points;
  }, Object.keys(points).length >= 16);
  parent.append(details);
}
