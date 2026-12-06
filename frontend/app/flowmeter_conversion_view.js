import { parseAssayInput } from "./formatting.js";
import { industrialText, industrialError } from "./industrial_display.js";

// A calculation using declared calibration only, never a live observation.
export function flowmeterConversionControls({ api, t, textElement, getItem }) {
  const section = document.createElement("details");
  section.id = "stockFlowmeterConversion";
  const channel = document.createElement("select");
  channel.id = "stockFlowmeterChannel";
  const raw = document.createElement("input");
  raw.id = "stockFlowmeterRaw";
  raw.inputMode = "decimal";
  const pulses = document.createElement("input");
  pulses.id = "stockFlowmeterPulses";
  pulses.inputMode = "numeric";
  const run = textElement("button", industrialText(t, "Convert entered flowmeter reading"), "btn btn--outline");
  run.type = "button";
  run.id = "stockFlowmeterConvert";
  const output = textElement("p", "");
  output.id = "stockFlowmeterResult";
  output.setAttribute("role", "status");
  const unit = textElement("span", "");
  let generation = 0;
  let busy = false;
  function update() {
    generation += 1;
    output.textContent = "";
    const meter = getItem()?.profile.flowmeters?.[channel.value];
    unit.textContent = meter?.raw_unit ?? "—";
    run.disabled = busy || !meter;
  }
  function invalidate() {
    generation += 1;
    output.textContent = "";
    channel.replaceChildren();
    unit.textContent = "—";
    run.disabled = true;
  }
  function refresh(draft = null) {
    invalidate();
    for (const id of Object.keys(getItem()?.profile.flowmeters ?? {})) {
      channel.add(new window.Option(id, id));
    }
    raw.value = "";
    pulses.value = "";
    if (draft && getItem()?.fingerprint === draft.fingerprint
        && getItem()?.profile.flowmeters?.[draft.channel]) {
      channel.value = draft.channel;
      raw.value = draft.raw;
      pulses.value = draft.pulses;
      section.open = Boolean(draft.open);
    }
    update();
  }
  channel.addEventListener("change", () => { raw.value = ""; pulses.value = ""; update(); });
  for (const input of [raw, pulses]) input.addEventListener("input", update);
  run.addEventListener("click", async () => {
    const item = getItem();
    const selected = channel.value;
    if (busy || !item?.profile.flowmeters?.[selected]) return;
    const value = parseAssayInput(raw.value);
    const count = pulses.value.trim() ? parseAssayInput(pulses.value) : null;
    if (!Number.isFinite(value) || (pulses.value.trim() && (!Number.isSafeInteger(count) || count < 0))) {
      output.textContent = industrialText(t, "Invalid flowmeter reading or pulse count");
      return;
    }
    const version = ++generation;
    busy = true;
    run.disabled = true;
    output.textContent = t("status.loadingData");
    const current = () => version === generation && section.isConnected && getItem()?.fingerprint === item.fingerprint;
    try {
      const result = await api.convertFlowmeterSample({ profile: item.profile, channel: selected, raw: value,
        ...(count === null ? {} : { pulse_count: count }) }, t("stock.failed"));
      if (!current()) return;
      if (result.live_measurement !== false || result.profile_fingerprint !== item.fingerprint
          || result.channel !== selected || !Number.isFinite(result.flow_m3_h) || result.flow_m3_h < 0
          || (result.counter_volume_m3 !== null && (!Number.isFinite(result.counter_volume_m3) || result.counter_volume_m3 < 0))) {
        throw new Error(t("stock.wiredRejected"));
      }
      output.textContent = t("monitor.flow") + ": " + result.flow_m3_h + " m³/h · " + t("monitor.counterTotal") + ": "
        + (result.counter_volume_m3 === null ? "—" : result.counter_volume_m3 + " m³");
    } catch (error) {
      if (current()) output.textContent = industrialError(t, error);
    } finally {
      busy = false;
      run.disabled = !getItem()?.profile.flowmeters?.[channel.value];
    }
  });
  const label = (title, control) => {
    const element = textElement("label", title + " ");
    element.append(control);
    return element;
  };
  const rawLabel = label(t("industrial.form.rawReading"), raw);
  rawLabel.append(unit);
  section.append(textElement("summary", industrialText(t, "Flowmeter calibration check")),
    textElement("p", industrialText(t, "Calculated values only; not a live sensor reading."), "hint"),
    label(t("monitor.channel"), channel), rawLabel, label(industrialText(t, "Cumulative pulse count (optional)"), pulses), run, output);
  invalidate();
  return { section, invalidate, refresh, captureDraft: () => ({ fingerprint: getItem()?.fingerprint,
    channel: channel.value, raw: raw.value, pulses: pulses.value, open: section.open }) };
}
