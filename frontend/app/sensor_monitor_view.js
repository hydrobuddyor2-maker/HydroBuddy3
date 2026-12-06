import { parseAssayInput } from "./formatting.js";
import { diagnosticLabel, diagnosticWarning, industrialDateTime, industrialText, industrialError } from "./industrial_display.js";
import { equipmentProfileCurrent, readEquipmentProfiles, equipmentProfilesChanged } from "./equipment_profile_view.js";
import { isLocalRuntime } from "../runtime/client.js";
import { createGatewayMonitorReader, gatewayCheckpointBackend, hasAuthenticatedBinding, reviewGatewayCheckpoint } from "./ble_gateway.js";

// Missing, malformed or future-dated evidence must not become a fresh sample.
export function monitorResponseAge(observedAge, elapsed, maximumAge) {
  if (!Number.isFinite(observedAge) || observedAge < 0
      || !Number.isFinite(elapsed) || elapsed < 0
      || !Number.isFinite(maximumAge) || maximumAge <= 0) return null;
  const age = observedAge + elapsed;
  return Number.isFinite(age) && age < maximumAge ? age : null;
}

// Read-only monitoring. Values, units, freshness and continuity come from HortiCalc.
export function createSensorMonitorView({ api, textElement, t, getLocale }) {
  const panel = document.createElement("details");
  panel.id = "stockSensorMonitor";
  const select = document.createElement("select");
  select.id = "stockMonitorProfile";
  const access = document.createElement("select");
  access.id = "stockMonitorAccess";
  for (const [value, key] of [["auto", "monitor.automatic"], ["wired", "monitor.wired"], ["ble", "monitor.ble"]]) {
    const option = new window.Option(t(key), value);
    option.dataset.i18n = key;
    access.add(option);
  }
  const status = textElement("p", "");
  status.id = "stockMonitorStatus";
  status.setAttribute("role", "status");
  const output = document.createElement("section");
  output.id = "stockMonitorOutput";
  const interval = document.createElement("input");
  const age = document.createElement("input");
  for (const [input, id] of [[interval, "stockMonitorInterval"], [age, "stockMonitorMaxAge"]]) {
    input.inputMode = "decimal";
    input.id = id;
  }
  const localizedElement = (tag, key, className) => {
    const element = textElement(tag, t(key), className);
    element.dataset.i18n = key;
    return element;
  };
  const start = localizedElement("button", "monitor.start", "btn btn--outline");
  const stop = localizedElement("button", "monitor.stop", "btn btn--outline");
  start.id = "stockMonitorStart";
  stop.id = "stockMonitorStop";
  start.type = stop.type = "button";
  let generation = 0;
  let timer = null;
  let running = false;
  let busy = false;
  let gatewayReader = null;
  let expiry = null;
  function halt(message = t("monitor.stopped")) {
    generation += 1;
    running = false;
    globalThis.clearTimeout(timer);
    globalThis.clearTimeout(expiry);
    const reader = gatewayReader;
    gatewayReader = null;
    const stoppedGeneration = generation;
    if (reader) {
      void reader.stop().catch(error => {
        if (generation === stoppedGeneration) status.textContent = message + " · " + industrialError(t, error);
      });
    }
    output.replaceChildren();
    status.textContent = message;
    start.disabled = busy;
    stop.disabled = true;
  }
  function refresh() {
    const selected = select.value;
    select.replaceChildren(new window.Option(t("monitor.select"), ""));
    try {
      for (const item of readEquipmentProfiles()) {
        if ((!isLocalRuntime() && item.profile.wired_endpoint && item.profile.live_instrumentation)
            || hasAuthenticatedBinding(item.profile.ble_binding)) {
          select.add(new window.Option(item.profile.name + " · r" + item.profile.revision, item.fingerprint));
        }
      }
      select.value = selected;
      if (selected && select.value !== selected && (running || output.childElementCount)) halt(t("monitor.changed"));
    } catch (error) { halt(industrialError(t, error)); }
  }
  function reading(value, unit) {
    return value == null ? "—" : String(value) + " " + unit;
  }
  function appendAcidEvidence(result) {
    const acid = result.acid_sensor_evidence;
    if (acid) {
      output.append(textElement("p", "C16.3 · " + industrialText(t, acid.status) + " · " + acid.reasons.map(reason => diagnosticWarning(t, reason)).join(" ")
        + industrialText(t, " · skew (s): ") + (acid.sample_skew_s ?? "—") + " / " + (acid.maximum_skew_s ?? "—")));
      for (const [name, row] of Object.entries(acid.sensors)) {
        output.append(textElement("p", diagnosticLabel(t, "sensor", name) + " · " + (row.declaration?.sensor_id ?? "—")
          + " · " + (row.declaration?.calibration_reference ?? "—") + " · " + industrialText(t, row.accepted ? "valid" : "blocked")));
      }
    }
  }
  function render(result) {
    const table = document.createElement("table");
    table.append(textElement("caption", t("monitor.lastRead") + industrialDateTime(result.evaluated_at_s, getLocale())));
    const deltaLabel = result.source.startsWith("signed_gateway") ? t("monitor.intervalDelta") : t("monitor.baselineDelta");
    const header = document.createElement("tr");
    for (const label of [t("monitor.channel"), t("monitor.flow"), t("monitor.counterTotal"), deltaLabel, t("monitor.qualityTime"), t("monitor.counterTime"), t("monitor.status")]) {
      header.append(textElement("th", label));
    }
    table.append(header);
    for (const [name, meter] of Object.entries(result.meters)) {
      const row = document.createElement("tr");
      for (const value of [name + (meter.meter_id ? " · " + meter.meter_id : ""), reading(meter.flow_m3_h, "m³/h"), reading(meter.counter_volume_m3, "m³"),
        reading(meter.interval_volume_m3 ?? meter.session_volume_m3, "m³"), industrialText(t, String(meter.quality ?? "—")) + " / " + industrialText(t, meter.sample_time_source) + " / " + industrialDateTime(meter.sampled_at_s, getLocale()),
        meter.counter ? (meter.counter.quality == null ? t("monitor.unknownCounterQuality") : industrialText(t, meter.counter.quality)) + " / "
          + industrialDateTime(meter.counter.sampled_at_s, getLocale()) : "—",
        industrialText(t, meter.status) + " · " + industrialText(t, meter.counter_status) + (meter.counter_discontinuity_kind ? " · " + industrialText(t, meter.counter_discontinuity_kind) : "")]) {
        row.append(textElement("td", value));
      }
      table.append(row);
    }
    output.replaceChildren(table);
    for (const [name, original] of Object.entries(result.process_observations)) {
      const sensor = result.acid_sensor_evidence?.sensors[name]?.observation ?? original;
      output.append(textElement("p", diagnosticLabel(t, "sensor", name) + ": " + reading(sensor.value, sensor.unit) + " · " + industrialText(t, sensor.status)
        + " · " + industrialText(t, sensor.sample_time_source) + " · " + industrialText(t, sensor.quality)
        + " · " + industrialDateTime(sensor.sampled_at_s, getLocale())));
    }
    appendAcidEvidence(result);
    for (const [name, fault] of Object.entries(result.sensor_faults ?? {})) {
      output.append(textElement("p", diagnosticWarning(t, name + ":" + fault), "hint"));
    }
  }
  async function readGateway(item, version, maxAge) {
    const current = () => running && version === generation && equipmentProfileCurrent(item.profile);
    const { frame, proof } = await gatewayReader.read();
    if (!current()) return null;
    const review = await reviewGatewayCheckpoint({
      fingerprint: item.fingerprint, frame, isCurrent: current, ...gatewayCheckpointBackend(),
      requireAuthentication: true, requirePersistedHistory: true,
      reviewFrame: (previous) => api.acceptGatewayFrame({ profile: item.profile, frame, proof, previous, monitor_diagnostic: true }, t("monitor.failed")),
    });
    if (!review || !current()) return null;
    if (!review.accepted) {
      if (review.diagnostic_monitor?.source === "signed_gateway_fault_diagnostic") return review.diagnostic_monitor;
      throw new Error(review.reasons.map(reason => diagnosticWarning(t, reason)).join(" "));
    }
    if (!Number.isFinite(review.monitor?.max_observation_age_s) || review.monitor.max_observation_age_s > maxAge) {
      throw new Error(t("monitor.stale"));
    }
    return review.monitor;
  }
  async function read(item, period, maxAge, version) {
    if (!running || version !== generation) return;
    if (!equipmentProfileCurrent(item.profile)) { halt(t("monitor.changed")); return; }
    busy = true;
    output.replaceChildren();
    globalThis.clearTimeout(expiry);
    status.textContent = gatewayReader ? t("monitor.readingBle") : t("monitor.readingWired");
    try {
      const started = globalThis.performance.now() / 1000;
      const result = gatewayReader ? await readGateway(item, version, maxAge)
        : await api.readWiredMonitor({ profile: item.profile, max_sample_age_s: maxAge }, t("monitor.failed"));
      if (!running || version !== generation) return;
      const diagnostic = result?.source === "signed_gateway_fault_diagnostic";
      if (!result || !equipmentProfileCurrent(item.profile) || result.profile_fingerprint !== item.fingerprint
          || result.hardware_command !== false || result.history_persisted !== !diagnostic || result.authorization !== "not_authorized") {
        throw new Error(t("monitor.invalidContext"));
      }
      const responseAge = monitorResponseAge(result.max_observation_age_s, globalThis.performance.now() / 1000 - started, maxAge);
      if (responseAge === null) throw new Error(t("monitor.expiredDisplay"));
      if (diagnostic) halt(t("monitor.signedFault"));
      render(result);
      if (!diagnostic) {
        const description = gatewayReader ? t("monitor.signedRead")
          : result.timestamped ? t("monitor.plcRead") : t("monitor.hostRead");
        status.textContent = result.observation_status === "partial_or_invalid"
          ? t("monitor.partial") + description : description;
      }
      expiry = globalThis.setTimeout(() => halt(t("monitor.expired")),
        Math.max(0, maxAge - responseAge) * 1000);
      if (!diagnostic) timer = globalThis.setTimeout(() => { void read(item, period, maxAge, version); }, period * 1000);
    } catch (error) {
      if (version === generation) halt(industrialError(t, error));
    } finally {
      busy = false;
      if (!running) start.disabled = false;
    }
  }
  start.addEventListener("click", () => {
    if (busy || running) return;
    try {
      const item = readEquipmentProfiles().find((entry) => entry.fingerprint === select.value);
      const period = parseAssayInput(interval.value);
      const maxAge = parseAssayInput(age.value);
      const ble = hasAuthenticatedBinding(item?.profile.ble_binding);
      const wired = !isLocalRuntime() && item?.profile.wired_endpoint && item.profile.live_instrumentation;
      if ((!ble && !wired) || !(period > 0 && maxAge >= period && maxAge <= 60)) {
        throw new Error(t("monitor.required"));
      }
      const route = access.value;
      if (route === "auto" && ble && wired) throw new Error(t("monitor.chooseRoute"));
      if ((route === "ble" && !ble) || (route === "wired" && !wired)) throw new Error(t("monitor.unavailable"));
      if (route === "ble" || (route === "auto" && ble)) gatewayReader = createGatewayMonitorReader(item.profile.ble_binding);
      running = true;
      start.disabled = true;
      stop.disabled = false;
      void read(item, period, maxAge, ++generation);
    } catch (error) { halt(industrialError(t, error)); }
  });
  stop.addEventListener("click", () => halt());
  for (const input of [select, access]) input.addEventListener("change", () => halt());
  // Invalidate observations immediately while editing the sampling contract;
  // do not keep polling under old limits until the field loses focus.
  for (const input of [interval, age]) input.addEventListener("input", () => halt());
  panel.addEventListener("toggle", () => { if (panel.open) refresh(); else halt(); });
  document.addEventListener("visibilitychange", () => { if (document.hidden) halt(); });
  const profilesChanged = () => {
    if (running || output.childElementCount) halt(t("monitor.storedChanged"));
    refresh();
  };
  globalThis.addEventListener("storage", profilesChanged);
  globalThis.addEventListener(equipmentProfilesChanged, profilesChanged);
  const intervalLabel = document.createElement("label");
  intervalLabel.append(localizedElement("span", "monitor.pollInterval"), interval);
  const ageLabel = document.createElement("label");
  ageLabel.append(localizedElement("span", "monitor.maxAge"), age);
  panel.append(localizedElement("summary", "monitor.title"),
    localizedElement("p", "monitor.description", "hint"),
    select, localizedElement("p", "monitor.routeHint", "hint"),
    access, intervalLabel, ageLabel, start, stop, status, output);
  halt(t("monitor.selectHint"));
  return { panel, refresh, stop: halt };
}
