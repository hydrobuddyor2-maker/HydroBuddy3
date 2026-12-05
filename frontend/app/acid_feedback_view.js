import { industrialText, industrialError, diagnosticLabel, diagnosticWarning } from "./industrial_display.js";
import { parseAssayInput } from "./formatting.js";
import { createAcidReportView } from "./acid_report_view.js";

// C16.4 structured, explicitly supplied simulation observations; no physical writes.
const sensorNames = ["ph_inlet", "ph", "temperature_inlet", "temperature"];
const unit = name => name.startsWith("ph") ? "pH" : "°C";

function numberField(field) {
  const raw = field.value.trim();
  const value = parseAssayInput(raw);
  if (!raw || !Number.isFinite(value)) throw new Error("Missing or invalid " + field.dataset.acidFeedbackField);
  return value;
}

function fieldsPanel(textElement, parent, specs, onChange, t) {
  const fields = {};
  for (const [key, caption] of specs) {
    const field = document.createElement("input");
    field.inputMode = "decimal";
    field.className = "input-field";
    field.dataset.acidFeedbackField = key;
    field.addEventListener("input", onChange);
    const label = textElement("label", industrialText(t, caption) + " ");
    label.append(field);
    parent.append(label);
    fields[key] = field;
  }
  return fields;
}

export function acidSensorInputs({ textElement, onChange, t }) {
  const panel = document.createElement("details");
  panel.append(textElement("summary", t("industrial.form.fourSensors")));
  const specs = sensorNames.flatMap(name => [[name, diagnosticLabel(t, "sensor", name) + " (" + unit(name) + ")"],
    [name + "_min", diagnosticLabel(t, "sensor", name) + " · " + t("industrial.form.approvedMin")], [name + "_max", diagnosticLabel(t, "sensor", name) + " · " + t("industrial.form.approvedMax")]]);
  specs.push(["pressure_min", t("industrial.form.pressureMin")], ["pressure_max", t("industrial.form.pressureMax")],
    ["level", t("industrial.form.observedAcidLevel")], ["level_min", t("industrial.form.acidLevelMin")],
    ["level_max", t("industrial.form.acidLevelMax")]);
  const fields = fieldsPanel(textElement, panel, specs, onChange, t);
  function read(timestamp, good) {
    if (Object.values(fields).every(field => !field.value.trim())) return {};
    const readings = Object.fromEntries(sensorNames.flatMap(name => [
      [name + "_reading", { sampled_at_s: timestamp, quality: good ? "good" : "unknown", unit: unit(name), value: numberField(fields[name]) }],
      [name + "_limit", { minimum: numberField(fields[name + "_min"]), maximum: numberField(fields[name + "_max"]) }],
    ]));
    const protectionFields = ["pressure_min", "pressure_max", "level", "level_min", "level_max"];
    if (protectionFields.every(key => !fields[key].value.trim())) return readings;
    return { ...readings, pressure_limit: { minimum: numberField(fields.pressure_min), maximum: numberField(fields.pressure_max) },
      level_limit: { minimum: numberField(fields.level_min), maximum: numberField(fields.level_max) },
      level_reading: { sampled_at_s: timestamp, quality: good ? "good" : "unknown", unit: "L", value: numberField(fields.level) } };
  }
  return { panel, read };
}

export function createAcidFeedbackView({ api, t, textElement, getPayload, getInitial, getProfile, getConfirmedAcidReceipt, isCurrent, requestGate, onReviewAcidReport, sessionStates = new Map() }) {
  const panel = document.createElement("details");
  panel.id = "stockAcidFeedbackForm";
  panel.append(textElement("summary", t("industrial.form.acidFeedback")),
    textElement("p", industrialText(t, "Confirm the current capacity and four sensor observations first. Enter new observations at each step. No physical commands."), "hint"));
  const output = document.createElement("section");
  const start = textElement("button", t("industrial.form.startFeedback"), "btn btn--outline");
  const advance = textElement("button", t("industrial.form.nextObservation"), "btn btn--outline");
  start.type = advance.type = "button";
  start.id = "stockAcidFeedbackStart";
  advance.id = "stockAcidFeedbackAdvance";
  let trace = null;
  let result = null;
  let busy = false;
  const reportView = createAcidReportView(textElement, t, onReviewAcidReport);
  function clear() {
    trace = result = null;
    advance.disabled = true;
    output.replaceChildren();
    reportView.update(null);
  }
  const policySpecs = [["tolerance_ph", "pH tolerance"], ["mixing_delay_s", t("industrial.form.mixingDelay")],
    ["observation_window_s", "Simulated interval (s)"], ["maximum_fraction", "Maximum fraction of planned flow (0–1)"],
    ["maximum_step_fraction", "Maximum fraction step (0–1)"], ["outlet_minimum_ph", "Approved outlet pH minimum"],
    ["outlet_maximum_ph", "Approved outlet pH maximum"], ["max_step_gap_s", "Maximum trace gap (s)"],
    ["acknowledgement_timeout_s", "Simulated ACK timeout (s)"]];
  const policy = fieldsPanel(textElement, panel, policySpecs, () => { requestGate.invalidate(); clear(); }, t);
  const next = document.createElement("fieldset");
  next.append(textElement("legend", industrialText(t, "Next observation (manual simulation only)")));
  const nextSpecs = [["evaluated_at_s", "Evaluation time (s)"], ["sampled_at_s", "Shared sample time (s)"],
    ["main_raw", "Main meter raw reading"], ["acid_raw", "Acid meter raw reading"],
    ["main_count", "Main counter"], ["acid_count", "Acid counter"], ["pressure", "Pressure (bar)"], ["level", "Dedicated acid tank level (L)"],
    ...sensorNames.map(name => [name, diagnosticLabel(t, "sensor", name) + " (" + unit(name) + ")"])];
  const values = fieldsPanel(textElement, next, nextSpecs, () => requestGate.invalidate(), t);
  const checks = {};
  for (const [key, caption] of [["good", "All supplied readings have good quality"], ["communication", "Communication available in simulation"],
    ["ack", "Simulate acceptance of the pending numbered proposal"], ["emergency", "Simulated emergency stop"]]) {
    const check = document.createElement("input");
    check.type = "checkbox";
    check.addEventListener("change", () => requestGate.invalidate());
    const label = textElement("label", industrialText(t, caption) + " ");
    label.append(check);
    next.append(label);
    checks[key] = check;
  }
  function newTrace(initial) {
    const { max_step_gap_s, acknowledgement_timeout_s, ...acid_feedback } =
      Object.fromEntries(Object.entries(policy).map(([key, field]) => [key, numberField(field)]));
    return { initial, acid_capacity_only: true, acid_feedback, max_step_gap_s, acknowledgement_timeout_s, steps: [] };
  }
  function nextStep() {
    const initial = trace.initial;
    const channel = initial.profile.ph_reagent_channels.acid;
    const timestamp = numberField(values.sampled_at_s);
    const evaluated = numberField(values.evaluated_at_s);
    const quality = checks.good.checked ? "good" : "unknown";
    const samples = Object.fromEntries([["main", "main"], [channel, "acid"]].map(([id, name]) => [id, {
      sampled_at_s: timestamp, quality, raw_unit: initial.profile.flowmeters[id].raw_unit,
      raw: numberField(values[name + "_raw"]), counter: { epoch: initial.counter_baselines[id].epoch, count: numberField(values[name + "_count"]) },
    }]));
    const mode_readings = { ...initial.mode_settings };
    for (const name of [...sensorNames, "pressure", "level"]) mode_readings[name + "_reading"] = {
      sampled_at_s: timestamp, quality, unit: name === "pressure" ? "bar" : name === "level" ? "L" : unit(name), value: numberField(values[name]),
    };
    const step = { evaluated_at_s: evaluated, communication_ok: checks.communication.checked,
      emergency_stop: checks.emergency.checked, samples, mode_readings };
    if (checks.ack.checked) {
      const issued = result.pending_proposal;
      if (!issued) throw new Error("No pending simulation proposal");
      step.acknowledgement = { sequence: issued.sequence, fingerprint: issued.fingerprint, status: "accepted", acknowledged_at_s: evaluated };
    }
    return step;
  }
  function render() {
    output.replaceChildren(textElement("p", result.stop_latched ? industrialText(t, "Simulation stopped") : industrialText(t, "Simulation reviewed · no hardware command")));
    const pending = result.pending_proposal;
    if (pending) output.append(textElement("p", industrialText(t, "Pending simulation proposal #") + pending.sequence
      + " · " + pending.fingerprint + " · " + pending.acid_feedback.proposed_flow_l_per_h + " L/h"));
    output.append(textElement("p", industrialText(t, "Reserved simulated volume (L): ") + (result.acid_feedback_checkpoint?.reserved_liters ?? "—")));
    const protection = result.history.at(-1).report.mode_review.acid_protection;
    if (protection) output.append(textElement("p", "C16.5 · " + industrialText(t, protection.status) + " · " + protection.reasons.map(reason => diagnosticWarning(t, reason)).join(", ")));
    if (result.stop_latched) {
      output.append(textElement("p", industrialText(t, "Stopped. Review the fault and explicitly confirm a new simulation session ID. No hardware stop verified.")));
      output.append(textElement("p", result.history.at(-1).report.stop_reasons.map(reason => diagnosticWarning(t, reason)).join(", ")));
    }
    for (const entry of result.history) {
      const feedback = entry.report.mode_review.acid_feedback;
      if (!feedback) continue;
      output.append(textElement("p", entry.index + " · " + industrialText(t, feedback.status) + " · pH "
        + (feedback.outlet_ph ?? "—") + " · " + (feedback.estimated_interval_liters ?? "—")
        + " L · ACK " + industrialText(t, entry.acknowledgement) + " · " + feedback.reasons.map(reason => diagnosticWarning(t, reason)).join(", ")));
    }
    advance.disabled = busy || result.stop_latched || trace.steps.length >= 100;
    checks.ack.checked = false;
  }
  function refreshAdvance() {
    // A stale response must not be applied, but editing during a pending
    // request must not permanently disable a still-current simulation.
    advance.disabled = !isCurrent() || !trace || trace.initial !== getInitial()
      || getConfirmedAcidReceipt() !== trace.initial.acid_receipt_fingerprint
      || !result || result.stop_latched || trace.steps.length >= 100;
  }

  async function submit(continuing) {
    if (busy) return;
    const initial = getInitial();
    if (!initial || !isCurrent()) {
      clear();
      output.append(textElement("p", industrialText(t, "Confirm the current capacity first")));
      return;
    }
    const version = requestGate.reserve();
    busy = true;
    start.disabled = advance.disabled = true;
    try {
      if (sessionStates.get(initial.session_id) === "stopped") throw new Error("Stopped simulation: use a new confirmed session ID after review");
      if (!continuing && sessionStates.has(initial.session_id)) {
        throw new Error("Simulation already started: continue the existing trace or confirm a new session ID");
      }
      if (initial.gateway_frame) throw new Error("This form accepts manual simulation observations only");
      const profile = getProfile();
      if (!profile || getConfirmedAcidReceipt() !== initial.acid_receipt_fingerprint) {
        clear();
        throw new Error("Equipment or receipt changed; review capacity again");
      }
      const validated = await api.validateEquipmentProfile(profile, t("stock.failed"));
      const contextCurrent = () => requestGate.isCurrent(version) && isCurrent() && getInitial() === initial
        && getConfirmedAcidReceipt() === initial.acid_receipt_fingerprint
        && JSON.stringify(getProfile()) === JSON.stringify(profile);
      if (!contextCurrent()) return;
      if (validated.fingerprint !== initial.profile_fingerprint || (continuing && trace?.initial !== initial)) {
        clear();
        throw new Error("Equipment or initial observation changed; review capacity again");
      }
      const candidate = continuing ? { ...trace, steps: [...trace.steps, nextStep()] } : newTrace(initial);
      const response = await api.planStocks({ ...getPayload(), session_trace: candidate }, t("stock.failed"));
      if (!contextCurrent()) return;
      const simulation = response.session_trace;
      if (!simulation || simulation.hardware_command !== false || simulation.source !== "bounded_software_simulation") {
        throw new Error(t("stock.failed"));
      }
      trace = candidate;
      result = simulation;
      sessionStates.set(initial.session_id, simulation.stop_latched ? "stopped" : "started");
      render();
      reportView.update(simulation.acid_report);
    } catch (error) {
      if (requestGate.isCurrent(version) && isCurrent()) {
        output.append(textElement("p", industrialError(t, error)));
        advance.disabled = !trace || result?.stop_latched;
      }
    } finally {
      busy = false;
      start.disabled = false;
      refreshAdvance();
    }
  }
  start.addEventListener("click", () => submit(false));
  advance.addEventListener("click", () => submit(true));
  panel.append(start, next, advance, output, reportView.panel);
  clear();
  return { panel, clear };
}
