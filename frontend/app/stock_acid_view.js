import { diagnosticLabel, industrialText } from "./industrial_display.js";
import { parseAssayInput } from "./formatting.js";

// The explicitly confirmed acid plan replaces earlier pH-adjuster doses only.
export function replaceAcidAdjusters(allowed, fixed, previousRoles, doses) {
  const previous = new Set(previousRoles);
  const roles = Object.keys(doses);
  return {
    allowed: [...new Set([...allowed.filter(name => !previous.has(name)), ...roles])],
    fixed: { ...Object.fromEntries(Object.entries(fixed).filter(([name]) => !previous.has(name))), ...doses },
    roles,
  };
}

export function confirmedAcidRows(treatments) {
  const available = treatments.filter(Boolean);
  if (!available.length) return null;
  const amount = row => row.delivered_recipe_amount ?? row.delivered_product_ml;
  if (available.some(row => row.status !== "estimated" || !Number.isFinite(amount(row)) || amount(row) < 0)) return null;
  const positive = available.filter(row => amount(row) > 0);
  return positive.every(row => row.product_declaration) ? positive : null;
}

export function manualAcidSolveSettings(settings, adjusters) {
  if (!settings || (!settings.irrigation_acid && !Object.keys(settings.water_acid_advice || {}).length)) return null;
  return { ...settings, assignments: { ...settings.assignments, ...Object.fromEntries([...adjusters].map(name => [name, settings.assignments?.[name] ?? "separate"])) } };
}

export function acidAccountingQuantities(row, t) {
  const format = value => value == null ? "—" : Number(value.toPrecision(5));
  if ("recipe_g" in row) return ` · ${format(row.expected_g)} g / ${format(row.recipe_g)} g`;
  if ("recipe_ml" in row) return " · " + t("stock.acidAccountingAmounts", {
    expected: format(row.expected_ml), actual: format(row.recipe_ml),
  });
  return "";
}

function acidNutrientLine(key, values, t) {
  const format = (value) => value == null ? "—" : Number(value.toPrecision(5));
  const lowerBound = (value) => !values.water_complete && value > 0 ? "≥" + format(value) : format(value);
  return `${key} · ${t("stock.acidCompareNumbers", {
    water: lowerBound(values.water_complete || values.water_known_mg_per_l > 0 ? values.water_known_mg_per_l : null),
    acid: format(values.acid_mg_per_l),
    target: format(values.target_mg_per_l),
    excess: lowerBound(values.excess_mg_per_l),
  })} · ${t("stock.acidRemainingNeed", { need: format(values.remaining_need_mg_per_l) })}`;
}

function acidComparisonLines(comparison, t) {
  if (!comparison) return [];
  const lines = [t("stock.acidCompareBasis")];
  if (comparison.water_budget) {
    lines.push(t("stock.acidCompareWaterBudget"));
    for (const [key, values] of Object.entries(comparison.water_budget)) lines.push(acidNutrientLine(key, values, t));
  }
  for (const row of comparison.candidates) {
    lines.push(`${row.chemical} · ${t("stock.acidCompare." + row.status)}${row.reason ? " · " + row.reason : ""}`);
    if (row.pure_anhydrous_g != null) lines.push(`${t("stock.citric.anhydrous")}: ${Number(row.pure_anhydrous_g.toPrecision(5))} g`);
    if (row.estimated_product_g != null) lines.push(`${Number(row.estimated_product_g.toPrecision(5))} g`);
    if (row.pure_acid_g != null) lines.push(t("stock.pureAcidMass", { grams: Number(row.pure_acid_g.toPrecision(5)) }));
    for (const [key, values] of Object.entries(row.nutrients || {})) lines.push(acidNutrientLine(key, values, t));
  }
  return lines;
}

const localAcidReasons = new Set([
  "temperature_out_of_model_range", "acid_cannot_raise_ph", "unsupported_inventory",
  "ambiguous_alkalinity", "ambiguous_carbon", "measured_pH_and_explicit_charge_disagree",
]);

export function irrigationAcidLines(plan, t) {
  const row = plan.delivery?.irrigation_acid;
  if (!row) return [];
  const basis = `${t("stock.irrigationAcid")} · ${row.chemical} · ${t("stock.finalVolume")} ${row.final_liters} L · ${t("stock.carrierVolume")} ${row.carrier_liters} L`;
  if (row.reason === "overlapping_direct_treatment") return [basis, t("stock.acidOverlap")];
  const temperature = row.temperature_source ? `${row.model_temperature_c} °C · ${t("stock.acidTemperature." + row.temperature_source)}` : "";
  if (row.status !== "estimated") {
    const reasons = (Array.isArray(row.reason) ? row.reason : [row.reason]).filter(Boolean).map((reason) => {
      const key = "stock.acidReason." + reason;
      return localAcidReasons.has(reason) ? t(key) : reason;
    });
    return [basis, temperature, t("stock.acidEvidence"), ...reasons, t("stock.acidSafety")].filter(Boolean);
  }
  const dose = row.estimated_product_liters == null
    ? `${Number(row.estimated_product_g.toPrecision(5))} g${row.citric_form && row.citric_form !== "solution" ? "" : " · " + t("stock.acidMassOnly")}`
    : `${Number(row.estimated_product_liters.toPrecision(5))} L`;
  const lines = [basis, temperature, `pH ${row.measured_inlet_ph} → ${row.target_ph} · ${dose} · ${row.element} ${Number(row.estimated_final_mg_l.toPrecision(5))} mg/L`, t(row.acid_demand_basis === "product_specific_endpoint" ? "stock.ureaEndpointBasis" : "stock.acidModelBasis", { temperature: row.model_temperature_c })].filter(Boolean);
  const declared = row.product_declaration || plan.settings?.irrigation_acid || {};
  if (declared.concentration_wt_percent != null) lines.push(`${t("stock.acidConcentration")}: ${declared.concentration_wt_percent}`);
  if (declared.density_g_ml != null) lines.push(`${t("stock.acidDensityOptional")}: ${declared.density_g_ml}`);
  if (Number.isFinite(row.water_alkalinity_mg_l_as_caco3)) {
    lines.push(t("stock.acidInputAlkalinity", { amount: Number(row.water_alkalinity_mg_l_as_caco3.toPrecision(6)) }));
  }
  const treated = row.estimated_treated_water_liters;
  if (Number.isFinite(treated) && treated > 0) {
    const liquid = Number.isFinite(row.estimated_product_ml);
    const amount = liquid ? row.estimated_product_ml : row.estimated_product_g;
    if (Number.isFinite(amount) && amount >= 0) {
      lines.push(t("stock.acidPerTreatedM3", { amount: Number((1000 * amount / treated).toPrecision(6)), unit: liquid ? "mL" : "g" }));
    }
  }
  lines.push(t("stock.acidCheckFinalPh"), t("stock.acidSafety"));
  if (row.citric_form) lines.push(t("stock.citric." + row.citric_form));
  if (row.nutrient_additions_mg_l) for (const [key, value] of Object.entries(row.nutrient_additions_mg_l)) lines.push(`${key}: ${Number(value.toPrecision(5))} mg/L`);
  if (row.transfer_available === false) lines.push(t("stock.supplementalAcidReview"));
  if (row.estimated_treated_water_liters != null) lines.push(t("stock.acidTreatedVolume", { liters: Number(row.estimated_treated_water_liters.toPrecision(6)) }));
  if (row.alkalinity_basis === "bicarbonate_only_approximation") lines.push(t("stock.acidApproxAlkalinity"));
  return [...lines, ...acidComparisonLines(row.nutrient_comparison, t)];
}

const acidFields = {
  target_ph: { valid: value => value > 0 && value < 14 },
  concentration_wt_percent: { valid: value => value > 0 && value <= 100 },
  density_g_ml: { optional: true, valid: value => value > 0 },
  water_temperature_c: { optional: true, valid: () => true },
};

const waterFields = {
  measured_ph: { translation: "stock.chemistryPh", valid: value => value >= 0 && value <= 14 },
  alkalinity_mg_l_as_caco3: { translation: "stock.waterAlkalinity", valid: value => value >= 0 },
};

export function readManualWaterInputs(raw) {
  const values = {};
  const invalid = [];
  for (const [key, rule] of Object.entries(waterFields)) {
    const value = parseAssayInput(raw[key]);
    if (value !== null && (!Number.isFinite(value) || !rule.valid(value))) {
      invalid.push(key);
      values[key] = null;
    } else values[key] = value;
  }
  return { values, invalid };
}

const endpointKeys = ["product_g_per_l_water", "nitrogen_wt_percent", "sulfur_wt_percent", "inlet_ph", "target_ph", "temperature_c", "alkalinity_mg_l_as_caco3"];

function readUreaEndpoint(raw) {
  const endpoint = {};
  const invalid = [];
  const missing = [];
  for (const key of endpointKeys) {
    const value = parseAssayInput(raw["endpoint_" + key]);
    if (value === null) missing.push("endpoint_" + key);
    else if (!Number.isFinite(value) || (key !== "temperature_c" && value < 0) || (key.endsWith("ph") && value > 14) || (key.endsWith("percent") && (value <= 0 || value > 100))) invalid.push("endpoint_" + key);
    else endpoint[key] = value;
  }
  if (endpoint.nitrogen_wt_percent / 100 * 60.056 / 28.014 + endpoint.sulfur_wt_percent / 100 * 98.079 / 32.06 > 1 || endpoint.target_ph > endpoint.inlet_ph || endpoint.target_ph === 0 || endpoint.target_ph === 14) invalid.push("endpoint_assay");
  return { endpoint, invalid, missing, entered: endpointKeys.some(key => String(raw["endpoint_" + key] ?? "").trim()) };
}

const preparationFields = {
  water_liters: value => value > 0,
  alkalinity_meq_l: value => value >= 0,
  residual_meq_l: value => value >= 0,
  concentration_wt_percent: value => value > 0 && value <= 100,
  density_g_ml: value => value > 0,
};

export function readPreparationAcidInputs(chemical, raw) {
  const values = {};
  const invalid = [];
  const missing = [];
  if (!chemical) return { advice: null, invalid, missing };
  for (const [key, valid] of Object.entries(preparationFields)) {
    const value = parseAssayInput(raw[key]);
    if (value === null) missing.push(key);
    else if (!Number.isFinite(value) || !valid(value)) invalid.push(key);
    else values[key] = value;
  }
  if (values.residual_meq_l > values.alkalinity_meq_l) invalid.push("residual_meq_l");
  return { advice: invalid.length || missing.length ? null : { chemical, ...values }, invalid, missing };
}

function clearProductAssay(fields) {
  for (const key of ["concentration_wt_percent", "density_g_ml"]) {
    fields[key].value = "";
    fields[key].placeholder = "";
  }
}

export function iranAcidPreset(chemical, form) {
  if (chemical === "C6H8O7" && form !== "solution") return { concentration_wt_percent: "99.5" };
  if (chemical === "urea_sulfuric") return {
    endpoint_nitrogen_wt_percent: "15",
    endpoint_sulfur_wt_percent: "18",
    density_g_ml: "1.5",
  };
  return {};
}

export function readManualAcidInputs(chemical, raw, water = {}) {
  const values = {};
  const invalid = [];
  const missing = [];
  if (!chemical) return { advice: null, invalid, missing };
  invalid.push(...readManualWaterInputs(water).invalid);
  for (const [key, rule] of Object.entries(acidFields)) {
    const value = parseAssayInput(raw[key]);
    if (key === "concentration_wt_percent" && chemical === "urea_sulfuric") continue;
    if (key === "density_g_ml" && chemical === "C6H8O7" && raw.citric_form !== "solution") continue;
    if (value === null) {
      if (!rule.optional) missing.push(key);
    } else if (!Number.isFinite(value) || !rule.valid(value)) invalid.push(key);
    else values[key] = value;
  }
  if (chemical === "C6H8O7") values.citric_form = raw.citric_form || "anhydrous";
  const endpoint = readUreaEndpoint(raw);
  if (!endpoint.invalid.length && !endpoint.missing.length) values.urea_sulfuric_endpoint = endpoint.endpoint;
  else if (chemical === "urea_sulfuric") {
    invalid.push(...endpoint.invalid);
    missing.push(...endpoint.missing);
  }
  if (values.water_temperature_c != null && ["approximate", "measured"].includes(raw.water_temperature_source)) {
    values.water_temperature_source = raw.water_temperature_source;
  }
  return {
    advice: invalid.length || missing.length ? null : { chemical, ...values }, invalid, missing,
    ...(chemical !== "urea_sulfuric" && endpoint.entered && !values.urea_sulfuric_endpoint ? { endpointIncomplete: true } : {}),
  };
}

function addSourceEvidence(section, settings, update, t, textElement) {
  const fields = {};
  for (const [key, { translation }] of Object.entries(waterFields)) {
    const label = textElement("label", t("stock.carrierTemperature") + " · " + t(translation));
    const input = document.createElement("input");
    input.type = "text";
    input.inputMode = "decimal";
    input.className = "input-field";
    input.dataset.acidWaterField = key;
    input.value = settings.carrier_temperature?.chemistry_evidence?.[key] ?? "";
    input.addEventListener("input", () => update());
    fields[key] = input;
    label.append(input);
    section.append(label);
  }
  return fields;
}

export function renderStockAcidControls({ direct, settings, container: temperatureControls, changed, t, textElement }) {
  function renderIrrigationAcidInput() {
    const section = document.createElement("fieldset");
    section.append(textElement("legend", t("stock.irrigationAcid")),
      textElement("p", t("stock.acidInputGuide"), "hint"));
    const sourceFields = addSourceEvidence(section, settings, updateIrrigationAcid, t, textElement);
    const select = document.createElement("select");
    const saved = settings.irrigation_acid || {};
    for (const value of ["", "HNO3", "H2SO4", "H3PO4", "C6H8O7", "urea_sulfuric"]) select.add(new window.Option(value === "urea_sulfuric" ? t("stock.ureaSulfuric") : value || "—", value));
    select.value = saved.chemical || "";
    select.setAttribute("aria-label", t("stock.irrigationAcid"));
    section.append(select);
    const fields = {};
    const form = document.createElement("select");
    for (const value of ["anhydrous", "monohydrate", "solution"]) form.add(new window.Option(t("stock.citric." + value), value));
    form.value = saved.citric_form || "anhydrous";
    const formLabel = textElement("label", t("stock.citricForm"));
    formLabel.append(form);
    const endpointSection = document.createElement("details");
    endpointSection.append(textElement("summary", t("stock.ureaEndpoint")));
    const endpointWarning = textElement("p", "", "hint");
    endpointWarning.setAttribute("aria-live", "polite");
    const endpointFields = {};
    const provenance = document.createElement("select");
    for (const value of ["approximate", "measured"]) provenance.add(new window.Option(t("stock.acidTemperature." + value), value));
    provenance.value = saved.water_temperature_source || "approximate";
    provenance.setAttribute("aria-label", t("stock.acidTemperatureSource"));
    const feedback = textElement("p", "", "hint");
    feedback.setAttribute("aria-live", "polite");
    const presetButton = textElement("button", t("stock.iranAcidPreset"), "btn btn--outline");
    presetButton.type = "button";
    const presetNote = textElement("p", t("stock.iranAcidPresetNote"), "hint");
    function refreshPreset() {
      const available = Object.keys(iranAcidPreset(select.value, form.value)).length > 0;
      presetButton.hidden = !available;
      presetNote.hidden = !available;
    }
    function updateIrrigationAcid() {
      const water = Object.fromEntries(Object.entries(sourceFields).map(([key, field]) => [key, field.value]));
      const evidence = readManualWaterInputs(water);
      const existing = settings.carrier_temperature || {};
      settings.carrier_temperature = {
        ...existing,
        chemistry_evidence: { ...existing.chemistry_evidence, ...evidence.values },
      };
      for (const [key, field] of Object.entries(sourceFields)) field.setAttribute("aria-invalid", String(evidence.invalid.includes(key)));
      const parsed = readManualAcidInputs(select.value, { ...Object.fromEntries(Object.entries({ ...fields, ...endpointFields }).map(([key, field]) => [key, field.value])), water_temperature_source: provenance.value, citric_form: form.value }, water);
      formLabel.hidden = select.value !== "C6H8O7";
      refreshPreset();
      endpointSection.hidden = !select.value;
      if (select.value === "urea_sulfuric") endpointSection.open = true;
      endpointWarning.textContent = parsed.endpointIncomplete ? t("stock.ureaEndpointIncomplete") : "";
      fields.concentration_wt_percent.disabled = select.value === "urea_sulfuric";
      fields.density_g_ml.disabled = select.value === "C6H8O7" && form.value !== "solution";
      provenance.disabled = fields.water_temperature_c.value.trim() === "";
      if (parsed.advice) settings.irrigation_acid = parsed.advice;
      else delete settings.irrigation_acid;
      for (const [key, field] of Object.entries(fields)) field.setAttribute("aria-invalid", String(parsed.invalid.includes(key)));
      feedback.textContent = evidence.invalid.length || parsed.invalid.length || parsed.missing.length ? t("stock.acidIncomplete") : "";
      changed();
    }
    for (const [key, title] of Object.entries({ target_ph: t("stock.acidTargetPh"), concentration_wt_percent: t("stock.acidConcentration"), density_g_ml: t("stock.acidDensityOptional"), water_temperature_c: t("stock.acidWaterTemperature") })) {
      const field = document.createElement("input");
      field.type = "text";
      field.inputMode = "decimal";
      field.className = "input-field";
      field.dataset.acidField = key;
      field.value = saved[key] ?? "";
      if (key === "concentration_wt_percent" && select.value === "C6H8O7" && form.value !== "solution") field.placeholder = "99.5";
      if (key === "density_g_ml" && select.value === "urea_sulfuric") field.placeholder = "1.5";
      const label = textElement("label", title);
      label.append(field);
      fields[key] = field;
      section.append(label);
      field.addEventListener("input", updateIrrigationAcid);
    }
    for (const key of endpointKeys) {
      const label = textElement("label", t("stock.ureaEndpoint." + key));
      const field = document.createElement("input");
      field.type = "text"; field.inputMode = "decimal"; field.className = "input-field";
      field.value = saved.urea_sulfuric_endpoint?.[key] ?? "";
      if (key === "nitrogen_wt_percent") field.placeholder = "15";
      if (key === "sulfur_wt_percent") field.placeholder = "18";
      endpointFields["endpoint_" + key] = field;
      field.addEventListener("input", updateIrrigationAcid);
      label.append(field); endpointSection.append(label);
    }
    endpointSection.append(endpointWarning);
    section.append(formLabel, endpointSection, presetButton, presetNote);
    presetButton.addEventListener("click", () => {
      for (const [key, value] of Object.entries(iranAcidPreset(select.value, form.value))) {
        const input = fields[key] || endpointFields[key];
        input.value = value;
      }
      updateIrrigationAcid();
    });
    refreshPreset();
    formLabel.hidden = select.value !== "C6H8O7";
    endpointSection.hidden = !select.value;
    endpointSection.open = select.value === "urea_sulfuric";
    fields.concentration_wt_percent.disabled = select.value === "urea_sulfuric";
    fields.density_g_ml.disabled = select.value === "C6H8O7" && form.value !== "solution";
    form.addEventListener("change", () => {
      clearProductAssay(fields);
      updateIrrigationAcid();
    });
    select.addEventListener("change", () => {
      clearProductAssay(fields);
      if (select.value === "C6H8O7" && form.value !== "solution") fields.concentration_wt_percent.placeholder = "99.5";
      if (select.value === "urea_sulfuric") {
        endpointFields.endpoint_nitrogen_wt_percent.placeholder = "15";
        endpointFields.endpoint_sulfur_wt_percent.placeholder = "18";
        fields.density_g_ml.placeholder = "1.5";
      }
      updateIrrigationAcid();
    });
    provenance.disabled = fields.water_temperature_c.value.trim() === "";
    provenance.addEventListener("change", updateIrrigationAcid);
    const sourceLabel = textElement("label", t("stock.acidTemperatureSource"));
    sourceLabel.append(provenance);
    section.append(sourceLabel, feedback, textElement("p", t("stock.acidEvidence")));
    temperatureControls.prepend(section);
  }

  function renderAcidAdviceInputs(direct) {
    for (const id of direct ? ["direct"] : Object.keys(settings.tanks)) {
      const section = document.createElement("details");
      section.append(textElement("summary", id + " · " + t("stock.waterAcidAdvice")));
      const chemical = document.createElement("select");
      for (const value of ["", "HNO3", "H2SO4", "H3PO4"]) chemical.add(new window.Option(value || "—", value));
      const saved = settings.water_acid_advice?.[id];
      chemical.value = saved?.chemical || "";
      chemical.setAttribute("aria-label", id + " · " + t("stock.waterAcidAdvice"));
      section.append(chemical);
      const fields = {};
      const feedback = textElement("p", "", "hint");
      feedback.setAttribute("aria-live", "polite");
      function updateAdvice() {
        settings.water_acid_advice ||= {};
        const raw = Object.fromEntries(Object.entries(fields).map(([key, field]) => [key, field.value]));
        const parsed = readPreparationAcidInputs(chemical.value, raw);
        if (parsed.advice) settings.water_acid_advice[id] = parsed.advice;
        else delete settings.water_acid_advice[id];
        for (const [key, field] of Object.entries(fields)) field.setAttribute("aria-invalid", String(parsed.invalid.includes(key)));
        feedback.textContent = parsed.invalid.length || parsed.missing.length ? t("stock.acidIncomplete") : "";
        changed();
      }
      chemical.addEventListener("change", () => {
        clearProductAssay(fields);
        updateAdvice();
      });
      for (const [key, title] of Object.entries({
        water_liters: "stock.acidPreparationWater", alkalinity_meq_l: "stock.acidPreparationAlkalinity",
        residual_meq_l: "stock.acidResidualAlkalinity", concentration_wt_percent: "stock.acidConcentration", density_g_ml: "stock.acidPreparationDensity",
      })) {
        const label = textElement("label", t(title));
        const field = document.createElement("input");
        field.type = "text";
        field.inputMode = "decimal";
        field.className = "input-field";
        field.dataset.preparationAcidField = key;
        field.value = saved?.[key] ?? "";
        fields[key] = field;
        field.addEventListener("input", updateAdvice);
        label.append(field);
        section.append(label);
      }
      section.append(feedback);
      temperatureControls.append(section);
    }
  }

  renderIrrigationAcidInput();
  renderAcidAdviceInputs(direct);
}


// C16.1 presentation only: the existing stock API verifies the receipt.
export function createAcidReceiptView({ api, t, textElement, getRecipe, getPlan, isCurrent, requests, getChemistryEnabled }) {
  let confirmedAcidReceipt = null;
  function render(preparation, parent) {
    const receipt = preparation.delivery?.acid_receipt;
    if (confirmedAcidReceipt !== receipt?.fingerprint) confirmedAcidReceipt = null;
    if (!receipt || !isCurrent()) return;
    const fieldset = document.createElement("fieldset");
    fieldset.id = "stockAcidReceipt";
    fieldset.append(textElement("legend", "C16.1 · " + t("stock.irrigationAcid")));
    const show = (label, value, key) => {
      const row = textElement("label", label + " ");
      const field = document.createElement("input");
      field.type = "text";
      field.readOnly = true;
      if (key) field.dataset.acidReceiptField = key;
      field.className = "input-field";
      field.value = value == null ? "—" : String(value);
      row.append(field);
      fieldset.append(row);
    };
    show("pH", receipt.target_ph);
    show(receipt.product?.chemical || t("stock.irrigationAcid"), receipt.product_name);
    show(t("stock.acidConcentration"), receipt.product?.concentration_wt_percent);
    show(t("stock.acidDensityOptional"), receipt.product?.density_g_ml);
    show(t("stock.carrierVolume") + " (L)", receipt.carrier_liters);
    show(t("stock.finalVolume") + " (L)", receipt.final_liters);
    show(industrialText(t, "Upstream dose (L)"), receipt.upstream_dose_liters, "upstream_dose_liters");
    show(industrialText(t, "Independent dose (L)"), receipt.independent_dose_liters, "independent_dose_liters");
    show(industrialText(t, "Water basis"), receipt.alkalinity_basis);
    show(t("stock.waterAlkalinity"), receipt.water_evidence?.alkalinity_mg_l_as_caco3);
    show(industrialText(t, "Source HCO3 (mg/L)"), receipt.source_water?.mg_per_l?.HCO3);
    show(industrialText(t, "Source CO3 (mg/L)"), receipt.source_water?.mg_per_l?.CO3);
    show(industrialText(t, "RO HCO3 (mg/L)"), receipt.source_water?.ro_mg_per_l?.HCO3);
    show(industrialText(t, "RO CO3 (mg/L)"), receipt.source_water?.ro_mg_per_l?.CO3);
    show(industrialText(t, "Route"), receipt.route, "route");
    show(industrialText(t, "Fingerprint of preparation"), receipt.preparation_fingerprint);
    show(industrialText(t, "Product fingerprint"), receipt.product_fingerprint);
    for (const [scope, treatment] of Object.entries(receipt.stock_treatments)) {
      show(scope + " · " + treatment.chemical + " " + industrialText(t, "stock preparation (mL)"), treatment.estimated_product_ml);
      show(scope + " · " + treatment.chemical + " " + industrialText(t, "delivered (mL)"), treatment.delivered_product_ml);
    }
    show(industrialText(t, "Fingerprint"), receipt.fingerprint, "fingerprint");
    const reasonLabel = reason => reason === "preparation_not_ready"
      ? t("industrial.warning.preparation_not_ready") : industrialText(t, reason, {}, { optional: true });
    const state = textElement("p", diagnosticLabel(t, "status", receipt.status)
      + (receipt.reasons.length ? " · " + receipt.reasons.map(reasonLabel).join(", ") : ""));
    state.setAttribute("role", "status");
    const confirm = textElement("button", industrialText(t, "Confirm prepared acid receipt"), "btn btn--outline");
    confirm.type = "button";
    confirm.id = "stockConfirmAcidReceipt";
    confirm.disabled = receipt.status !== "received" || confirmedAcidReceipt === receipt.fingerprint;
    confirm.addEventListener("click", async () => {
      if (!isCurrent() || getPlan() !== preparation || confirm.disabled) return;
      const version = requests.reserve();
      confirm.disabled = true;
      try {
        const response = await api.planStocks({
          recipe: getRecipe(), settings: preparation.settings, assess_chemistry: getChemistryEnabled(),
          acid_receipt_fingerprint: receipt.fingerprint,
        }, t("stock.failed"));
        if (!requests.isCurrent(version) || !isCurrent() || getPlan() !== preparation) return;
        if (response.delivery?.confirmed_acid_receipt_fingerprint !== receipt.fingerprint) throw new Error(t("stock.failed"));
        confirmedAcidReceipt = receipt.fingerprint;
        state.textContent = industrialText(t, "Confirmed · {fingerprint}", { fingerprint: receipt.fingerprint });
      } catch (error) {
        if (requests.isCurrent(version) && isCurrent() && getPlan() === preparation) {
          confirmedAcidReceipt = null;
          state.textContent = error.message;
          confirm.disabled = false;
        }
      }
    });
    if (confirmedAcidReceipt === receipt.fingerprint) state.textContent = industrialText(t, "Confirmed · {fingerprint}", { fingerprint: receipt.fingerprint });
    fieldset.append(state, confirm, textElement("p", t("stock.acidSafety"), "hint"));
    parent.append(fieldset);
  }
  return { render, confirmed: () => confirmedAcidReceipt, clear: () => { confirmedAcidReceipt = null; } };
}


export function appendAcidTransfer({ preparation, parent, api, t, textElement, notifications, onApplyAcidDoses, isCurrent }) {
  const treatments = Object.values(preparation.delivery?.manual_ph || {}).map((reading) => reading.water_treatment);
  treatments.push(preparation.delivery?.irrigation_acid);
  const amount = row => row.delivered_recipe_amount ?? row.delivered_product_ml;
  const rows = confirmedAcidRows(treatments);
  if (rows === null || !preparation.exportable) return;
  const button = textElement("button", t("stock.confirmAcidDoses"), "btn btn--outline");
  button.type = "button";
  button.id = "stockConfirmManualAcidDoses";
  button.addEventListener("click", async () => {
    if (!isCurrent() || button.disabled) return;
    button.disabled = true;
    try {
      const result = rows.length
        ? await api.registerAcidProducts({ products: rows.map((row) => row.product_declaration) }, t("errors.saveFailed"))
        : { names: [] };
      if (!isCurrent()) return;
      if (!Array.isArray(result.names) || result.names.length !== rows.length) throw new Error(t("stock.failed"));
      const doses = {};
      result.names.forEach((name, index) => { doses[name] = (doses[name] || 0) + amount(rows[index]); });
      await onApplyAcidDoses(doses, isCurrent, preparation.settings);
    } catch (error) {
      notifications.reportError(error, t("errors.saveFailed"));
    } finally {
      button.disabled = false;
    }
  });
  parent.append(button);
}
