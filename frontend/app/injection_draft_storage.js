import { storageGet, storageSet } from "./storage.js";

const key = "horticalc.injection_draft.v1";

function fingerprint(value) {
  return typeof value === "string" && /^[a-f0-9]{64}$/.test(value);
}

function safeDraft(draft) {
  return draft?.schema === "agrinest.injection-targets" && draft.schema_version === 1
    && draft.hardware_command === false && draft.authorization === "not_authorized"
    && draft.requires_operator_review === true && fingerprint(draft.preparation_fingerprint)
    && fingerprint(draft.draft_fingerprint)
    && (draft.equipment_profile == null || (
      typeof draft.equipment_profile.profile?.profile_id === "string"
      && fingerprint(draft.equipment_profile.fingerprint)
      && draft.equipment_profile.hardware_command === false));
}

// Preserve the distinction between absent optional evidence and a malformed draft.
export function invalidInjectionNumericField(request) {
  const valid = value => value == null || Number.isFinite(value);
  for (const key of ["flow_l_per_h", "simultaneous_max_flow_l_per_h"]) {
    if (!valid(request?.[key])) return key;
  }
  for (const [channel, point] of Object.entries(request?.pumps || {})) {
    if (!/^(?:[A-L]|direct)$/.test(channel) || !point || typeof point !== "object" || Array.isArray(point)) return channel;
    for (const key of ["min_flow_l_per_h", "max_flow_l_per_h", "calibrated_pressure_bar", "operating_pressure_bar", "available_liters"]) {
      if (!valid(point?.[key])) return channel + " · " + key;
    }
  }
  return null;
}

function validRequest(request) {
  return request && ["carrier", "final"].includes(request.flow_basis)
    && Number.isFinite(request.flow_l_per_h) && request.flow_l_per_h > 0
    && request.pumps && typeof request.pumps === "object" && !Array.isArray(request.pumps)
    && invalidInjectionNumericField(request) === null;
}

export function saveInjectionArchive(request, draft, storage) {
  if (!validRequest(request) || !safeDraft(draft)) return false;
  try {
    const target = storage === undefined ? globalThis.localStorage : storage;
    if (!target || typeof target.setItem !== "function") return false;
    return storageSet(key, { version: 1, request, draft }, target);
  } catch { return false; }
}

export function readInjectionArchive(storage) {
  try {
    const target = storage === undefined ? globalThis.localStorage : storage;
    const saved = target ? storageGet(key, null, target) : null;
    if (saved?.version !== 1 || !validRequest(saved.request) || !safeDraft(saved.draft)) return null;
    return saved;
  } catch { return null; }
}

// Never render or execute saved output. The current core must reproduce it first.
export function matchesInjectionArchive(saved, recalculated) {
  return safeDraft(saved?.draft) && safeDraft(recalculated)
    && saved.draft.preparation_fingerprint === recalculated.preparation_fingerprint
    && saved.draft.draft_fingerprint === recalculated.draft_fingerprint;
}
