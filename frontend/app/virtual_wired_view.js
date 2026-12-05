// Explicit offline simulation; never connects to a PLC or commits a profile.
export function virtualWiredControls({ api, t, textElement, request, panel, equipmentProfileCurrent }) {
  const section = document.createElement("details");
  section.append(textElement("summary", t("stock.virtualWired")));
  const channel = document.createElement("select");
  channel.id = "stockVirtualWiredChannel";
  channel.setAttribute("aria-label", t("stock.virtualWired"));
  const words = document.createElement("input");
  words.type = "text";
  words.id = "stockVirtualWiredWords";
  words.className = "input-field";
  words.setAttribute("aria-label", t("stock.virtualWiredHint"));
  const button = textElement("button", t("stock.virtualWired"), "btn btn--outline");
  button.type = "button";
  button.id = "stockVirtualWiredRun";
  const output = textElement("pre", "");
  output.id = "stockVirtualWiredResult";
  output.setAttribute("role", "status");
  let generation = 0;
  const eligibleProfile = () => {
    const profile = request.equipment_profile;
    return panel.dataset.profilePending !== "true" && panel.dataset.wiredPending !== "true"
      && equipmentProfileCurrent(profile) && ["modbus_tcp", "modbus_rtu"].includes(profile?.transport)
      ? profile : null;
  };
  const canPreview = () => Boolean(eligibleProfile()?.modbus_read?.meters?.[channel.value]);
  const invalidate = () => {
    generation += 1;
    output.textContent = "";
    channel.replaceChildren();
    words.value = "";
    button.disabled = true;
  };
  const refresh = (draft = null) => {
    invalidate();
    const profile = eligibleProfile();
    channel.replaceChildren(...Object.keys(profile?.modbus_read?.meters || {})
      .map(name => new window.Option(name, name)));
    if (draft && profile?.modbus_read?.meters?.[draft.channel]) {
      channel.value = draft.channel;
      words.value = draft.words;
      section.open = Boolean(draft.open);
    }
    button.disabled = !canPreview();
  };
  // Profile changes refresh this view explicitly. Opening the disclosure
  // must not clear input or invalidate an in-flight preview.

  for (const field of [channel, words]) field.addEventListener("input", () => {
    generation += 1;
    output.textContent = "";
    button.disabled = !canPreview();
  });
  button.addEventListener("click", async () => {
    const profile = eligibleProfile();
    if (!canPreview() || button.disabled) return;
    const entered = words.value.trim().replace(/[۰-۹٠-٩]/g, digit =>
      String(digit.charCodeAt(0) - (digit.charCodeAt(0) >= 1776 ? 1776 : 1632))).split(/\s+/);
    if (!entered.every(value => /^\d+$/.test(value) && Number(value) <= 65535)) {
      output.textContent = t("stock.virtualWiredHint");
      return;
    }
    const current = ++generation;
    button.disabled = true;
    try {
      const result = await api.previewModbusRead({
        profile, channel: channel.value, transaction_id: current % 65536,
        virtual_register_words: entered.map(Number),
      }, t("stock.failed"));
      if (current !== generation || !section.isConnected || eligibleProfile() !== profile) return;
      if (result.simulated !== true || result.live_measurement !== false || result.hardware_command !== false
          || result.authorization !== "not_authorized") throw new Error(t("stock.wiredRejected"));
      output.textContent = t("stock.virtualWired") + "\n" + JSON.stringify(result, null, 2);
    } catch (error) {
      if (current === generation && section.isConnected && eligibleProfile() === profile) output.textContent = error.message;
    } finally {
      if (current === generation) button.disabled = !canPreview();
    }
  });
  section.append(textElement("p", t("stock.virtualWiredHint"), "hint"), channel, words, button, output);
  invalidate();
  return { section, invalidate, refresh, captureDraft: () => ({ channel: channel.value, words: words.value, open: section.open }) };
}
