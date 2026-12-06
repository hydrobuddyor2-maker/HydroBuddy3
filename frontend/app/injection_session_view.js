import { createAcidFeedbackView, acidSensorInputs } from "./acid_feedback_view.js";
import { panelRequestStatus, receiptProbeControls } from "./industrial_receipt_view.js";
import { parseAssayInput } from "./formatting.js";

import { diagnosticLabel, diagnosticWarning, industrialText, industrialError } from "./industrial_display.js";
function appendIndustrialEvidence(section, report, textElement, t) {
  const observations = Object.entries(report.mode_review.process_observations || {});
  if (observations.length) {
    const table = document.createElement("table");
    table.id = "stockIndependentObservations";
    table.append(textElement("caption", industrialText(t, "Independent sensor observations")));
    const head = document.createElement("tr");
    for (const name of ["Sensor", "Value", "Unit", "Quality", "Age (s)", "Time source", "Status"]) {
      head.append(textElement("th", industrialText(t, name)));
    }
    table.append(head);
    for (const [name, item] of observations) {
      const row = document.createElement("tr");
      for (const value of [diagnosticLabel(t, "sensor", name), item.value, item.unit, industrialText(t, item.quality), item.age_s, industrialText(t, item.sample_time_source), industrialText(t, item.status)]) {
        row.append(textElement("td", String(value ?? "—")));
      }
      table.append(row);
    }
    section.append(table);
  }
  const correction = report.mode_review.ec_adjustment;
  if (correction) {
    section.append(textElement("p", "EC · " + industrialText(t, correction.decision) + " · " + correction.previous_multiplier
      + " → " + correction.multiplier + " · " + correction.corrected_final_flow_l_per_h + " L/h"));
    for (const [key, item] of Object.entries(correction.session_budget || {})) {
      section.append(textElement("p", industrialText(t, "{channel} · delivered {delivered} L · projected {projected} L · limit {limit} L", {
        channel: key, delivered: item.delivered_liters, projected: item.projected_total_liters, limit: item.maximum_total_liters,
      })));
    }
  }
  if (report.stop_reasons?.length) {
    const reasons = document.createElement("ul");
    reasons.setAttribute("role", "alert");
    for (const reason of report.stop_reasons) reasons.append(textElement("li", diagnosticWarning(t, reason)));
    section.append(reasons);
  }
  const temperature = report.mode_review.water_temperature;
  if (temperature) section.append(textElement("p", t("stock.industrialTemperature", {
    temperature: temperature.measured_c ?? "—", estimate: temperature.estimated_ec_mS_cm ?? "—", status: industrialText(t, temperature.status),
  })));
  const review = report.mode_review.acid_pump_review;
  if (review) section.append(textElement("p", industrialText(t, "Acid pump diagnostic: ") + industrialText(t, review.status)
    + " · " + review.reasons.map(reason => diagnosticWarning(t, reason)).join(" ") + industrialText(t, " · no hardware command")));
  const evidence = review?.sensor_evidence;
  if (evidence) section.append(textElement("p", industrialText(t, "C16.3 sensor evidence: ") + industrialText(t, evidence.status)
    + " · " + evidence.reasons.map(reason => diagnosticWarning(t, reason)).join(" ")));
  const capacity = review?.capacity_review;
  if (capacity) {
    section.append(textElement("p", "C16.2 · " + industrialText(t, capacity.status)
      + " · " + capacity.reasons.map(reason => diagnosticWarning(t, reason)).join(" ")));
    for (const [label, value] of [["Required flow (L/h)", capacity.nominal_flow_l_per_h],
      ["Planned acid (L)", capacity.planned_liters], ["Measured acid (L)", capacity.measured_liters],
      ["Remaining acid (L)", capacity.remaining_liters], ["Opening inventory (L)", capacity.opening_inventory_liters],
      ["Shared pump demand (L/h)", capacity.shared_required_l_per_h]]) {
      section.append(textElement("p", industrialText(t, label) + ": " + (value ?? "—")));
    }
    const candidate = capacity.proposal?.setpoint_review;
    if (candidate) section.append(textElement("p", industrialText(t, "Diagnostic calibrated setpoint: ") + candidate.value + " " + candidate.unit));
  }
  const acid = report.mode_review.industrial_readiness?.acid_handoff;
  if (acid) section.append(textElement("p", t("stock.industrialAcidHandoff", {
    status: industrialText(t, acid.status), nutrients: Object.entries(acid.nutrient_contribution_mg_per_l).map(([key, value]) => key + " " + value + " mg/L").join(", ") || "—",
  })));
}

function appendFixedSessionBudget(section, report, textElement, t) {
  const budget = report.mode_review.fixed_session_budget;
  if (budget) {
    const summary = document.createElement("table");
    summary.id = "stockSessionVolumeBudget";
    summary.append(textElement("caption", industrialText(t, "Volume per irrigation · {status}", { status: diagnosticLabel(t, "status", budget.delivery_status) })));
    const heading = document.createElement("tr");
    for (const label of ["Channel", "Target L", "Delivered L", "Remaining dose L"]) {
      heading.append(textElement("th", industrialText(t, label)));
    }
    summary.append(heading);
    for (const [key, item] of Object.entries(report.mode_review.fixed_session || {})) {
      const row = document.createElement("tr");
      for (const value of [key, item.target_liters, item.measured_liters, item.remaining_liters]) {
        row.append(textElement("td", String(value ?? "—")));
      }
      summary.append(row);
    }
    section.append(summary);
  }
}

function appendSessionChemistry(section, report, textElement, t) {
  const dual = report.mode_review.dual_ec;
  if (dual) section.append(textElement("p", industrialText(t, "EC at 25 °C · inlet: {inlet} · outlet: {outlet} · diagnostic difference: {difference} mS/cm", {
      inlet: dual.inlet_mS_cm ?? "—", outlet: dual.outlet_mS_cm ?? "—", difference: dual.difference_mS_cm ?? "—",
    })));
  const ph = report.mode_review.dual_ph;
  if (ph) section.append(textElement("p", industrialText(t, "pH · inlet: {inlet} · outlet: {outlet} · measurement only (C16 diagnostic)", {
      inlet: ph.inlet ?? "—", outlet: ph.outlet ?? "—",
    })));
  const ec = report.mode_review.ec;
  if (ec) section.append(textElement("p", industrialText(t, "EC at 25 °C · estimated: {estimate} · target: {target} · measured: {measured} · difference: {difference} mS/cm", {
      estimate: ec.expected_estimate_mS_cm ?? "—", target: ec.target_mS_cm ?? "—",
      measured: ec.measured_mS_cm ?? "—", difference: ec.difference_mS_cm ?? "—",
    }) + " · " + (ec.review_required || ec.coverage_review_required ? industrialText(t, "Review required") : industrialText(t, "Within tolerance"))));
}

function feedbackTable(report, textElement, t) {
  const section = document.createElement("section");
  section.id = "stockSessionFeedback";
  const feedback = report.feedback;
  if (!feedback) return section;
  section.append(textElement("p", industrialText(t, "Session {id} · {status} · {stability} · read only", {
    id: feedback.session_id, status: industrialText(t, feedback.status), stability: industrialText(t, feedback.stability),
  })));
  section.append(textElement("p", industrialText(t, "Consecutive observations: {count} · observed duration: {seconds} s", {
    count: feedback.consecutive_within_tolerance_samples ?? 0, seconds: feedback.observed_within_tolerance_duration_s ?? 0,
  })));
  const table = document.createElement("table");
  const header = document.createElement("tr");
  for (const name of ["Channel", "Target L/h", "Measured L/h", "Error %", "State", "Deviation s", "Volume m³", "Remaining L"]) {
    header.append(textElement("th", industrialText(t, name)));
  }
  table.append(header);
  for (const [channel, volume] of Object.entries(feedback.session_volumes)) {
    const row = document.createElement("tr");
    const comparison = feedback.channels[channel];
    for (const value of [channel, comparison?.target_l_per_h, comparison?.actual_l_per_h,
      comparison?.difference_percent, industrialText(t, comparison?.status ?? volume.counter_status), comparison?.observed_deviation_duration_s, volume.volume_m3,
      volume.remaining_inventory_liters]) {
      row.append(textElement("td", value == null ? "—" : String(value)));
    }
    table.append(row);
  }
  section.append(table);
  appendFixedSessionBudget(section, report, textElement, t);
  const consumption = document.createElement("details");
  consumption.id = "stockSessionConsumption";
  consumption.append(textElement("summary", industrialText(t, "Material use from counters and declared concentrations")));
  for (const [key, item] of Object.entries(report.session_material_amounts || {})) {
    consumption.append(textElement("p", key + " · " + industrialText(t, item.status)));
    for (const material of item.materials) {
      consumption.append(textElement("p", material.name + " · " + material.amount + " " + material.unit));
    }
  }
  section.append(consumption);
  appendIndustrialEvidence(section, report, textElement, t);
  appendSessionChemistry(section, report, textElement, t);
  return section;
}

function applyAcidReceipt(session, acidOnly, getConfirmedAcidReceipt) {
  delete session.acid_receipt_fingerprint;
  const fingerprint = getConfirmedAcidReceipt();
  if (acidOnly && fingerprint) session.acid_receipt_fingerprint = fingerprint;
}

function applyPanelIntent(session, acidOnly, panelRequest) {
  delete session.panel_intent;
  const intent = panelRequest.read();
  if (intent && !acidOnly) session.panel_intent = intent;
}

function applyPanelReceiptReference(session, useGateway, reference) {
  delete session.panel_receipt_reference;
  if (useGateway && reference && session.profile_fingerprint === reference.profile_fingerprint
      && session.session_id === reference.session_id) session.panel_receipt_reference = reference;
}

function preparedReference(report, previous) {
  const request = report.plc_panel_request?.request;
  if (request?.route === "ble") return request;
  return report.gateway_review?.panel_receipt_review?.matched ? null : previous;
}

function panelRequestFields(textElement, clear, t) {
  const section = document.createElement("details");
  section.id = "stockPLCPanelRequest";
  section.append(textElement("summary", t("industrial.form.panelTitle")));
  const route = document.createElement("select");
  for (const value of ["wired", "ble", "local"]) route.add(new window.Option(industrialText(t, value), value));
  const action = document.createElement("select");
  for (const value of ["claim", "release", "apply_recipe", "stop"]) action.add(new window.Option(industrialText(t, value), value));
  const enabled = document.createElement("input");
  enabled.type = "checkbox";
  const operator = document.createElement("input");
  const request = document.createElement("input");
  const revision = document.createElement("input");
  revision.inputMode = "numeric";
  for (const [field, id] of [[enabled, "Enable"], [route, "Route"], [action, "Action"], [operator, "Operator"], [request, "Id"], [revision, "Revision"]]) {
    field.id = "stockPLCRequest" + id;
  }
  for (const [label, field] of [[t("industrial.form.panelEnable"), enabled], [t("industrial.form.panelPath"), route], [t("industrial.form.panelAction"), action],
    [t("industrial.form.operator"), operator], [t("industrial.form.request"), request], [t("industrial.form.revision"), revision]]) {
    const row = textElement("label", label + " ");
    row.append(field);
    section.append(row);
    field.addEventListener("change", clear);
    field.addEventListener("input", clear);
  }
  section.append(textElement("p", t("industrial.form.panelHint"), "hint"));
  function readRevision() {
    const value = parseAssayInput(revision.value);
    if (value === null || (Number.isSafeInteger(value) && value >= 0)) return value;
    throw new Error(t("industrial.invalidRevision"));
  }
  return { section, read: () => enabled.checked ? {
    route: route.value, action: action.value, operator_id: operator.value, request_id: request.value,
    expected_revision: readRevision(),
  } : null };
}

// Four C12 modes use a single existing session contract; controls only collect inputs.
function modeControls({ mode, t, textElement, clear }) {
  const panel = document.createElement("section");
  panel.id = "stockInjectionModeControls";
  const choices = document.createElement("div");
  choices.setAttribute("role", "group");
  choices.setAttribute("aria-label", t("stock.sessionMode"));
  const buttons = Array.from(mode.options, option => {
    const button = textElement("button", option.text, "btn btn--outline");
    button.type = "button";
    button.dataset.injectionMode = option.value;
    button.addEventListener("click", () => {
      mode.value = option.value;
      mode.dispatchEvent(new Event("change"));
    });
    choices.append(button);
    return button;
  });
  const ec = document.createElement("fieldset");
  ec.append(textElement("legend", t("industrial.form.ecStandard")));
  const fields = {};
  function addNumber(parent, key, caption) {
    const field = document.createElement("input");
    field.inputMode = "decimal";
    field.className = "input-field";
    field.id = "stockMode_" + key;
    field.addEventListener("input", clear);
    const label = textElement("label", caption + " ");
    label.append(field);
    parent.append(label);
    fields[key] = field;
  }
  addNumber(ec, "ec_target_mS_cm", t("industrial.form.ecTarget"));
  addNumber(ec, "ec_tolerance_mS_cm", t("industrial.form.ecTolerance"));
  addNumber(ec, "ec_inlet_reference_mS_cm", t("industrial.form.ecInlet"));
  addNumber(ec, "ec_inlet_max_deviation_mS_cm", t("industrial.form.ecInletDeviation"));
  for (const side of ["inlet", "outlet"]) {
    for (const bound of ["minimum", "maximum"]) {
      addNumber(ec, side + "_" + bound, industrialText(t, side + " EC " + bound));
    }
  }
  const policyEnabled = document.createElement("input");
  policyEnabled.type = "checkbox";
  policyEnabled.id = "stockModeEcAdjustment";
  const policyLabel = textElement("label", t("industrial.form.correction"));
  policyLabel.append(policyEnabled);
  ec.append(policyLabel);
  const policy = document.createElement("fieldset");
  const specifications = [
    ["sensitivity_mS_cm_per_multiplier", t("industrial.form.sensitivity")],
    ["minimum_multiplier", t("industrial.form.scaleMin")], ["maximum_multiplier", t("industrial.form.scaleMax")],
    ["maximum_step", t("industrial.form.largestStep")], ["maximum_rate_per_s", t("industrial.form.largestRate")],
    ["mixing_delay_s", t("industrial.form.mixingDelay")], ["previous_multiplier", t("industrial.form.lastMultiplier")],
    ["last_change_at_s", t("industrial.form.changeTime")],
  ];
  for (const [key, caption] of specifications) addNumber(policy, key, caption);
  const bounds = document.createElement("fieldset");
  bounds.append(textElement("legend", t("industrial.form.ecLimits")));
  const add = textElement("button", t("industrial.form.addLimit"), "btn btn--outline");
  add.type = "button";
  add.id = "stockModeAddNutrientLimit";
  const rows = new Set();
  let nextLimitRow = 0;
  add.addEventListener("click", () => {
    const rowId = nextLimitRow++;
    const row = document.createElement("div");
    const inputs = [t("industrial.form.nutrientForm"), t("solver.nutrientMinimum"), t("solver.nutrientMaximum")].map((label, index) => {
      const box = textElement("label", label + " ");
      const field = document.createElement("input");
      field.id = "stockModeNutrientLimit-" + rowId + "-" + ["element", "minimum", "maximum"][index];
      if (index) field.inputMode = "decimal";
      else field.placeholder = "K, Ca, N_NO3, …";
      field.addEventListener("input", clear);
      box.append(field);
      row.append(box);
      return field;
    });
    const remove = textElement("button", t("industrial.form.removeLimit"), "btn btn--outline");
    remove.type = "button";
    remove.id = "stockModeRemoveNutrientLimit-" + rowId;
    remove.addEventListener("click", () => { rows.delete(inputs); row.remove(); clear(); });
    row.append(remove);
    bounds.append(row);
    rows.add(inputs);
    clear();
  });
  bounds.append(add);
  policy.append(bounds);
  function nutrientLimits(imported) {
    const result = new Map(Object.entries(imported || {}));
    const seen = new Set();
    for (const [element, low, high] of rows) {
      const key = element.value.trim();
      const minimum = parseAssayInput(low.value);
      const maximum = parseAssayInput(high.value);
      if (!key || seen.has(key) || Number.isNaN(minimum) || Number.isNaN(maximum) || (minimum === null && maximum === null)) {
        throw new Error("Supply a unique nutrient and at least one valid limit");
      }
      seen.add(key);
      const limit = { ...result.get(key) };
      if (minimum !== null) limit.minimum = Math.max(limit.minimum ?? 0, minimum);
      if (maximum !== null) limit.maximum = Math.min(limit.maximum ?? Infinity, maximum);
      if ((minimum ?? 0) < 0 || (limit.minimum ?? 0) > (limit.maximum ?? Infinity)) {
        throw new Error("Conflicting nutrient limits · " + key);
      }
      result.set(key, limit);
    }
    return Object.fromEntries(result);
  }
  const inherit = document.createElement("input");
  inherit.type = "checkbox";
  inherit.id = "stockModeUseImportedCorrection";
  inherit.checked = true;
  const inheritLabel = textElement("label", industrialText(t, "Use correction policy from session when present "));
  inheritLabel.append(inherit);
  ec.append(inheritLabel);
  inherit.addEventListener("change", clear);
  policyEnabled.addEventListener("change", () => {
    inherit.checked = false;
    inherit.disabled = policyEnabled.checked;
    policy.hidden = !policyEnabled.checked;
    clear();
  });
  policy.hidden = true;
  ec.append(policy);
  panel.append(choices, ec);
  function refresh() {
    for (const button of buttons) button.setAttribute("aria-pressed", String(button.dataset.injectionMode === mode.value));
    ec.hidden = !["target_ec", "hybrid"].includes(mode.value);
  }
  function numeric(key) {
    const raw = fields[key].value.trim();
    const value = parseAssayInput(raw);
    if (!raw || !Number.isFinite(value)) throw new Error("Missing or invalid " + key);
    return value;
  }
  function apply(settings) {
    if (ec.hidden) {
      delete settings.ec_adjustment;
      return;
    }
    delete settings.channel_targets;
    for (const side of ["inlet", "outlet"]) {
      const low = side + "_minimum";
      const high = side + "_maximum";
      if (!fields[low].value && !fields[high].value) continue;
      const minimum = numeric(low);
      const maximum = numeric(high);
      if (minimum < 0 || maximum <= minimum) throw new Error("Invalid " + side + " EC limits");
      const key = "ec_" + side + "_limit";
      const prior = settings[key];
      if (prior && (minimum < prior.minimum || maximum > prior.maximum)) {
        throw new Error("EC range exceeds approved " + side + " limits");
      }
      settings[key] = { minimum, maximum };
    }
    for (const key of ["ec_target_mS_cm", "ec_tolerance_mS_cm", "ec_inlet_reference_mS_cm", "ec_inlet_max_deviation_mS_cm"]) {
      if (fields[key].value.trim()) settings[key] = numeric(key);
    }
    if (policyEnabled.checked) {
      settings.ec_adjustment = { ...settings.ec_adjustment };
      if (rows.size) settings.ec_adjustment.nutrient_bounds_mg_per_l =
        nutrientLimits(settings.ec_adjustment.nutrient_bounds_mg_per_l);
      for (const [key] of specifications) {
        if (key === "maximum_rate_per_s" && !fields[key].value.trim()) continue;
        settings.ec_adjustment[key] = numeric(key);
      }
    } else if (!inherit.checked) delete settings.ec_adjustment;
  }
  refresh();
  return { panel, refresh, apply };
}

// Build a SessionPreviewSettings input. Validation, calibration and decisions stay in the core.
function observationForm({ textElement, clear, input, getEquipment, channels, direct, t }) {
  const panel = document.createElement("section");
  panel.id = "stockObservationForm";
  const fields = new Map();
  function field(parent, id, label, type = "number") {
    const box = textElement("label", label + " ");
    const control = document.createElement("input");
    control.type = type === "number" ? "text" : type;
    control.id = "stockObservation_" + id;
    if (type === "number") control.inputMode = "decimal";
    if (type !== "checkbox") control.className = "input-field";
    control.addEventListener("input", clear);
    box.append(control);
    parent.append(box);
    fields.set(id, control);
    return control;
  }
  const enabled = field(panel, "enabled", t("industrial.form.enterObservations"), "checkbox");
  const body = document.createElement("fieldset");
  body.hidden = true;
  enabled.addEventListener("change", () => {
    body.hidden = !enabled.checked;
    input.hidden = enabled.checked;
    clear();
  });
  panel.append(body);
  body.append(textElement("legend", t("industrial.form.observations")));
  field(body, "session_id", t("industrial.form.sessionId"), "text");
  for (const [id, label] of [
    ["evaluated_at_s", t("industrial.form.reviewTime")], ["sampled_at_s", t("industrial.form.sampleTime")],
    ["max_sample_age_s", t("industrial.form.maximumAge")], ["max_channel_skew_s", t("industrial.form.maximumDifference")],
    ["max_observation_gap_s", industrialText(t, "Maximum trace gap (s)")],
    ["minimum_main_flow_m3_h", t("industrial.form.minimumFlow")], ["tolerance_percent", t("industrial.form.flowTolerance")],
  ]) field(body, id, label);
  field(body, "communication", t("industrial.form.connectionOk"), "checkbox");
  field(body, "released", t("industrial.form.stopReleased"), "checkbox");
  field(body, "dual", t("industrial.form.requireBothEc"), "checkbox");
  body.append(textElement("p", t("industrial.form.observationsHint")));
  const meters = [...new Set(["main", ...channels, ..."ABCDEFGHIJKL", "direct"])];
  for (const key of meters) {
    const group = document.createElement("details");
    group.append(textElement("summary", industrialText(t, "Meter · ") + key));
    field(group, key + "_raw", t("industrial.form.rawReading"));
    field(group, key + "_time", t("industrial.form.observationTime"));
    field(group, key + "_good", t("industrial.form.readingQuality"), "checkbox");
    field(group, key + "_epoch", t("industrial.form.counterEpoch"), "text");
    for (const name of ["start", "previous", "current"]) field(group, key + "_" + name, industrialText(t, name + " pulse count"));
    body.append(group);
  }
  const sensors = { ec_inlet: "mS/cm", ec: "mS/cm", ph_inlet: "pH", ph: "pH",
    temperature_inlet: "°C", temperature: "°C", pressure: "bar", level: "L" };
  for (const [key, unit] of Object.entries(sensors)) {
    const group = document.createElement("details");
    const label = diagnosticLabel(t, "sensor", key);
    group.append(textElement("summary", label + " · " + unit + (key.startsWith("ec") ? " " + industrialText(t, "at 25 °C") : "")));
    field(group, key + "_value", t("industrial.form.observation"));
    field(group, key + "_time", t("industrial.form.observationTime"));
    field(group, key + "_valid", t("industrial.form.readingQuality"), "checkbox");
    field(group, key + "_min", t("industrial.form.approvedMin"));
    field(group, key + "_max", t("industrial.form.approvedMax"));
    body.append(group);
  }
  function raw(id) { return fields.get(id).value.trim(); }
  function required(id) {
    const value = raw(id);
    if (!value) throw new Error("Missing " + id);
    return value;
  }
  function number(id) {
    const value = parseAssayInput(required(id));
    if (!Number.isFinite(value)) throw new Error("Invalid " + id);
    return value;
  }
  const checked = id => fields.get(id).checked;
  const observationTime = key => raw(key + "_time") ? number(key + "_time") : number("sampled_at_s");
  let boundProfile = null;
  function read(gateway) {
    const equipment = getEquipment();
    if (!equipment?.profile) throw new Error("Select and save a calibrated equipment profile first");
    const identity = JSON.stringify(equipment.profile);
    if (boundProfile !== null && boundProfile !== identity) {
      throw new Error("Equipment changed. Clear the observation form before entering new readings.");
    }
    boundProfile = identity;
    const mode_settings = { require_dual_ec: checked("dual") };
    const session = {
      session_id: required("session_id"), evaluated_at_s: gateway ? Date.now() / 1000 : number("evaluated_at_s"),
      max_sample_age_s: number("max_sample_age_s"), max_channel_skew_s: number("max_channel_skew_s"),
      minimum_main_flow_m3_h: number("minimum_main_flow_m3_h"), tolerance_percent: number("tolerance_percent"),
      communication_ok: checked("communication"), previous_stop_latched: !checked("released"),
      main_flow_basis: direct ? "final" : "carrier", pumps: equipment.pumps, mode_settings,
      simultaneous_max_flow_l_per_h: equipment.capacity ?? null,
      samples: {}, counter_baselines: {}, previous_counters: {},
    };
    if (raw("max_observation_gap_s")) {
      const gap = number("max_observation_gap_s");
      if (gap <= 0) throw new Error("Invalid max_observation_gap_s");
      session.max_observation_gap_s = gap;
    }
    for (const key of meters) {
      const unit = equipment.profile.flowmeters?.[key]?.raw_unit;
      if (!gateway && raw(key + "_raw")) {
        if (!unit) throw new Error("Missing meter calibration · " + key);
        session.samples[key] = { raw: number(key + "_raw"), raw_unit: unit,
          quality: checked(key + "_good") ? "good" : "unknown",
          sampled_at_s: observationTime(key) };
      }
      if (["epoch", "start", "previous", "current"].some(name => raw(key + "_" + name))) {
        const epoch = required(key + "_epoch");
        function counter(name) {
          const count = number(key + "_" + name);
          if (!Number.isSafeInteger(count) || count < 0) throw new Error("Invalid pulse count · " + key);
          return { epoch, count };
        }
        session.counter_baselines[key] = counter("start");
        session.previous_counters[key] = counter("previous");
        if (session.samples[key]) session.samples[key].counter = counter("current");
        else if (!gateway && raw(key + "_current")) throw new Error("Missing raw reading · " + key);
      }
    }
    for (const [key, unit] of Object.entries(sensors)) {
      if (!gateway && raw(key + "_value")) {
        mode_settings[key + "_reading"] = {
          unit, value: number(key + "_value"), quality: checked(key + "_valid") ? "good" : "unknown",
          sampled_at_s: observationTime(key),
          ...(key.startsWith("ec") ? { temperature_basis_c: 25 } : {}),
        };
      }
      if (raw(key + "_min") || raw(key + "_max")) {
        mode_settings[(key === "ec" ? "ec_outlet" : key) + "_limit"] = {
          minimum: number(key + "_min"), maximum: number(key + "_max"),
        };
      }
    }
    return { session, profile: equipment.profile };
  }
  const reset = textElement("button", industrialText(t, "Clear entered observations"), "btn btn--outline");
  reset.type = "button";
  reset.id = "stockObservationReset";
  reset.addEventListener("click", () => {
    for (const control of fields.values()) {
      if (control === enabled) continue;
      if (control.type === "checkbox") control.checked = false;
      else control.value = "";
    }
    boundProfile = null;
    clear();
  });
  body.append(reset);
  return { panel, enabled, read };
}

export function createSessionPreviewView({ getEquipment = () => null, direct = false, api, t, textElement, activeTankIds = [], getPayload, isCurrent, requestGate, notifications, getConfirmedAcidReceipt = () => null }) {
  const panel = document.createElement("details");
  panel.id = "stockSessionPreview";
  const mode = document.createElement("select");
  mode.id = "stockSessionMode";
  for (const value of ["proportional", "fixed_session", "target_ec", "hybrid"]) {
    mode.add(new window.Option(t("stock.sessionMode." + value), value));
  }
  const label = textElement("label", t("stock.sessionMode") + " ");
  label.append(mode);
  const input = document.createElement("textarea");
  input.id = "stockSessionInput";
  input.className = "input-field";
  input.rows = 10;
  input.setAttribute("aria-label", t("stock.sessionInput"));
  input.placeholder = t("stock.sessionInput");
  const calculate = textElement("button", t("stock.sessionCalculate"), "btn btn--outline");
  calculate.type = "button";
  calculate.id = "stockSessionCalculate";
  const industrial = textElement("button", t("industrial.review"), "btn btn--outline");
  industrial.type = "button";
  industrial.id = "stockIndustrialReview";
  const acidReview = textElement("button", t("industrial.reviewAcid"), "btn btn--outline");
  acidReview.type = "button";
  acidReview.id = "stockAcidPumpReview";
  const output = textElement("section", "");
  output.id = "stockSessionResult";
  const clear = () => {
    requestGate.invalidate();
    output.replaceChildren();
    industrialFingerprint = null;
    pendingFingerprint = null;
    confirmIndustrial.disabled = true;
  };
  const panelRequest = panelRequestFields(textElement, clear, t);
  const observations = observationForm({ textElement, clear, input, getEquipment,
    channels: direct ? ["direct"] : activeTankIds, direct, t });
  const methodControls = modeControls({ mode, t, textElement, clear });
  const gatewayButton = textElement("button", t("stock.gatewayUsePreview"), "btn btn--outline");
  gatewayButton.type = "button";
  gatewayButton.id = "stockSessionUseGateway";
  gatewayButton.disabled = true;
  const leaveGateway = textElement("button", t("industrial.returnEntered"), "btn btn--outline");
  leaveGateway.type = "button";
  leaveGateway.id = "stockSessionLeaveGateway";
  leaveGateway.hidden = true;
  leaveGateway.addEventListener("click", () => {
    useGateway = false;
    leaveGateway.hidden = true;
    gatewayStatus.textContent = "";
    clear();
  });
  const gatewayStatus = textElement("p", "");
  gatewayStatus.setAttribute("role", "status");
  let snapshot = null;
  let lastPanelReference = null;
  let useGateway = false;
  let industrialFingerprint = null;
  const confirmIndustrial = textElement("button", t("industrial.confirm"), "btn btn--outline");
  confirmIndustrial.type = "button";
  confirmIndustrial.id = "stockIndustrialConfirm";
  confirmIndustrial.disabled = true;
  let pendingFingerprint = null;
  confirmIndustrial.addEventListener("click", () => {
    if (!pendingFingerprint || !isCurrent()) return;
    industrialFingerprint = pendingFingerprint;
    review(true);
  });
  function setGatewaySnapshot(value) {
    snapshot = value;
    useGateway = false;
    leaveGateway.hidden = true;
    gatewayButton.disabled = !value;
    gatewayStatus.textContent = "";
    clear();
  }
  gatewayButton.addEventListener("click", () => {
    if (!snapshot || !isCurrent()) return;
    useGateway = true;
    leaveGateway.hidden = false;
    gatewayStatus.textContent = t("stock.gatewayPreviewSelected");
    clear();
  });
  const targetLabel = textElement("div", "");
  targetLabel.id = "stockSessionChannelTargets";
  const targetCaption = textElement("span", "");
  const channelFields = document.createElement("span");
  targetLabel.append(targetCaption, channelFields);
  const drafts = new Map();
  let displayedMode = null;
  function refreshTargets() {
    if (displayedMode) {
      drafts.set(displayedMode, new Map(Array.from(channelFields.querySelectorAll("input"),
        field => [field.dataset.channel, field.value])));
    }
    displayedMode = mode.value;
    const tanks = activeTankIds;
    targetLabel.hidden = tanks.length === 0 || !["proportional", "fixed_session"].includes(mode.value);
    targetCaption.textContent = mode.value === "fixed_session" ? t("industrial.fixedTargets") : t("industrial.ratioTargets");
    channelFields.replaceChildren();
    for (const tank of tanks) {
      const field = document.createElement("input");
      field.inputMode = "decimal";
      field.dataset.channel = tank;
      field.id = "stockSessionTarget-" + mode.value + "-" + tank;
      field.placeholder = t("industrial.useRecipe");
      field.value = drafts.get(displayedMode)?.get(tank) ?? "";
      field.setAttribute("aria-label", tank + " · " + targetCaption.textContent);
      field.addEventListener("input", clear);
      const caption = textElement("label", tank + " ");
      caption.append(field);
      channelFields.append(caption);
    }
  }
  refreshTargets();
  mode.addEventListener("change", () => { refreshTargets(); methodControls.refresh(); clear(); });
  input.addEventListener("input", clear);
  async function readSession(version) {
    const manual = observations.enabled.checked ? observations.read(useGateway && snapshot) : null;
    const session = manual ? manual.session : JSON.parse(input.value);
    if (manual) {
      const validated = await api.validateEquipmentProfile(manual.profile, t("stock.failed"));
      if (!requestGate.isCurrent(version) || !isCurrent()) return;
      session.profile = validated.profile;
      session.profile_fingerprint = validated.fingerprint;
      if (useGateway && snapshot && snapshot.fingerprint !== validated.fingerprint) {
        throw new Error(t("industrial.gatewayMismatch"));
      }
    }
    if (!session || typeof session !== "object" || Array.isArray(session)) throw new Error(t("stock.sessionInput"));
    if (useGateway && snapshot) {
      delete session.samples;
      session.profile = snapshot.profile;
      session.profile_fingerprint = snapshot.fingerprint;
      session.gateway_frame = snapshot.frame;
      session.gateway_proof = snapshot.proof;
      session.gateway_previous = snapshot.previous;
      session.evaluated_at_s = Date.now() / 1000;
    }
    return session;
  }

  function applySelectedMode(session, industrialReview, acidOnly) {
    const importedMode = session.mode_settings?.mode ?? "proportional";
    if (importedMode !== mode.value && session.mode_settings) {
      // L per irrigation and L per cubic metre cannot be interchanged.
      delete session.mode_settings.channel_targets;
    }
    session.mode_settings = { ...session.mode_settings, mode: mode.value, industrial_review: industrialReview, acid_review: acidOnly };
    methodControls.apply(session.mode_settings);
    if (!targetLabel.hidden) {
      const inputs = Array.from(channelFields.querySelectorAll("input"));
      for (const field of inputs) {
        if (field.value.trim() && !(parseAssayInput(field.value) > 0)) {
          throw new Error(targetCaption.textContent + " · " + field.dataset.channel);
        }
      }
      const entries = inputs.filter(field => field.value.trim() !== "");
      if (entries.length && entries.length !== inputs.length) {
        throw new Error(t("industrial.incompleteTargets"));
      }
      if (entries.length) session.mode_settings.channel_targets = Object.fromEntries(entries.map((field) => [field.dataset.channel, parseAssayInput(field.value)]));
    }
  }

  function renderSessionResult(report, session, version) {
    const state = textElement("p", t(report.stop_required ? "stock.sessionStop" : "stock.sessionReviewed"));
    state.id = "stockSessionState";
    const details = document.createElement("details");
    const data = textElement("pre", JSON.stringify(report, null, 2));
    details.append(textElement("summary", t("industrial.readinessDetails")), data);
    data.dir = "ltr";
    data.style.whiteSpace = "pre-wrap";
    data.style.overflowWrap = "anywhere";
    const copy = textElement("button", t("stock.sessionCopy"), "btn btn--outline");
    copy.type = "button";
    copy.id = "stockSessionCopyReport";
    copy.addEventListener("click", async () => {
      if (!requestGate.isCurrent(version) || !isCurrent()) return;
      try { await notifications.copyText(JSON.stringify(report, null, 2)); }
      catch (error) { notifications.reportError(error, t("errors.copyFailed")); }
    });
    lastPanelReference = preparedReference(report, lastPanelReference);
    const readiness = report.mode_review.industrial_readiness;
    pendingFingerprint = readiness?.contract?.fingerprint ?? null;
    confirmIndustrial.disabled = !pendingFingerprint || readiness.contract_confirmed;
    const summary = readiness ? textElement("p", readiness.status === "blocked"
      ? t("industrial.blocked", { reasons: readiness.reasons.map(reason => diagnosticWarning(t, reason)).join(" ") })
      : t("industrial.reviewed")) : null;
    if (summary) summary.id = "stockIndustrialReadiness";
    output.replaceChildren(state, ...(summary ? [summary] : []), ...panelRequestStatus(report, textElement, t),
      ...receiptProbeControls({ report, profile: session.profile, api, textElement, t,
        current: () => requestGate.isCurrent(version) && isCurrent() }),
      ...receiptProbeControls({ report, profile: session.profile, api, textElement, t, simulation: true,
        current: () => requestGate.isCurrent(version) && isCurrent() }),
      feedbackTable(report, textElement, t), details, copy);
  }

  async function review(industrialReview, acidOnly = false) {
    if (!isCurrent()) return;
    const version = requestGate.reserve();
    pendingFingerprint = null;
    confirmIndustrial.disabled = true;
    output.replaceChildren(textElement("p", t("status.loadingData")));
    try {
      const session = await readSession(version);
      if (!session || !requestGate.isCurrent(version) || !isCurrent()) return;
      applySelectedMode(session, industrialReview, acidOnly);
      applyAcidReceipt(session, acidOnly, getConfirmedAcidReceipt);
      applyPanelIntent(session, acidOnly, panelRequest);
      applyPanelReceiptReference(session, useGateway, lastPanelReference);
      delete session.industrial_contract_fingerprint;
      if (industrialReview && industrialFingerprint) session.industrial_contract_fingerprint = industrialFingerprint;
      const response = await api.planStocks({ ...getPayload(), session_preview: session }, t("stock.failed"));
      if (!requestGate.isCurrent(version) || !isCurrent()) return;
      const report = response.session_preview;
      if (!report || report.hardware_command !== false || report.live_measurement !== false) {
        throw new Error(t("stock.failed"));
      }
      renderSessionResult(report, session, version);
    } catch (error) {
      if (requestGate.isCurrent(version) && isCurrent()) output.replaceChildren(textElement("p", industrialError(t, error)));
    }
  }
  calculate.addEventListener("click", () => review(false));
  industrial.addEventListener("click", () => review(true));
  acidReview.addEventListener("click", () => review(false, true));
  panel.append(textElement("summary", t("stock.sessionPreview")), textElement("p", t("stock.sessionHint"), "hint"),
    label, methodControls.panel, targetLabel, observations.panel, input, gatewayButton, leaveGateway, gatewayStatus, panelRequest.section, calculate, industrial, acidReview, confirmIndustrial, output);
  return { panel, clear: () => setGatewaySnapshot(null), setGatewaySnapshot };
}


// Explicit operator-supplied observations for C16.2; no device read/write or synthetic samples.
export function createAcidCapacityForm({ api, t, textElement, getPayload, getProfile, getConfirmedAcidReceipt, isCurrent, requestGate, onReviewAcidReport, sessionStates }) {
  const panel = document.createElement("details");
  panel.id = "stockAcidCapacityForm";
  panel.append(textElement("summary", t("industrial.form.acidHydraulic")),
    textElement("p", t("industrial.form.acidHydraulicHint"), "hint"));
  const fields = {};
  const output = document.createElement("section");
  const confirm = textElement("button", t("industrial.form.confirmSnapshot"), "btn btn--outline");
  const review = textElement("button", t("industrial.form.reviewCapacity"), "btn btn--outline");
  const simulate = textElement("button", t("industrial.form.simulateAck"), "btn btn--outline");
  for (const button of [confirm, review, simulate]) button.type = "button";
  simulate.id = "stockAcidCapacitySimulate";
  review.id = "stockAcidCapacityCalculate";
  confirm.id = "stockAcidCapacityConfirm";
  let submitted = null;
  let proposal = null;
  let confirmed = false;
  function clear() {
    submitted = null;
    proposal = null;
    confirmed = false;
    confirm.disabled = true;
    simulate.disabled = true;
    output.replaceChildren();
    feedbackView?.clear();
  }
  let feedbackView;
  const specs = [
    ["session_id", t("industrial.form.sessionId"), "text"], ["epoch", t("industrial.form.counterEpoch"), "text"],
    ["sampled_at_s", t("industrial.form.sampleStamp"), "number"], ["evaluated_at_s", t("industrial.form.reviewStamp"), "number"],
    ["max_sample_age_s", t("industrial.form.maximumAge"), "number"], ["max_channel_skew_s", t("industrial.form.timeSkew"), "number"],
    ["minimum_main_flow_m3_h", t("industrial.form.minimumWater"), "number"], ["pressure", t("industrial.form.pressure"), "number"],
    ["main_raw", t("industrial.form.mainRaw"), "number"], ["acid_raw", t("industrial.form.acidRaw"), "number"],
    ["main_start", t("industrial.form.mainStart"), "number"], ["main_previous", t("industrial.form.mainPrevious"), "number"],
    ["main_count", t("industrial.form.mainCurrent"), "number"], ["acid_start", t("industrial.form.acidStart"), "number"],
    ["acid_previous", t("industrial.form.acidPrevious"), "number"], ["acid_count", t("industrial.form.acidCurrent"), "number"],
  ];
  for (const [key, caption, type] of specs) {
    const field = document.createElement("input");
    field.className = "input-field";
    field.dataset.acidCapacityField = key;
    if (type === "number") field.inputMode = "decimal";
    const label = textElement("label", caption + " ");
    label.append(field);
    field.addEventListener("input", () => { requestGate.invalidate(); clear(); });
    fields[key] = field;
    panel.append(label);
  }
  const communication = document.createElement("input");
  communication.type = "checkbox";
  communication.id = "stockAcidCapacityCommunication";
  communication.addEventListener("change", () => { requestGate.invalidate(); clear(); });
  const communicationLabel = textElement("label", industrialText(t, "Operator declares communication available for this diagnostic "));
  communicationLabel.append(communication);
  const quality = document.createElement("input");
  quality.type = "checkbox";
  quality.id = "stockAcidCapacityQuality";
  quality.addEventListener("change", () => { requestGate.invalidate(); clear(); });
  const qualityLabel = textElement("label", industrialText(t, "I confirm all supplied observations are good at the stated shared timestamp "));
  qualityLabel.append(quality);
  panel.append(communicationLabel, qualityLabel);
  const sensorInput = acidSensorInputs({ t, textElement, onChange: () => { requestGate.invalidate(); clear(); } });
  panel.append(sensorInput.panel);
  function number(key) {
    const raw = fields[key].value.trim();
    const value = parseAssayInput(raw);
    if (!raw || !Number.isFinite(value)) throw new Error("Missing or invalid " + key);
    return value;
  }
  function textValue(key) {
    const value = fields[key].value.trim();
    if (!value) throw new Error("Missing " + key);
    return value;
  }
  function sessionInput(profile, fingerprint, receipt) {
    const channel = profile.ph_reagent_channels?.acid;
    if (!channel || !profile.flowmeters?.main || !profile.flowmeters?.[channel]) {
      throw new Error("Select a profile with a dedicated calibrated acid channel and main meter");
    }
    const epoch = textValue("epoch");
    const timestamp = number("sampled_at_s");
    const counters = (suffix) => ({
      main: { epoch, count: number("main_" + suffix) },
      [channel]: { epoch, count: number("acid_" + suffix) },
    });
    const current = counters("count");
    const samples = Object.fromEntries([["main", "main"], [channel, "acid"]].map(([id, prefix]) => [
      id, { sampled_at_s: timestamp, quality: quality.checked ? "good" : "unknown", raw_unit: profile.flowmeters[id].raw_unit,
        raw: number(prefix + "_raw"), counter: current[id] },
    ]));
    const supplied = sensorInput.read(timestamp, quality.checked);
    if (supplied.level_reading) supplied.acid_level_channel = channel;
    return {
      session_id: textValue("session_id"), evaluated_at_s: number("evaluated_at_s"),
      max_sample_age_s: number("max_sample_age_s"), max_channel_skew_s: number("max_channel_skew_s"),
      minimum_main_flow_m3_h: number("minimum_main_flow_m3_h"), tolerance_percent: 0,
      communication_ok: communication.checked, previous_stop_latched: false,
      profile, profile_fingerprint: fingerprint, main_flow_basis: "carrier",
      acid_receipt_fingerprint: receipt, samples, counter_baselines: counters("start"),
      previous_counters: counters("previous"),
      mode_settings: { acid_review: true, ...supplied, pressure_reading: {
        sampled_at_s: timestamp, quality: quality.checked ? "good" : "unknown", value: number("pressure"), unit: "bar",
      } },
    };
  }
  function render(report) {
    const capacity = report.mode_review?.acid_pump_review?.capacity_review;
    if (!capacity || report.hardware_command !== false || capacity.execution_authorized !== false) throw new Error(t("stock.failed"));
    output.replaceChildren(textElement("p", industrialText(t, capacity.status) + " · " + capacity.reasons.map(reason => diagnosticWarning(t, reason)).join(" ")));
    for (const [label, value] of [["Required flow (L/h)", capacity.nominal_flow_l_per_h],
      ["Planned acid (L)", capacity.planned_liters], ["Remaining acid (L)", capacity.remaining_liters],
      ["Shared pump demand (L/h)", capacity.shared_required_l_per_h]]) {
      output.append(textElement("p", industrialText(t, label) + ": " + (value ?? "—")));
    }
    const point = capacity.proposal?.setpoint_review;
    if (point) output.append(textElement("p", industrialText(t, "Calibrated diagnostic: ") + point.value + " " + point.unit));
    proposal = capacity.proposal?.fingerprint ?? null;
    confirmed = capacity.diagnostic_confirmed === true;
    feedbackView?.clear();
    confirm.disabled = !proposal || capacity.diagnostic_confirmed;
    simulate.disabled = !capacity.diagnostic_confirmed;
  }
  function contextCurrent(profile, receipt, version) {
    return requestGate.isCurrent(version) && isCurrent() && getConfirmedAcidReceipt() === receipt
      && JSON.stringify(getProfile()) === JSON.stringify(profile);
  }
  async function submit(confirming = false) {
    if (!isCurrent()) return;
    const version = requestGate.reserve();
    const receipt = getConfirmedAcidReceipt();
    const profile = getProfile();
    review.disabled = true;
    confirm.disabled = true;
    simulate.disabled = true;
    try {
      if (!profile || !receipt) throw new Error("Select equipment and confirm the current C16.1 receipt first");
      const validated = await api.validateEquipmentProfile(profile, t("stock.failed"));
      if (!contextCurrent(profile, receipt, version)) return;
      if (confirming && (submitted?.profile_fingerprint !== validated.fingerprint
        || submitted?.acid_receipt_fingerprint !== receipt)) throw new Error("Equipment or receipt changed; review capacity again");
      const session = confirming ? { ...submitted, acid_capacity_fingerprint: proposal }
        : sessionInput(validated.profile, validated.fingerprint, receipt);
      const response = await api.planStocks({ ...getPayload(), session_preview: session }, t("stock.failed"));
      if (!contextCurrent(profile, receipt, version)) return;
      submitted = session;
      render(response.session_preview);
    } catch (error) {
      if (requestGate.isCurrent(version) && isCurrent()) {
        clear();
        output.append(textElement("p", industrialError(t, error)));
      }
    } finally {
      review.disabled = false;
    }
  }
  async function simulateAcknowledgement() {
    if (!submitted?.acid_capacity_fingerprint || !isCurrent()) return;
    const initial = submitted;
    const receipt = getConfirmedAcidReceipt();
    const profile = getProfile();
    const version = requestGate.reserve();
    simulate.disabled = true;
    review.disabled = true;
    try {
      if (!profile || initial.acid_receipt_fingerprint !== receipt) throw new Error("Review the current receipt and profile");
      const remaining = initial.max_sample_age_s - (initial.evaluated_at_s - number("sampled_at_s"));
      const interval = Math.min(1, remaining / 2);
      if (!(interval > 0)) throw new Error("A fresh observation is required for simulation");
      const trace = { initial, acid_capacity_only: true, max_step_gap_s: interval * 2,
        acknowledgement_timeout_s: interval * 2 };
      const payload = getPayload();
      const preview = await api.planStocks({ ...payload, session_trace: trace }, t("stock.failed"));
      if (!contextCurrent(profile, receipt, version)) return;
      const issued = preview.session_trace?.pending_proposal;
      if (!issued || issued.hardware_command !== false) throw new Error("Simulation proposal unavailable");
      const time = initial.evaluated_at_s + interval;
      const step = { evaluated_at_s: time, communication_ok: initial.communication_ok, samples: initial.samples,
        acknowledgement: { sequence: issued.sequence, fingerprint: issued.fingerprint, status: "accepted", acknowledged_at_s: time } };
      const result = await api.planStocks({ ...payload, session_trace: { ...trace, steps: [step] } }, t("stock.failed"));
      if (!contextCurrent(profile, receipt, version)) return;
      const simulation = result.session_trace;
      if (!simulation || simulation.hardware_command !== false || simulation.source !== "bounded_software_simulation"
        || simulation.stop_latched || simulation.history[1]?.acknowledgement !== "acknowledged") {
        throw new Error("Simulation acknowledgement failed");
      }
      output.append(textElement("p", industrialText(t, "Simulated ACK verified · no physical PLC acknowledgement")));
    } catch (error) {
      if (requestGate.isCurrent(version) && isCurrent()) output.append(textElement("p", industrialError(t, error)));
    } finally {
      review.disabled = false;
    }
  }
  review.addEventListener("click", () => submit());
  confirm.addEventListener("click", () => { if (submitted && proposal) submit(true); });
  simulate.addEventListener("click", simulateAcknowledgement);
  feedbackView = createAcidFeedbackView({ api, t, textElement, getPayload, requestGate,
    getInitial: () => confirmed && submitted?.acid_capacity_fingerprint ? submitted : null,
    getProfile, getConfirmedAcidReceipt,
    isCurrent, onReviewAcidReport, sessionStates,
  });
  panel.append(review, confirm, simulate, output, feedbackView.panel);
  clear();
  return { panel, clear };
}
