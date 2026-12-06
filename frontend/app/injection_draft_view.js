import { industrialError, industrialText } from "./industrial_display.js";
import { matchesInjectionArchive, readInjectionArchive, saveInjectionArchive, invalidInjectionNumericField } from "./injection_draft_storage.js";
import { archivedEquipmentMatches, equipmentProfileControls, equipmentProfileCurrent } from "./equipment_profile_view.js";
import { createAcidCapacityForm, createSessionPreviewView } from "./injection_session_view.js";

const pumpFields = [
  ["min_flow_l_per_h", "stock.injectionMin"],
  ["max_flow_l_per_h", "stock.injectionMax"],
  ["calibrated_pressure_bar", "stock.injectionCalibratedPressure"],
  ["operating_pressure_bar", "stock.injectionOperatingPressure"],
  ["available_liters", "stock.injectionAvailable"],
];

const calibrationFields = ["min_flow_l_per_h", "max_flow_l_per_h", "calibrated_pressure_bar"];

function malformedDraftMessage(request, t) {
  const field = invalidInjectionNumericField(request);
  if (!field) return null;
  const [channel, key] = field.includes(" · ") ? field.split(" · ") : [null, field];
  const translation = key === "flow_l_per_h" ? "stock.injectionFlow"
    : key === "simultaneous_max_flow_l_per_h" ? "stock.injectionSharedMax"
      : pumpFields.find(([name]) => name === key)?.[1];
  const label = translation ? t(translation) : key;
  return industrialText(t, "Invalid {field}", { field: channel ? channel + " · " + label : label });
}

// Copy only declared calibration, never infer operating pressure or inventory.
// Keep field values separate from the optional, complete operating-point request.
export function applyEquipmentCalibration(pumps, previous, profile, channels) {
  const result = {};
  for (const channel of channels) {
    const point = { ...pumps[channel] };
    const before = previous?.pumps?.[channel];
    const after = profile?.pumps?.[channel];
    if (before || after) {
      const changed = !before || !after || calibrationFields.some(key => before[key] !== after[key]);
      for (const key of calibrationFields) {
        if (after) point[key] = after[key];
        else delete point[key];
      }
      if (changed) delete point.operating_pressure_bar;
    }
    if (Object.keys(point).length) result[channel] = point;
  }
  return result;
}

function injectionReportLines(report, t) {
  const format = (value) => Number(value.toPrecision(6));
  const lines = [t("stock.injectionDraft"), t(`stock.injectionStatus.${report.status}`)];
  if (report.final_flow_l_per_h != null) lines.push(`${t("stock.finalFlow")}: ${format(report.final_flow_l_per_h)}`);
  if (report.carrier_flow_l_per_h != null) lines.push(`${t("stock.injectionCarrierFlow")}: ${format(report.carrier_flow_l_per_h)}`);
  if (report.duration_h != null) lines.push(`${t("stock.duration")}: ${format(report.duration_h)} h`);
  for (const channel of report.channels || []) {
    lines.push(`${channel.channel_id}: ${format(channel.required_flow_l_per_h)} L/h · ${format(channel.required_liters)} L`);
    if (channel.available_runtime_h != null) lines.push(`  ${t("stock.injectionAvailable")}: ${format(channel.available_liters)} L · ${t("stock.duration")}: ${format(channel.available_runtime_h)} h`);
    for (const finding of channel.findings) lines.push(`  ${t(`stock.injectionFinding.${finding}`)}`);
  }
  const capacity = report.simultaneous_capacity;
  if (capacity) {
    lines.push(`${t("stock.injectionSharedTarget")}: ${format(capacity.total_target_flow_l_per_h)} L/h`);
    if (capacity.min_final_flow_l_per_h != null) {
      lines.push(`${t("stock.injectionFinalRange")}: ${format(capacity.min_final_flow_l_per_h)}–${format(capacity.max_final_flow_l_per_h)} L/h`);
    }
  }
  for (const finding of report.findings || []) lines.push(t(`stock.injectionFinding.${finding}`));
  if (report.separate_materials?.length) lines.push(report.separate_materials.join(", "));
  return lines;
}

export function createInjectionDraftView({ api, t, notifications, injectionPanel, injectionRequests, getPlan, isCurrent, getRecipe, getSettings, getChemistryEnabled, getConfirmedAcidReceipt = () => null, onReviewAcidReport, textElement, injectionInput }) {
  let activeEditor = null;
  // Rebuilding controls must not erase the state of an accepted simulation.
  const sessionStates = new Map();
  function renderInjectionControls(saved = null, { preserveDraft = false } = {}) {
    // Only a presentation refresh of the very same plan may carry an unapproved draft.
    // Results, confirmations, sessions and in-flight requests are deliberately not restored.
    const previous = preserveDraft && !saved && activeEditor?.plan === getPlan()
      && activeEditor.panel.isConnected ? activeEditor.capture() : null;
    activeEditor = null;
    injectionRequests.invalidate();
    injectionPanel.replaceChildren(textElement("summary", t("stock.injectionTitle")));
    injectionPanel.hidden = !isCurrent() || !getPlan()?.complete;
    if (injectionPanel.hidden) return;
    const original = getPlan();
    const direct = original.mode === "direct";
    const request = saved ? JSON.parse(JSON.stringify(saved.request)) : previous?.request
      ?? { flow_basis: "final", flow_l_per_h: null, pumps: {} };
    const result = textElement("section", "");
    result.id = "stockInjectionResult";
    const sessionView = createSessionPreviewView({
      direct,
      getEquipment: () => {
        if (equipmentControls.dataset.profilePending === "true" || equipmentControls.dataset.wiredPending === "true"
          || !equipmentProfileCurrent(request.equipment_profile)) return null;
        const malformed = malformedDraftMessage(request, t);
        if (malformed) throw new Error(malformed);
        return { profile: request.equipment_profile, pumps: request.pumps, capacity: request.simultaneous_max_flow_l_per_h };
      },
      activeTankIds: original.tanks.map((tank) => tank.id),
      api, t, textElement, notifications, requestGate: injectionRequests,
      isCurrent: () => isCurrent() && getPlan() === original,
      getPayload: () => ({ recipe: getRecipe(), settings: original.settings, assess_chemistry: getChemistryEnabled() }),
      getConfirmedAcidReceipt,
    });
    const acidCapacityView = createAcidCapacityForm({ api, t, textElement, getConfirmedAcidReceipt, onReviewAcidReport, sessionStates,
      getProfile: () => {
        if (equipmentControls.dataset.profilePending === "true" || equipmentControls.dataset.wiredPending === "true"
          || !equipmentProfileCurrent(request.equipment_profile)) return null;
        return request.equipment_profile;
      },
      isCurrent: () => isCurrent() && getPlan() === original,
      requestGate: injectionRequests,
      getPayload: () => ({ recipe: getRecipe(), settings: original.settings, assess_chemistry: getChemistryEnabled() }),
    });
    const clear = () => {
      injectionRequests.invalidate();
      sessionView.clear();
      acidCapacityView.clear();
      result.replaceChildren();
    };
    const basis = document.createElement("select");
    basis.id = "stockInjectionBasis";
    basis.className = "input-field";
    basis.add(new window.Option(t("stock.finalFlow"), "final"));
    if (!direct) basis.add(new window.Option(t("stock.injectionCarrierFlow"), "carrier"));
    basis.value = request.flow_basis;
    basis.addEventListener("change", () => { request.flow_basis = basis.value; clear(); });
    const label = textElement("label", t("stock.injectionBasis") + " ");
    label.append(basis);
    injectionPanel.append(textElement("p", t("stock.injectionDraft"), "hint"), label,
      injectionInput(t("stock.injectionFlow"), "stockInjectionFlow", (value) => {
        request.flow_l_per_h = value;
        clear();
      }, request.flow_l_per_h));
    injectionPanel.append(injectionInput(t("stock.injectionSharedMax"), "stockInjectionSharedMax", (value) => {
      request.simultaneous_max_flow_l_per_h = value;
      clear();
    }, request.simultaneous_max_flow_l_per_h));
    const channels = direct ? ["direct"] : original.tanks.map((tank) => tank.id);
    let previousProfile = request.equipment_profile || null;
    const pumpInputs = new Map();
    const equipmentEditor = equipmentProfileControls({ api, t, textElement, request, clear, notifications,
      draft: previous?.equipment,
      onGatewayRead: sessionView.setGatewaySnapshot,
      onProfileChange(profile) {
        request.pumps = applyEquipmentCalibration(request.pumps, previousProfile, profile, channels);
        if (profile?.simultaneous_max_flow_l_per_h != null) {
          request.simultaneous_max_flow_l_per_h = profile.simultaneous_max_flow_l_per_h;
        } else if (previousProfile?.simultaneous_max_flow_l_per_h != null) {
          request.simultaneous_max_flow_l_per_h = null;
        }
        previousProfile = profile;
        injectionPanel.querySelector("#stockInjectionSharedMax").value = request.simultaneous_max_flow_l_per_h ?? "";
        for (const [channel, entries] of pumpInputs) {
          for (const [key, input] of entries) input.value = request.pumps[channel]?.[key] ?? "";
        }
      },
    });
    const equipmentControls = equipmentEditor.panel;
    injectionPanel.append(equipmentControls);
    for (const channel of channels) {
      const equipment = document.createElement("details");
      equipment.append(textElement("summary", `${channel} · ${t("stock.injectionEquipment")}`));
      const hasInventory = original.tanks.some((tank) => tank.id === channel && tank.available_liters != null);
      const inputs = new Map();
      pumpInputs.set(channel, inputs);
      for (const [key, translation] of pumpFields.filter(([key]) => !hasInventory || key !== "available_liters")) {
        const field = injectionInput(t(translation), `stockInjection-${channel}-${key}`, (value) => {
          const point = request.pumps[channel] || {};
          if (value == null) delete point[key];
          else point[key] = value;
          if (Object.keys(point).length) request.pumps[channel] = point;
          else delete request.pumps[channel];
          clear();
        }, request.pumps[channel]?.[key]);
        inputs.set(key, field.querySelector("input"));
        equipment.append(field);
      }
      injectionPanel.append(equipment);
    }
    const calculate = textElement("button", t("stock.injectionCalculate"), "btn btn--outline");
    calculate.type = "button";
    calculate.id = "stockInjectionCalculate";
    calculate.addEventListener("click", () => {
      if (equipmentControls.dataset.wiredPending === "true" || equipmentControls.dataset.profilePending === "true") {
        result.replaceChildren(textElement("p", t("stock.wiredRequired")));
        return;
      }
      calculateInjection(original, request, result);
    });
    const restore = textElement("button", t("stock.injectionRestore"), "btn btn--outline");
    restore.type = "button";
    restore.id = "stockInjectionRestore";
    restore.addEventListener("click", () => {
      clear();
      const archived = readInjectionArchive();
      if (!archived) { result.append(textElement("p", t("stock.injectionArchiveMissing"))); return; }
      if ((direct && archived.request.flow_basis !== "final") || !archivedEquipmentMatches(archived.draft)) { result.append(textElement("p", t("stock.injectionArchiveChanged"))); return; }
      renderInjectionControls(archived);
    });
    injectionPanel.append(calculate, restore, result, acidCapacityView.panel, sessionView.panel);
    activeEditor = { plan: original, panel: equipmentControls, capture: () => ({
      request: JSON.parse(JSON.stringify(request)), equipment: equipmentEditor.captureDraft(),
    }) };
    if (saved) { injectionPanel.open = true; calculateInjection(original, request, result, saved); }
  }

  async function calculateInjection(original, injection, output, saved = null) {
    if (!isCurrent() || getPlan() !== original) return;
    if (!equipmentProfileCurrent(injection.equipment_profile)) {
      output.replaceChildren(textElement("p", t("stock.equipmentRevision")));
      return;
    }
    const version = injectionRequests.reserve();
    const malformed = malformedDraftMessage(injection, t);
    if (malformed) { output.replaceChildren(textElement("p", malformed)); return; }
    const submitted = JSON.parse(JSON.stringify(injection));
    const stillCurrent = () => {
      if (!injectionRequests.isCurrent(version) || !isCurrent() || getPlan() !== original) return false;
      if (!equipmentProfileCurrent(submitted.equipment_profile)) {
        output.replaceChildren(textElement("p", t("stock.equipmentRevision")));
        return false;
      }
      return true;
    };
    output.replaceChildren(textElement("p", t("status.loadingData")));
    try {
      const response = await api.planStocks({
        recipe: getRecipe(), settings: getSettings(), assess_chemistry: getChemistryEnabled(), injection: submitted,
      }, t("stock.failed"));
      if (!stillCurrent()) return;
      const draft = response.injection_plan?.controller_draft;
      if (saved && !matchesInjectionArchive(saved, draft)) {
        output.replaceChildren(textElement("p", t("stock.injectionArchiveChanged")));
        return;
      }
      const lines = injectionReportLines(response.injection_plan, t);
      output.replaceChildren(...lines.map((line) => textElement("p", line)));
      const copy = textElement("button", t("stock.injectionCopy"), "btn btn--outline");
      copy.type = "button";
      copy.id = "stockInjectionCopyReport";
      copy.addEventListener("click", async () => {
        if (!stillCurrent()) return;
        try { await notifications.copyText(lines.join("\n")); }
        catch (error) { notifications.reportError(error, t("errors.copyFailed")); }
      });
      output.append(copy);
      if (response.injection_plan.controller_draft) {
        const jsonCopy = textElement("button", t("stock.injectionCopyJson"), "btn btn--outline");
        jsonCopy.type = "button";
        jsonCopy.id = "stockInjectionCopyJson";
        jsonCopy.addEventListener("click", async () => {
          if (!stillCurrent()) return;
          try { await notifications.copyText(JSON.stringify(response.injection_plan.controller_draft, null, 2)); }
          catch (error) { notifications.reportError(error, t("errors.copyFailed")); }
        });
        const save = textElement("button", t("stock.injectionSave"), "btn btn--outline");
        save.type = "button";
        save.id = "stockInjectionSave";
        const notice = textElement("p", saved ? t("stock.injectionArchiveRestored") : "");
        notice.id = "stockInjectionArchiveStatus";
        save.addEventListener("click", () => {
          if (!stillCurrent()) return;
          notice.textContent = t(saveInjectionArchive(submitted, draft) ? "stock.injectionArchiveSaved" : "stock.injectionArchiveFailed");
        });
        output.append(jsonCopy, save, notice);
      }
    } catch (error) {
      if (injectionRequests.isCurrent(version)) output.replaceChildren(textElement("p", industrialError(t, error)));
    }
  }

  return renderInjectionControls;
}
