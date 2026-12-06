import { industrialText, industrialError, diagnosticLabel, diagnosticWarning } from "./industrial_display.js";
import { gatewayCheckpointBackend, hasAuthenticatedBinding, readGatewayEvidence, reviewGatewayCheckpoint } from "./ble_gateway.js";
import { isLocalRuntime } from "../runtime/client.js";
import { virtualWiredControls } from "./virtual_wired_view.js";
import { flowmeterConversionControls } from "./flowmeter_conversion_view.js";
import { parseAssayInput, numericDraft } from "./formatting.js";

const key = "horticalc.equipment_profiles.v1";
export const equipmentProfilesChanged = "horticalc:equipment-profiles-changed";

function validDescriptor(item) {
  return typeof item?.profile?.profile_id === "string"
    && /^[a-zA-Z0-9_-]{1,80}$/.test(item.profile.profile_id)
    && Number.isSafeInteger(item.profile.revision) && item.profile.revision >= 1
    && typeof item.fingerprint === "string" && /^[a-f0-9]{64}$/.test(item.fingerprint)
    && item.hardware_command === false;
}

export function readEquipmentProfiles(storage = globalThis.localStorage) {
  const raw = storage.getItem(key);
  if (raw === null) return [];
  const values = JSON.parse(raw);
  if (!Array.isArray(values) || values.some(item => !validDescriptor(item))
      || new Set(values.map((item) => item.profile.profile_id)).size !== values.length) {
    throw new Error("Invalid saved equipment profiles; original data retained");
  }
  return values;
}

function profiles() {
  try { return readEquipmentProfiles(); }
  catch { return []; } // Display only; mutations always use the strict reader.
}

function canonical(value) {
  if (Array.isArray(value)) return value.map(canonical);
  if (value && typeof value === "object") return Object.fromEntries(
    Object.keys(value).sort().map((name) => [name, canonical(value[name])]));
  return value;
}

export function equipmentProfileCurrent(profile, storage) {
  if (!profile) return true;
  try {
    const item = readEquipmentProfiles(storage).find((entry) => entry.profile.profile_id === profile.profile_id);
    return Boolean(item && JSON.stringify(canonical(item.profile)) === JSON.stringify(canonical(profile)));
  } catch { return false; }
}

export async function commitEquipmentProfile(item, expectedFingerprint, {
  storage = globalThis.localStorage, locks = globalThis.navigator?.locks, isCurrent = () => true,
} = {}) {
  // No read/modify/write without cross-document exclusion. On unsupported
  // runtimes preserve the existing data rather than guessing that it is safe.
  if (!locks?.request) throw new Error("Safe equipment profile storage locking unavailable");
  if (!validDescriptor(item)) throw new Error("Invalid saved equipment profiles; original data retained");
  const committed = await locks.request(key, { mode: "exclusive" }, () => {
    if (!isCurrent()) return false;
    const previous = readEquipmentProfiles(storage);
    const existing = previous.find((entry) => entry.profile.profile_id === item.profile.profile_id);
    if ((existing?.fingerprint ?? null) !== expectedFingerprint
        || (existing && existing.fingerprint !== item.fingerprint && existing.profile.revision >= item.profile.revision)) {
      throw new Error("Equipment profile changed; select the saved revision and retry");
    }
    const updated = [...previous.filter((entry) => entry.profile.profile_id !== item.profile.profile_id), item];
    storage.setItem(key, JSON.stringify(updated));
    return true;
  });
  // The browser's storage event only notifies other documents.
  if (committed && globalThis.dispatchEvent) globalThis.dispatchEvent(new Event(equipmentProfilesChanged));
  return committed;
}

export function archivedEquipmentMatches(draft) {
  const descriptor = draft?.equipment_profile;
  if (!descriptor) return true;
  return validDescriptor(descriptor) && equipmentProfileCurrent(descriptor.profile)
    && profiles().some((item) => item.profile.profile_id === descriptor.profile.profile_id
      && item.fingerprint === descriptor.fingerprint);
}

// Preserve malformed drafts as text, not null/zero; never submit them as valid numbers.
export function equipmentNumericDraft(raw) {
  const value = numericDraft(raw);
  return value === null ? undefined : value;
}

export function requiredEquipmentNumber(raw, label) {
  const value = parseAssayInput(raw);
  if (!Number.isFinite(value)) throw new Error("Missing or invalid " + label);
  return value;
}

function wiredEndpointField(t, key, type, choices = []) {
  const label = document.createElement("label");
  label.textContent = t("stock.wired." + key);
  const input = document.createElement(choices.length ? "select" : "input");
  input.id = "stockWired-" + key;
  input.className = "input-field";
  if (choices.length) {
    input.add(new window.Option("", ""));
    for (const choice of choices) input.add(new window.Option(String(choice), String(choice)));
  } else {
    input.type = type === "number" ? "text" : type;
    if (type === "number") input.inputMode = "decimal";
  }
  label.append(input);
  return { label, input };
}

function wiredConnectionControls({ api, t, textElement, request, clear, onBound, onPending, profilePending }) {
  const section = document.createElement("div");
  section.id = "stockWiredConnection";
  const fields = {
    host: wiredEndpointField(t, "host", "text"),
    port: wiredEndpointField(t, "port", "number"),
    device: wiredEndpointField(t, "device", "text"),
    baud_rate: wiredEndpointField(t, "baud_rate", "", [1200, 2400, 4800, 9600, 19200, 38400, 57600, 115200]),
    parity: wiredEndpointField(t, "parity", "", ["none", "even", "odd"]),
    stop_bits: wiredEndpointField(t, "stop_bits", "", [1, 2]),
    unit_id: wiredEndpointField(t, "unit_id", "number"),
    timeout_s: wiredEndpointField(t, "timeout_s", "number"),
    scan_timeout_s: wiredEndpointField(t, "scan_timeout_s", "number"),
  };
  fields.scan_timeout_s.input.value = "15";
  fields.scan_timeout_s.input.max = "60";
  const button = textElement("button", t("stock.wiredProbe"), "btn btn--outline");
  button.type = "button";
  button.id = "stockWiredProbe";
  const status = textElement("p", "");
  status.id = "stockWiredStatus";
  status.setAttribute("role", "status");
  const selected = () => profiles().find((item) => item.profile.profile_id === request.equipment_profile?.profile_id);
  const supported = () => !profilePending() && equipmentProfileCurrent(request.equipment_profile)
    && !isLocalRuntime() && ["modbus_tcp", "modbus_rtu"].includes(selected()?.profile.transport);
  const endpointKeys = (item) => item?.profile.transport === "modbus_tcp"
    ? ["host", "port", "unit_id", "timeout_s"]
    : ["device", "baud_rate", "parity", "stop_bits", "unit_id", "timeout_s"];
  const activeKeys = (item) => supported() ? [...endpointKeys(item), "scan_timeout_s"] : [];
  let generation = 0;
  let busy = false;
  function refresh() {
    generation += 1;
    onPending(false);
    const item = selected();
    const active = activeKeys(item);
    for (const [key, { input, label }] of Object.entries(fields)) {
      label.hidden = !active.includes(key);
      if (key !== "scan_timeout_s") {
        input.value = item?.profile.wired_endpoint?.[key] ?? (key === "unit_id" ? item?.profile.modbus_read?.unit_id ?? "" : "");
      }
      input.disabled = !active.includes(key) || busy;
    }
    button.disabled = !supported() || busy;
    status.textContent = isLocalRuntime() ? t("stock.wiredDesktopOnly") : "";
  }
  function connectionFor(item) {
    const connection = {};
    for (const key of endpointKeys(item)) {
      const value = fields[key].input.value.trim();
      if (!value) throw new Error(t("stock.wiredRequired"));
      connection[key] = ["host", "device", "parity"].includes(key) ? value : requiredEquipmentNumber(value, t("stock.wired." + key));
    }
    return connection;
  }
  for (const { input } of Object.values(fields)) {
    const changed = () => {
      generation += 1;
      onPending(true);
      status.textContent = t("stock.wiredRequired");
      clear();
    };
    input.addEventListener("input", changed);
  }
  button.addEventListener("click", async () => {
    if (!supported() || busy) return;
    const item = selected();
    const fingerprint = item.fingerprint;
    const current = generation;
    busy = true;
    onPending(true);
    clear();
    for (const { input } of Object.values(fields)) input.disabled = true;
    button.disabled = true;
    status.textContent = t("stock.wiredProbing");
    try {
      const connection = connectionFor(item);
      const scanTimeout = parseAssayInput(fields.scan_timeout_s.input.value);
      if (!(scanTimeout > 0 && scanTimeout <= 60)) throw new Error(t("stock.wired.scan_timeout_invalid"));
      const field = item.profile.transport === "modbus_tcp" ? "tcp" : "rtu";
      const result = await api.probeWiredConnection({
        schema_version: 1, profile: item.profile, [field]: connection, scan_timeout_s: scanTimeout,
      }, t("stock.failed"));
      if (current !== generation || selected()?.fingerprint !== fingerprint) return;
      if (result.profile_fingerprint !== fingerprint || result.hardware_command !== false
          || result.sensor_quality_verified !== false || result.status !== "registers_read") {
        throw new Error(t("stock.wiredRejected"));
      }
      const bound = result.bound_equipment;
      if (!bound?.profile?.wired_endpoint || bound.profile.profile_id !== item.profile.profile_id
          || bound.hardware_command !== false || bound.profile.revision < item.profile.revision) {
        throw new Error(t("stock.wiredRejected"));
      }
      if (!await commitEquipmentProfile(bound, fingerprint, {
        isCurrent: () => current === generation && !profilePending() && section.isConnected
          && equipmentProfileCurrent(request.equipment_profile),
      })) return;
      if (current !== generation || profilePending() || !section.isConnected) return;
      request.equipment_profile = bound.profile;
      onBound(bound);
      onPending(false);
      clear();
      status.textContent = t("stock.wiredRead") + " " + Object.entries(result.meters)
        .map(([channel, meter]) => channel + ": " + meter.flow_m3_h + " m³/h").join("; ");
    } catch (error) {
      if (current === generation) status.textContent = industrialError(t, error);
    } finally {
      busy = false;
      const active = activeKeys(selected());
      for (const [key, { input }] of Object.entries(fields)) input.disabled = !active.includes(key);
      button.disabled = !supported();
    }
  });
  section.append(textElement("p", t("stock.wiredHint"), "hint"),
    ...Object.values(fields).map(({ label }) => label), button, status);
  refresh();
  return { section, refresh,
    captureDraft: () => Object.fromEntries(Object.entries(fields).map(([key, { input }]) => [key, input.value])),
    restoreDraft: (values, pending) => {
      for (const [key, { input }] of Object.entries(fields)) {
        if (typeof values?.[key] === "string") input.value = values[key];
      }
      if (pending) {
        onPending(true);
        status.textContent = t("stock.wiredRequired");
      }
    },
    invalidate: () => { generation += 1; button.disabled = true; } };
}

function gatewayConnectionControls({ api, t, textElement, request, panel, getGeneration, onGatewayRead }) {
  const section = document.createElement("div");
  section.id = "stockGatewayConnection";
  const read = textElement("button", t("stock.gatewayRead"), "btn btn--outline");
  read.type = "button";
  read.id = "stockGatewayRead";
  const status = textElement("p", "");
  status.id = "stockGatewayStatus";
  status.setAttribute("role", "status");
  const selected = () => profiles().find((item) => item.profile.profile_id === request.equipment_profile?.profile_id);
  const pending = () => panel.dataset.profilePending === "true" || panel.dataset.wiredPending === "true";
  const recover = textElement("button", industrialText(t, "Review restarted gateway (read only)"), "btn btn--outline");
  recover.id = "stockGatewayRecover";
  recover.type = "button";
  recover.hidden = true;
  let recoveryBoot = null;
  let recoveryFingerprint = null;
  async function readOnce(recoverFromBootId = null) {
    recoveryBoot = null;
    recoveryFingerprint = null;
    recover.hidden = true;
    status.textContent = "";
    onGatewayRead(null);
    const item = selected();
    if (pending() || !hasAuthenticatedBinding(item?.profile.ble_binding)) {
      status.textContent = t("stock.gatewayBindingMissing");
      return;
    }
    const generation = getGeneration();
    const current = () => panel.isConnected && !pending() && getGeneration() === generation
      && selected()?.fingerprint === item.fingerprint;
    read.disabled = true;
    recover.disabled = true;
    try {
      const backend = gatewayCheckpointBackend();
      const { frame, proof } = await readGatewayEvidence(item.profile.ble_binding);
      if (!current()) return;
      const review = await reviewGatewayCheckpoint({
        fingerprint: item.fingerprint, frame, isCurrent: current, ...backend, requireAuthentication: true,
        requirePersistedHistory: true, recoverFromBootId,
        reviewFrame: (previous) => api.acceptGatewayFrame({
          profile: item.profile, frame, previous, proof, recover_from_boot_id: recoverFromBootId,
        }, t("stock.failed")),
      });
      if (!review || !current()) return;
      if (!review.accepted) {
        status.textContent = t("stock.gatewayRejected") + ": " + review.reasons.map(reason => `${diagnosticWarning(t, reason)} [${reason}]`).join("; ");
        if (typeof review.recovery_from_boot_id === "string") {
          recoveryBoot = review.recovery_from_boot_id;
          recoveryFingerprint = item.fingerprint;
          recover.hidden = false;
        }
      } else {
        onGatewayRead({ profile: item.profile, fingerprint: item.fingerprint, frame, proof, previous: review.previous_checkpoint });
        status.textContent = t("stock.gatewayReviewed") + ": " + Object.keys(review.samples).join(", ")
          + (review.panel_receipt_review ? " · " + industrialText(t, "PLC receipt: {status}", { status: diagnosticLabel(t, "status", review.panel_receipt_review.status) }) : "");
      }
    } catch (error) {
      if (current()) status.textContent = industrialError(t, error);
    } finally { read.disabled = false; recover.disabled = false; }
  }
  read.addEventListener("click", () => { if (!read.disabled) void readOnce(); });
  recover.addEventListener("click", () => {
    if (!recover.disabled && recoveryBoot && selected()?.fingerprint === recoveryFingerprint) {
      void readOnce(recoveryBoot);
    }
  });
  section.append(textElement("p", t("stock.gatewayHint"), "hint"), read, recover, status);
  return { section, invalidate: () => {
    status.textContent = "";
    recover.hidden = true;
    recoveryBoot = null;
    recoveryFingerprint = null;
  } };
}

// Structured editor writes the same JSON declaration consumed by the existing API.
function equipmentFields(editor, t, textElement, draft = null) {
  const section = document.createElement("details");
  section.id = "stockEquipmentFields";
  section.append(textElement("summary", t("stock.equipmentProfiles") + " — " + t("stock.injectionEquipment")));
  const fields = document.createElement("div");
  const channel = document.createElement("select");
  channel.id = "stockEquipmentChannel";
  for (const id of ["main", ..."ABCDEFGHIJKL", "direct"]) channel.add(new window.Option(industrialText(t, id), id));
  let candidate = {};
  let formEditing = false;
  const invalidNumbers = new Map(draft?.invalidNumbers || []);
  section.open = Boolean(draft?.open);
  if (draft?.channel) channel.value = draft.channel;
  function valueAt(path) {
    return path.reduce((value, name) => value?.[name], candidate);
  }
  function reconcileInvalidNumbers() {
    for (const [key, item] of invalidNumbers) {
      const value = valueAt(item.path);
      if (typeof value !== "string" || Number.isFinite(parseAssayInput(value))) invalidNumbers.delete(key);
    }
  }
  function changeAt(path, value, invalidLabel = null) {
    // Parent removal also removes its validation errors; channel switching does not.
    for (const [key, item] of invalidNumbers) {
      if (path.length === item.path.length && path.every((part, index) => item.path[index] === part)) invalidNumbers.delete(key);
    }
    if (invalidLabel !== null) invalidNumbers.set(JSON.stringify(path), { path, label: invalidLabel });
    let target = candidate;
    for (const [index, name] of path.slice(0, -1).entries()) {
      const arrayExpected = typeof path[index + 1] === "number";
      if (!target[name] || typeof target[name] !== "object" || Array.isArray(target[name]) !== arrayExpected) {
        target[name] = arrayExpected ? [] : {};
      }
      target = target[name];
    }
    const last = path[path.length - 1];
    if (value === undefined) delete target[last];
    else target[last] = value;
    reconcileInvalidNumbers();
    // Remove empty optional channel containers, not any other declarations.
    for (const root of ["pumps", "flowmeters", "pump_curves", "pump_nameplates", "ph_reagents", "ph_reagent_channels", "modbus_read"]) {
      const obj = candidate[root];
      if (!obj || typeof obj !== "object") continue;
      const rows = root === "modbus_read" ? obj.meters : obj;
      if (rows && typeof rows === "object") {
        for (const [id, row] of Object.entries(rows)) {
          if (row && typeof row === "object" && !Object.keys(row).length) delete rows[id];
        }
        if (root === "modbus_read" && !Object.keys(rows).length) delete obj.meters;
      }
      if (!Object.keys(obj).length) delete candidate[root];
    }
    editor.value = JSON.stringify(candidate, null, 2);
    formEditing = true;
    try { editor.dispatchEvent(new Event("input", { bubbles: true })); }
    finally { formEditing = false; }
    if (path[0] === "transport" || path.length === 1 && path[0] === "live_instrumentation") render();
  }
  function field(parent, id, label, path, kind = "text", choices = []) {
    const row = document.createElement("label");
    row.textContent = industrialText(t, label) + " ";
    const input = document.createElement(choices.length ? "select" : "input");
    input.id = "stockEquipmentField-" + id;
    input.className = "input-field";
    if (choices.length) {
      input.add(new window.Option("", ""));
      for (const option of choices) input.add(new window.Option(industrialText(t, String(option)), String(option)));
    } else {
      input.type = "text";
      if (kind === "number") input.inputMode = "decimal";
    }
    const update = () => {
      const raw = input.value.trim();
      const value = kind === "number" ? equipmentNumericDraft(raw)
        : raw === "" ? undefined : kind === "boolean" ? raw === "true" : raw;
      const invalid = kind === "number" && typeof value === "string";
      input.setCustomValidity(invalid ? industrialText(t, "Invalid {field}", { field: industrialText(t, label) }) : "");
      changeAt(path, value, invalid ? label : null);
    };
    // Numeric text invalidates the previously approved profile immediately, not only on blur.
    input.addEventListener(choices.length ? "change" : "input", update);
    input.value = valueAt(path) ?? "";
    if (invalidNumbers.has(JSON.stringify(path))) {
      input.setCustomValidity(industrialText(t, "Invalid {field}", { field: industrialText(t, label) }));
    }
    row.append(input);
    parent.append(row);
  }
  const meterFields = [
    ["meter_id", "Meter ID", "text"], ["model", "Meter model", "text"],
    ["manufacturer", "Manufacturer (optional)", "text"], ["serial_number", "Serial number", "text"],
    ["raw_unit", "Raw unit", "text", ["Hz", "mA", "V", "register"]],
    ["raw_low", "Raw low", "number"], ["raw_high", "Raw high", "number"],
    ["flow_low_m3_h", "Flow low (m³/h)", "number"], ["flow_high_m3_h", "Flow high (m³/h)", "number"],
    ["pulses_per_liter", "Pulses/L", "number"],
  ];
  const encodings = ["uint16", "int16", "uint16_le", "int16_le",
    ...["uint32", "int32", "float32"].flatMap(kind => ["be", "cdab", "badc", "dcba"].map(order => kind + "_" + order))];
  const mappingFields = [
    ["address", "Register address (0-based)", "number"], ["function", "Function (read only)", "number", [3, 4]],
    ["encoding", "Register encoding", "text", encodings], ["scale", "Scale", "number"], ["offset", "Offset", "number"],
  ];
  function renderInstrumentation(id) {
    const label = textElement("label", industrialText(t, "Declare PLC instrumentation "));
    const toggle = document.createElement("input");
    toggle.type = "checkbox";
    toggle.id = "stockEquipmentInstrumentation";
    toggle.checked = Boolean(candidate.live_instrumentation);
    toggle.addEventListener("change", () => changeAt(["live_instrumentation"], toggle.checked
      ? { flow_headers: {}, process_headers: {}, process: {}, counters: {}, timestamped: false } : undefined));
    label.append(toggle);
    fields.append(label);
    if (!candidate.live_instrumentation) return;
    const root = ["live_instrumentation"];
    field(fields, "timestamped", "Timestamped PLC layout", [...root, "timestamped"], "boolean", ["true", "false"]);
    field(fields, "sequence_wrap", "Declared 16-bit sequence rollover (PLC timestamp required)",
      [...root, "sequence_wrap"], "boolean", ["true", "false"]);
    field(fields, "flow_header", "Flow quality/sequence header", [...root, "flow_headers", id], "number");
    field(fields, "counter_header", "Counter block address (FC03)", [...root, "counters", id], "number");
    field(fields, "ec_basis", "EC compensated at 25 °C", [...root, "ec_temperature_basis_c"], "number", [25]);
    for (const name of ["pressure", "level", "ec", "ec_inlet", "ph", "ph_inlet", "temperature", "temperature_inlet"]) {
      const group = document.createElement("details");
      group.append(textElement("summary", diagnosticLabel(t, "sensor", name)));
      field(group, name + "_header", "Quality/sequence header", [...root, "process_headers", name], "number");
      for (const [key, title, kind, choices] of mappingFields) {
        field(group, name + "_" + key, title, [...root, "process", name, key], kind, choices);
      }
      const remove = textElement("button", industrialText(t, "Remove {sensor} mapping", { sensor: diagnosticLabel(t, "sensor", name) }), "btn btn--outline");
      remove.type = "button";
      remove.id = "stockEquipmentRemoveMapping-" + name;
      remove.addEventListener("click", () => {
        changeAt([...root, "process_headers", name], undefined);
        changeAt([...root, "process", name], undefined);
        render();
      });
      group.append(remove);
      fields.append(group);
    }
  }
  function renderGatewayBinding(parent) {
    const root = ["ble_binding"];
    for (const name of ["device_id", "service_uuid", "characteristic_uuid", "public_key_hex", "receipt_probe_uuid", "simulation_request_uuid"]) {
      field(parent, "ble_" + name, name, [...root, name]);
    }
    field(parent, "ble_age", "Maximum sample age (s)", [...root, "max_sample_age_s"], "number");
    const chunks = document.createElement("input");
    chunks.id = "stockEquipmentField-ble_chunks";
    chunks.value = (valueAt([...root, "frame_characteristic_uuids"]) ?? []).join(", ");
    chunks.addEventListener("input", () => {
      const values = chunks.value.split(",").map(value => value.trim()).filter(Boolean);
      changeAt([...root, "frame_characteristic_uuids"], values.length ? values : undefined);
    });
    const chunkLabel = textElement("label", industrialText(t, "Signed payload characteristic UUIDs (comma-separated) "));
    chunkLabel.append(chunks);
    parent.append(chunkLabel);
    for (const name of ["pressure", "level", "ec", "ec_inlet", "ph", "ph_inlet", "temperature", "temperature_inlet"]) {
      const toggle = document.createElement("input");
      toggle.type = "checkbox";
      toggle.id = "stockEquipmentField-ble_" + name;
      toggle.checked = (valueAt([...root, "process_sensors"]) ?? []).includes(name);
      toggle.addEventListener("change", () => {
        const names = new Set(valueAt([...root, "process_sensors"]) ?? []);
        if (toggle.checked) names.add(name); else names.delete(name);
        changeAt([...root, "process_sensors"], names.size ? [...names].sort() : undefined);
      });
      const label = textElement("label",  industrialText(t, "Signed sensor: {sensor} ", { sensor: diagnosticLabel(t, "sensor", name) }));
      label.append(toggle);
      parent.append(label);
    }
  }
  function renderPumpCurve(id) {
    const group = document.createElement("details");
    group.id = "stockEquipmentPumpCurve";
    const root = ["pump_curves", id];
    const curve = valueAt(root);
    group.open = Boolean(curve);
    group.append(textElement("summary", industrialText(t, "Calibrated pump curve")));
    group.append(textElement("p", industrialText(t, "Enter measured calibration points only; no physical command is authorized."), "hint"));
    field(group, "curve_unit", "Setpoint unit", [...root, "unit"], "text", ["Hz", "rpm", "percent", "mA"]);
    field(group, "curve_pressure", "Curve pressure (bar)", [...root, "pressure_bar"], "number");
    const points = Array.isArray(curve?.points) ? curve.points : [];
    for (const [index] of points.entries()) {
      const row = document.createElement("fieldset");
      row.append(textElement("legend", industrialText(t, "Calibration point {n}", { n: index + 1 })));
      field(row, "curve_flow_" + index, "Curve flow (L/h)", [...root, "points", index, "flow_l_per_h"], "number");
      field(row, "curve_setpoint_" + index, "Measured setpoint", [...root, "points", index, "setpoint"], "number");
      group.append(row);
    }
    const add = textElement("button", industrialText(t, "Add calibration point"), "btn btn--outline");
    const remove = textElement("button", industrialText(t, "Remove last calibration point"), "btn btn--outline");
    const clearCurve = textElement("button", industrialText(t, "Remove pump curve"), "btn btn--outline");
    add.id = "stockEquipmentCurveAdd";
    remove.id = "stockEquipmentCurveRemove";
    clearCurve.id = "stockEquipmentCurveClear";
    for (const button of [add, remove, clearCurve]) button.type = "button";
    add.disabled = points.length >= 100;
    remove.disabled = !points.length;
    clearCurve.disabled = !curve;
    add.addEventListener("click", () => {
      const current = valueAt([...root, "points"]);
      const rows = Array.isArray(current) ? current : [];
      if (rows.length >= 100) return;
      changeAt([...root, "points"], [...rows, {}]);
      render();
    });
    remove.addEventListener("click", () => {
      const current = valueAt([...root, "points"]);
      if (!Array.isArray(current) || !current.length) return;
      changeAt([...root, "points"], current.slice(0, -1));
      render();
    });
    clearCurve.addEventListener("click", () => { changeAt(root, undefined); render(); });
    group.append(add, remove, clearCurve);
    fields.append(group);
  }
  function render() {
    fields.replaceChildren();
    field(fields, "profile_id", "Profile ID", ["profile_id"]);
    field(fields, "name", "Profile name", ["name"]);
    field(fields, "revision", "Revision", ["revision"], "number");
    field(fields, "transport", "Primary transport", ["transport"], "text", ["manual", "modbus_tcp", "modbus_rtu", "ble_gateway"]);
    if (candidate.transport !== "manual") field(fields, "plc_id", "Shared PLC ID (required for wired + BLE)", ["plc_id"]);
    field(fields, "simultaneous", t("stock.injectionSharedMax"), ["simultaneous_max_flow_l_per_h"], "number");
    field(fields, "chemistry_module_id", "Chemistry module ID", ["chemistry_module", "module_id"]);
    field(fields, "chemistry_module_model", "Chemistry module model", ["chemistry_module", "model"]);
    field(fields, "acid_sensor_max_skew_s", "C16.3 maximum acid observation skew (s)", ["chemistry_module", "acid_sensor_max_skew_s"], "number");
    const removeModule = textElement("button", industrialText(t, "Remove chemistry module declaration"), "btn btn--outline");
    removeModule.type = "button";
    removeModule.id = "stockEquipmentRemoveChemistryModule";
    removeModule.addEventListener("click", () => {
      if (!candidate.chemistry_module) return;
      changeAt(["chemistry_module"], undefined);
      render();
    });
    fields.append(removeModule);
    for (const name of ["ec", "ec_inlet", "ph", "ph_inlet", "temperature", "temperature_inlet"]) {
      const group = document.createElement("details");
      const unit = name.startsWith("ec") ? "mS/cm" : name.startsWith("ph") ? "pH" : "°C";
      group.append(textElement("summary", industrialText(t, "Sensor calibration: {sensor} ({unit})", { sensor: diagnosticLabel(t, "sensor", name), unit })));
      const root = ["chemistry_module", "sensors", name];
      for (const key of ["sensor_id", "input_id", "calibration_reference"]) field(group, name + "_" + key, key, [...root, key]);
      field(group, name + "_interface", "Input interface", [...root, "interface"], "text", ["4-20mA", "0-10V", "RS485", "digital"]);
      field(group, name + "_minimum", industrialText(t, "Calibrated minimum ({unit})", { unit }), [...root, "minimum"], "number");
      field(group, name + "_maximum", industrialText(t, "Calibrated maximum ({unit})", { unit }), [...root, "maximum"], "number");
      if (name === "temperature") {
        const remove = textElement("button", industrialText(t, "Remove both optional temperature declarations"), "btn btn--outline");
        remove.type = "button";
        remove.id = "stockEquipmentRemoveTemperatureDeclarations";
        remove.addEventListener("click", () => {
          const module = valueAt(["chemistry_module"]);
          if (!module?.sensors) return;
          const sensors = { ...module.sensors };
          delete sensors.temperature;
          delete sensors.temperature_inlet;
          const next = { ...module, sensors };
          delete next.acid_sensor_max_skew_s;
          changeAt(["chemistry_module"], next);
          render();
        });
        group.append(remove);
      }
      fields.append(group);
    }
    for (const reagent of ["acid", "base"]) {
      field(fields, "ph_reagent_" + reagent, industrialText(t, "Reserved pH {reagent} pump channel (C16)", { reagent: industrialText(t, reagent) }),
        ["ph_reagent_channels", reagent], "text", Array.from({ length: 12 }, (_, i) => String.fromCharCode(65 + i)));
      const root = ["ph_reagents", reagent];
      const group = document.createElement("details");
      group.append(textElement("summary", industrialText(t, "Declared {reagent} product (C16 preparation)", { reagent: industrialText(t, reagent) })));
      field(group, reagent + "_chemical", "Chemical", [...root, "chemical"], "text", reagent === "acid"
        ? ["HNO3", "H2SO4", "H3PO4", "C6H8O7", "other"] : ["KOH", "NaOH", "other"]);
      field(group, reagent + "_custom_name", "Product name (if other)", [...root, "custom_name"]);
      field(group, reagent + "_wt_percent", "Actual concentration (% w/w)", [...root, "concentration_wt_percent"], "number");
      field(group, reagent + "_density", "Solution density (kg/L)", [...root, "density_kg_l"], "number");
      field(group, reagent + "_density_temp", "Density reference temperature (°C)", [...root, "density_temperature_c"], "number");
      field(group, reagent + "_available", "Available solution (L)", [...root, "available_liters"], "number");
      field(group, reagent + "_reference", "Label / declaration reference", [...root, "declaration_reference"]);
      const remove = textElement("button", industrialText(t, "Remove declared product"), "btn btn--outline");
      remove.type = "button";
      remove.id = "stockEquipmentRemoveReagent-" + reagent;
      remove.addEventListener("click", () => { changeAt(root, undefined); render(); });
      group.append(remove);
      fields.append(group);
    }
    const id = channel.value;
    if (id !== "main") {
      const nameplate = ["pump_nameplates", id];
      const motor = document.createElement("details");
      motor.append(textElement("summary", industrialText(t, "Pump and motor nameplate (optional)")));
      for (const [key, label] of [["model", "Pump model"], ["serial_number", "Pump serial number"],
        ["manufacturer", "Pump manufacturer"], ["motor_model", "Motor model"],
        ["motor_serial_number", "Motor serial number"], ["motor_manufacturer", "Motor manufacturer"]]) {
        field(motor, "pump_" + key, label, [...nameplate, key]);
      }
      field(motor, "pump_supply_type", "Electrical supply", [...nameplate, "supply_type"], "text",
        ["ac_single_phase", "ac_three_phase", "dc", "other"]);
      field(motor, "pump_drive_type", "Drive type", [...nameplate, "drive_type"], "text",
        ["fixed_speed", "variable_frequency", "pulse", "other"]);
      for (const [key, label] of [["rated_power_kw", "Rated power (kW)"], ["rated_voltage_v", "Rated voltage (V)"],
        ["rated_current_a", "Rated current (A)"], ["rated_speed_rpm", "Rated speed (rpm)"], ["rated_frequency_hz", "Rated frequency (Hz)"]]) {
        field(motor, "pump_" + key, label, [...nameplate, key], "number");
      }
      motor.open = true;
      motor.append(textElement("p", industrialText(t, "Nameplate values do not determine calibrated injection flow or authorize a command."), "hint"));
      fields.append(motor);
      for (const [name, label] of [["min_flow_l_per_h", "stock.injectionMin"],
        ["max_flow_l_per_h", "stock.injectionMax"], ["calibrated_pressure_bar", "stock.injectionCalibratedPressure"]]) {
        field(fields, name, t(label), ["pumps", id, name], "number");
      }
      renderPumpCurve(id);
    }
    for (const [name, label, kind, choices] of meterFields) field(fields, name, label, ["flowmeters", id, name], kind, choices);
    if (["modbus_tcp", "modbus_rtu"].includes(candidate.transport)) {
      field(fields, "unit_id", t("stock.wired.unit_id"), ["modbus_read", "unit_id"], "number");
      for (const [name, label, kind, choices] of mappingFields) {
        field(fields, name, label, ["modbus_read", "meters", id, name], kind, choices);
      }
      renderInstrumentation(id);
    }
    if (["modbus_tcp", "modbus_rtu", "ble_gateway"].includes(candidate.transport)) {
      const group = document.createElement("details");
      group.append(textElement("summary", industrialText(t, "PLC Bluetooth access (optional with Modbus)")));
      group.open = Boolean(candidate.ble_binding) || candidate.transport === "ble_gateway";
      fields.append(group);
      renderGatewayBinding(group);
      const remove = textElement("button", industrialText(t, "Remove BLE binding"), "btn btn--outline");
      remove.type = "button";
      remove.id = "stockEquipmentRemoveBleBinding";
      remove.addEventListener("click", () => { changeAt(["ble_binding"], undefined); render(); });
      group.append(remove);
    }
  }
  const label = document.createElement("label");
  label.textContent = t("stock.injectionEquipment") + " / main · A–L · direct ";
  label.append(channel);
  section.append(label, fields);
  channel.addEventListener("change", render);
  function refresh() {
    try {
      candidate = editor.value.trim() ? JSON.parse(editor.value) : { schema_version: 1, revision: 1 };
      if (!candidate || typeof candidate !== "object" || Array.isArray(candidate)) throw new Error("Invalid profile");
      reconcileInvalidNumbers();
      section.hidden = false;
      // Form-originated edits must not replace the field that currently has focus.
      // Transport and channel changes explicitly rebuild dependent fields.
      if (!formEditing) render();
    } catch {
      section.hidden = true; // Invalid JSON stays in the advanced editor; never overwrite it.
    }
  }
  function assertValid() {
    const invalid = invalidNumbers.values().next().value;
    if (invalid) throw new Error(industrialText(t, "Invalid {field}", { field: industrialText(t, invalid.label) }));
  }
  return { section, refresh, assertValid,
    captureDraft: () => ({ channel: channel.value, open: section.open, invalidNumbers: [...invalidNumbers] }) };
}

export function equipmentProfileControls({ api, t, textElement, request, clear, notifications, onGatewayRead, onProfileChange = () => {}, draft = null }) {
  const panel = document.createElement("details");
  panel.id = "stockEquipmentProfilesPanel";
  panel.append(textElement("summary", t("stock.equipmentProfiles")));
  const select = document.createElement("select");
  select.id = "stockEquipmentProfile";
  const editor = document.createElement("textarea");
  editor.id = "stockEquipmentProfileJson";
  editor.className = "input-field";
  editor.rows = 7;
  editor.setAttribute("aria-label", t("stock.equipmentProfiles"));
  panel.open = Boolean(draft?.open);
  panel.dataset.profilePending = String(Boolean(draft?.profilePending));
  const structured = equipmentFields(editor, t, textElement, draft?.structured);
  const status = textElement("p", "");
  status.id = "stockEquipmentProfileStatus";
  const save = textElement("button", t("stock.equipmentSave"), "btn btn--outline");
  save.type = "button";
  save.id = "stockEquipmentProfileSave";
  const refresh = () => {
    select.replaceChildren(new window.Option(t("stock.equipmentNone"), ""));
    try {
      for (const item of readEquipmentProfiles()) select.add(new window.Option(item.profile.name, item.profile.profile_id));
    } catch (error) {
      status.textContent = t("stock.injectionArchiveFailed") + ": " + industrialError(t, error);
    }
    select.value = request.equipment_profile?.profile_id || "";
  };
  let editGeneration = 0;
  let gateway;
  let virtualWired;
  let flowmeterConversion;
  const invalidateEdit = () => {
    editGeneration += 1;
    gateway?.invalidate();
    virtualWired?.invalidate();
    flowmeterConversion?.invalidate();
  };
  const onPending = (pending) => {
    panel.dataset.wiredPending = String(pending);
    if (pending) invalidateEdit();
  };
  const wired = wiredConnectionControls({ api, t, textElement, request, clear, onPending,
    profilePending: () => panel.dataset.profilePending === "true", onBound: (bound) => {
    invalidateEdit();
    panel.dataset.profilePending = "false";
    editor.value = JSON.stringify(bound.profile, null, 2);
    structured.refresh();
    onProfileChange(bound.profile);
    refresh();
    virtualWired?.refresh();
    flowmeterConversion?.refresh();
  } });
  editor.addEventListener("input", () => {
    invalidateEdit();
    wired.invalidate();
    panel.dataset.profilePending = "true";
    status.textContent = "";
    structured.refresh();
    clear();
  });
  refresh();
  editor.value = draft ? draft.editor : request.equipment_profile ? JSON.stringify(request.equipment_profile, null, 2) : "";
  structured.refresh();
  function loadSelectedProfile() {
    invalidateEdit();
    panel.dataset.profilePending = "false";
    const item = profiles().find((entry) => entry.profile.profile_id === select.value);
    if (item) request.equipment_profile = item.profile;
    else delete request.equipment_profile;
    editor.value = item ? JSON.stringify(item.profile, null, 2) : "";
    structured.refresh();
    onProfileChange(item?.profile ?? null);
    status.textContent = "";
    wired.refresh();
    virtualWired?.refresh();
    flowmeterConversion?.refresh();
    clear();
  }
  select.addEventListener("change", loadSelectedProfile);
  const newProfile = textElement("button", industrialText(t, "New equipment profile"), "btn btn--outline");
  const revertProfile = textElement("button", industrialText(t, "Discard edits and reload selected profile"), "btn btn--outline");
  newProfile.id = "stockEquipmentNew";
  revertProfile.id = "stockEquipmentRevert";
  newProfile.type = revertProfile.type = "button";
  newProfile.addEventListener("click", () => {
    select.value = "";
    loadSelectedProfile();
    structured.section.open = true;
    structured.section.querySelector("#stockEquipmentField-profile_id")?.focus();
  });
  revertProfile.addEventListener("click", loadSelectedProfile);
  save.addEventListener("click", async () => {
    clear();
    status.textContent = t("status.loadingData");
    save.disabled = true;
    wired.invalidate();
    panel.dataset.profilePending = "true";
    invalidateEdit();
    const version = editGeneration;
    try {
      structured.assertValid();
      const candidate = JSON.parse(editor.value);
      if (request.equipment_profile?.profile_id === candidate.profile_id
          && !equipmentProfileCurrent(request.equipment_profile)) {
        throw new Error(t("stock.equipmentRevision"));
      }
      const existing = readEquipmentProfiles().find((entry) => entry.profile.profile_id === candidate.profile_id);
      const item = await api.validateEquipmentProfile(candidate, t("stock.failed"));
      if (version !== editGeneration || !panel.isConnected) return;
      if (!await commitEquipmentProfile(item, existing?.fingerprint ?? null, {
        isCurrent: () => version === editGeneration && panel.isConnected,
      })) return;
      if (version !== editGeneration || !panel.isConnected) return;
      request.equipment_profile = item.profile;
      panel.dataset.profilePending = "false";
      editor.value = JSON.stringify(item.profile, null, 2);
      structured.refresh();
      onProfileChange(item.profile);
      refresh();
      wired.refresh();
      virtualWired?.refresh();
      flowmeterConversion?.refresh();
      status.textContent = t("stock.equipmentSaved");
      clear();
    } catch (error) {
      if (version === editGeneration) status.textContent = industrialError(t, error);
    } finally { save.disabled = false; }
  });
  const exportProfile = textElement("button", t("stock.equipmentExport"), "btn btn--outline");
  exportProfile.type = "button";
  exportProfile.id = "stockEquipmentExport";
  exportProfile.addEventListener("click", async () => {
    const item = profiles().find((entry) => entry.profile.profile_id === select.value);
    if (!item) return;
    try {
      await notifications.copyText(JSON.stringify(item.profile, null, 2));
      status.textContent = t("stock.equipmentExported");
    } catch (error) { status.textContent = industrialError(t, error); }
  });
  const importProfile = document.createElement("input");
  importProfile.type = "file";
  importProfile.accept = ".json,application/json";
  importProfile.id = "stockEquipmentImport";
  importProfile.setAttribute("aria-label", t("stock.equipmentImport"));
  importProfile.addEventListener("change", async () => {
    try {
      const file = importProfile.files[0];
      if (!file) return;
      if (file.size > 1048576) throw new Error(t("stock.failed"));
      invalidateEdit();
      const version = editGeneration;
      wired.invalidate();
      panel.dataset.profilePending = "true";
      clear();
      const contents = JSON.parse(await file.text());
      if (version !== editGeneration || !panel.isConnected) return;
      editor.value = JSON.stringify(contents, null, 2);
      structured.refresh();
      status.textContent = t("stock.equipmentImport");
    } catch (error) { status.textContent = industrialError(t, error); }
    finally { importProfile.value = ""; }
  });
  gateway = gatewayConnectionControls({ api, t, textElement, request, panel,
    getGeneration: () => editGeneration, onGatewayRead });
  virtualWired = virtualWiredControls({ api, t, textElement, request, panel, equipmentProfileCurrent });
  flowmeterConversion = flowmeterConversionControls({ api, t, textElement, getItem: () => {
    const profile = request.equipment_profile;
    if (panel.dataset.profilePending === "true" || panel.dataset.wiredPending === "true"
        || !profile || !equipmentProfileCurrent(profile)) return null;
    return profiles().find(item => item.profile.profile_id === profile.profile_id) ?? null;
  } });
  if (draft) wired.restoreDraft(draft.wired, draft.wiredPending);
  virtualWired.refresh(draft?.virtualWired);
  flowmeterConversion.refresh(draft?.flowmeterConversion);
  panel.append(textElement("p", t("stock.equipmentProfileHint"), "hint"), select, newProfile, revertProfile, structured.section, editor, save, exportProfile, importProfile, status,
    flowmeterConversion.section, wired.section, virtualWired.section, gateway.section);
  return { panel, captureDraft: () => ({
    open: panel.open, editor: editor.value, structured: structured.captureDraft(),
    profilePending: panel.dataset.profilePending === "true",
    wiredPending: panel.dataset.wiredPending === "true", wired: wired.captureDraft(),
    virtualWired: virtualWired.captureDraft(), flowmeterConversion: flowmeterConversion.captureDraft(),
  }) };
}
