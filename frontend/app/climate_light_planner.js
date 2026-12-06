import { copyText } from "./notifications.js";
import { printFarmerReport } from "./farmer_report.js";
import { parseAssayInput } from "./formatting.js";

function node(tag, text) {
  const item = document.createElement(tag);
  if (text !== undefined) item.textContent = text;
  return item;
}

function minute(value) {
  if (!/^\d{2}:\d{2}$/.test(value)) throw new Error("HH:MM");
  const [h, m] = value.split(":").map(Number);
  if (h > 24 || m > 59 || (h === 24 && m !== 0)) throw new Error("HH:MM");
  return h * 60 + m;
}

export function mountLightPlanner({ api, i18n, exportReport }) {
  const root = document.getElementById("climateLightForm");
  const status = document.getElementById("climateLightStatus");
  const output = document.getElementById("climateLightResult");
  const t = key => i18n.t("science." + key);
  const localized = [];
  let result = null, revision = 0;
  const rows = [];
  function translated(tag, key) {
    const item = node(tag, t(key));
    localized.push([item, key]);
    return item;
  }
  function button(key, action) {
    const b = translated("button", key);
    b.type = "button";
    b.addEventListener("click", action);
    return b;
  }
  function field(key, control) {
    const label = node("label");
    label.append(translated("span", key), control);
    return label;
  }
  function select(options) {
    const s = node("select");
    for (const [value, key] of options) {
      const o = translated("option", key);
      o.value = value;
      s.append(o);
    }
    return s;
  }
  function numeric() {
    const input = node("input");
    input.inputMode = "decimal";
    return input;
  }
  function number(input) {
    const val = parseAssayInput(input.value);
    if (val === null) return undefined;
    if (!Number.isFinite(val)) throw new Error(t("invalid"));
    return val;
  }
  const measurement = select([["canopy","lightCanopy"],["outdoor","lightOutdoor"]]);
  const crop = select([["","none"], ...["seedlings","cuttings","microgreens","lettuce","spinach","parsley","cilantro","basil","impatiens","begonia","geranium","petunia","tomato","cucumber","zucchini","pepper","eggplant"].map(key => [key,"lightCrop_" + key])]);
  const target = numeric(), transmission = numeric(), lamp = numeric(), hours = numeric();
  const reference = node("input");
  reference.maxLength = 500;
  const settings = node("div");
  settings.className = "climate-grid";
  settings.append(field("lightLocation", measurement), field("crop", crop), field("lightTarget", target),
    field("targetSource", reference), field("lightTransmission", transmission), field("lightLamp", lamp), field("lightHours", hours));
  const intervals = node("div");
  function invalidate() {
    revision++;
    result = null;
    status.textContent = "";
    output.replaceChildren();
    copy.disabled = download.disabled = print.disabled = true;
  }
  function addRow() {
    const wrap = node("div");
    wrap.className = "climate-grid";
    const start = node("input"), end = node("input");
    start.placeholder = "00:00"; end.placeholder = "24:00";
    const value = numeric();
    const unit = select([["ppfd","ppfd_umol_m2_s"],["lux","illuminance_lux"]]);
    const spectrum = select([["","none"], ...["sunlight","cool_white_fluorescent","hps_mogul","hps_double_ended","metal_halide","cmh_4200k","cmh_3100k","calibrated"].map(key => [key,"lightSpectrum_" + key])]);
    const factor = numeric(), calibration = node("input");
    const row = { start,end,value,unit,spectrum,factor,calibration };
    rows.push(row);
    wrap.append(field("lightStart",start),field("lightEnd",end),field("value",value),field("lightUnit",unit),
      field("lightSpectrum",spectrum),field("lightFactor",factor),field("targetSource",calibration),
      button("lightRemove", () => { rows.splice(rows.indexOf(row),1); wrap.remove(); invalidate(); }));
    intervals.append(wrap);
    invalidate();
  }
  function payload() {
    return {
      measurement_location:measurement.value,crop:crop.value || undefined,
      target_dli:number(target),target_reference:reference.value.trim() || undefined,
      greenhouse_transmission_percent:number(transmission),supplemental_ppfd:number(lamp),available_lighting_hours:number(hours),
      intervals:rows.map(r => ({
        start_minute:minute(r.start.value),end_minute:minute(r.end.value),value:number(r.value),unit:r.unit.value,
        ...(r.unit.value === "lux" ? {spectrum:r.spectrum.value || undefined,
          measured_lux_per_ppfd:number(r.factor),calibration_reference:r.calibration.value.trim() || undefined} : {}),
      })),
    };
  }
  function render() {
    output.replaceChildren();
    if (!result) return;
    const nf = new Intl.NumberFormat(i18n.getLocale(), {maximumFractionDigits:3});
    const metric = (key, value, unit) => output.append(node("p", t(key) + ": " + (value == null ? "—" : nf.format(value) + " " + unit)));
    metric("lightCoverage",result.coverage_percent,"%");
    metric("lightPartial",result.integrated_partial_mol_m2,"mol/m²");
    metric("lightDli",result.dli_mol_m2_day,"mol/m²/day");
    metric("lightMean",result.mean_ppfd_over_recorded_intervals,"µmol/m²/s");
    if (result.crop_reference) {
      output.append(node("p", t("lightCropRange") + ": " + nf.format(result.crop_reference.min) + "–" + nf.format(result.crop_reference.max) + " mol/m²/day"));
      if (result.crop_reference_status) output.append(node("p", t("expert_" + result.crop_reference_status)));
    }
    metric("lightTarget",result.target_dli,"mol/m²/day");
    metric("lightMinimumMet",result.crop_minimum_met_percent,"%");
    metric("lightExcess",result.crop_excess_mol_m2_day,"mol/m²/day");
    metric("lightDeficit",result.deficit_mol_m2_day,"mol/m²/day");
    metric("lightShade",result.optical_shade_required_percent,"%");
    metric("lightRunHours",result.supplemental_hours_required,"h");
    metric("lightRemaining",result.remaining_deficit_at_available_hours,"mol/m²/day");
    for (const row of result.intervals) {
      output.append(node("p", row.start_minute + "–" + row.end_minute + " min: " + nf.format(row.canopy_ppfd) + " µmol/m²/s; " + nf.format(row.integrated_mol_m2) + " mol/m²"));
    }
    if (result.dli_mol_m2_day === null) output.append(node("p",t("lightIncomplete")));
    if (result.within_available_lighting_hours === false) output.append(node("p",t("lightHoursInsufficient")));
    if (result.conversion_is_spectral_estimate) output.append(node("p",t("lightSpectralEstimate")));
    output.append(node("p", t("lightAdvisory")));
    // Sources remain in the structured export and reference bank.
  }
  async function calculate() {
    invalidate();
    const ticket = revision;
    try {
      const response = await api.postJson("/climate/light",payload(),t("invalid"));
      if (ticket !== revision) return;
      result = response;
      render();
      status.textContent = t("done");
      copy.disabled = download.disabled = print.disabled = false;
    } catch (error) {
      if (ticket === revision) status.textContent = t("invalid") + ": " + error.message;
    }
  }
  const copy = button("lightCopy", async () => {
    if (!result) return;
    try {
      await copyText("Agrinest NutriLab\n" + t("lightPlanner") + "\n" + output.innerText, i18n.t("errors.copyFailed"));
    } catch (error) { status.textContent = error.message; }
  });
  const print = button("climatePrint", () => { if (result) printFarmerReport(output, i18n); });
  const download = button("export", () => exportReport(result,"agrinest-nutrilab-light.json"));
  root.append(translated("p","lightInstructions"), settings, intervals,
    button("lightAdd",addRow),button("lightCalculate",calculate),copy,print,download);
  root.addEventListener("input",invalidate);
  root.addEventListener("change",invalidate);
  i18n.onLocaleChange(() => {
    for (const [item,key] of localized) item.textContent = t(key);
    if (result) render();
  });
  addRow();
}
