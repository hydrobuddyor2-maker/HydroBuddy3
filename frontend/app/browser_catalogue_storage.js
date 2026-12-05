import { LAST_FERTILIZERS_ALLOWED_CONTEXT_KEY_PREFIX, LAST_SOLUTION_CALCULATED_KEY } from "./constants.js";

// Only persisted IDs are written. Historical installations without an
// ID column retain their existing keys.
export function catalogueStorageReferences(catalogue = []) {
  const active = new Map(catalogue.map((row) => [row.name, row]));
  const ids = new Map();
  const aliases = new Map();
  for (const row of catalogue) {
    const identity = row.chemical_catalogue_identity;
    const id = identity?.persisted_id;
    if (!id) continue;
    if (ids.has(id) || (active.has(id) && row.name !== id)) throw new Error("Ambiguous catalogue identifier");
    ids.set(id, row.name);
    for (const oldName of identity.legacy_names || []) {
      if (!active.has(oldName)) {
        if (aliases.has(oldName) && aliases.get(oldName) !== id) throw new Error("Ambiguous catalogue alias");
        aliases.set(oldName, id);
      }
    }
  }
  const stable = (name) => active.get(name)?.chemical_catalogue_identity?.persisted_id || aliases.get(name) || name;
  const restored = (name) => ids.get(stable(name)) || name;
  return { stable, restored, enabled: ids.size > 0 };
}

// Preserve all editable solver references as one catalogue-refresh operation.
export function remapSolverCatalogueState(previousCatalogue, nextCatalogue, allowed, fixed, adjusters) {
  const previous = catalogueStorageReferences(previousCatalogue);
  const next = catalogueStorageReferences(nextCatalogue);
  const available = new Set(nextCatalogue.map((row) => row.name));
  const resolve = (name) => next.restored(previous.stable(name));
  const nextAllowed = convertSelection(allowed, resolve).filter((name) => available.has(name));
  const allowedSet = new Set(nextAllowed);
  const nextFixed = Object.fromEntries(Object.entries(fixed)
    .map(([name, dose]) => [resolve(name), dose]).filter(([name]) => allowedSet.has(name)));
  const nextAdjusters = [...adjusters].map(resolve).filter((name) => allowedSet.has(name) && nextFixed[name] > 0);
  return { allowed: nextAllowed, fixed: nextFixed, adjusters: nextAdjusters };
}

function backupAndReplace(key, value, storage) {
  const original = storage.getItem(key);
  const next = JSON.stringify(value);
  if (original === next) return;
  const backupKey = "horticalc.catalogue_v1_backup::" + key;
  if (original !== null && storage.getItem(backupKey) === null) storage.setItem(backupKey, original);
  storage.setItem(key, next);
}

function convertSelection(names, convert) {
  const converted = names.map(convert);
  if (new Set(converted).size !== new Set(names).size) throw new Error("Fertilizer identifier collision in browser selection");
  return converted;
}

function readSelection(key, storage) {
  const raw = storage.getItem(key);
  if (raw === null) return null;
  const names = JSON.parse(raw);
  if (!Array.isArray(names) || !names.every((name) => typeof name === "string")) {
    throw new Error("Invalid saved fertilizer selection: " + key);
  }
  return names;
}

function archiveRaw(key, raw, storage) {
  if (raw === null) return;
  let candidate = key;
  let suffix = 2;
  while (storage.getItem(candidate) !== null && storage.getItem(candidate) !== raw) {
    candidate = key + "-" + suffix++;
  }
  if (storage.getItem(candidate) === null) storage.setItem(candidate, raw);
}

export function readCatalogueSelection(catalogue, key, storage = globalThis.localStorage) {
  const names = readSelection(key, storage);
  if (names === null) return null;
  const refs = catalogueStorageReferences(catalogue);
  const available = new Set(catalogue.map((row) => row.name));
  return convertSelection(names, refs.restored).filter((name) => available.has(name));
}

export function saveCatalogueSelection(catalogue, key, names, { recover = false, storage = globalThis.localStorage } = {}) {
  const refs = catalogueStorageReferences(catalogue);
  const converted = convertSelection(names, refs.stable);
  try {
    const original = readSelection(key, storage);
    if (original !== null) convertSelection(original, refs.stable);
  } catch (error) {
    // Only the explicit Clear action is allowed to replace a damaged context.
    if (!recover) throw error;
    archiveRaw("horticalc.catalogue_recovery::" + key, storage.getItem(key), storage);
  }
  storage.setItem(key, JSON.stringify(converted));
}

export function migrateStoredSelections(catalogue, storage = globalThis.localStorage) {
  const refs = catalogueStorageReferences(catalogue);
  if (!refs.enabled || !storage) return;
  // Preflight every context before writing any transformed selection.
  const keys = Array.from({ length: storage.length }, (_, index) => storage.key(index))
    .filter((key) => key?.startsWith(LAST_FERTILIZERS_ALLOWED_CONTEXT_KEY_PREFIX));
  const pending = keys.map((key) => [key, convertSelection(readSelection(key, storage), refs.stable)]);
  for (const [key, value] of pending) backupAndReplace(key, value, storage);
}

function snapshotObject(value) {
  if (!value || typeof value !== "object" || Array.isArray(value)) {
    throw new Error("Invalid browser snapshot");
  }
  return value;
}

export function createBrowserSnapshotStore({ convert, migrateStock, storage = globalThis.localStorage }) {
  let queue = Promise.resolve();
  let blocked = false;
  let initialized = false;
  function save(snapshot) {
    const copy = JSON.parse(JSON.stringify(snapshot));
    const operation = queue.then(async () => {
      if (blocked || (!initialized && storage.getItem(LAST_SOLUTION_CALCULATED_KEY) !== null)) {
        throw new Error("Saved snapshot requires recovery before replacement");
      }
      const result = await convert(copy);
      storage.setItem(LAST_SOLUTION_CALCULATED_KEY, JSON.stringify(snapshotObject(result.stable)));
      initialized = true;
    });
    // Keep write order, even after an individual failed save.
    queue = operation.catch(() => {});
    return operation;
  }
  async function restore() {
    await queue;
    blocked = true;
    const raw = storage.getItem(LAST_SOLUTION_CALCULATED_KEY);
    if (raw === null) {
      initialized = true;
      blocked = false;
      return null;
    }
    const original = snapshotObject(JSON.parse(raw));
    const legacyStock = original.stock_solution && original.stock_solution.schema_version !== 2;
    const candidate = legacyStock
      ? { ...original, stock_solution: await migrateStock(original.stock_solution) }
      : original;
    const result = await convert(candidate);
    const stable = snapshotObject(result.stable);
    const restored = snapshotObject(result.restored);
    // Never partially commit stock migration before catalogue conversion succeeds.
    if (legacyStock) archiveRaw(LAST_SOLUTION_CALCULATED_KEY + "_stock_backup", raw, storage);
    if (JSON.stringify(original) !== JSON.stringify(stable)) {
      backupAndReplace(LAST_SOLUTION_CALCULATED_KEY, stable, storage);
    }
    initialized = true;
    blocked = false;
    return restored;
  }
  async function recover() {
    await queue;
    if (!blocked) throw new Error("No failed snapshot recovery");
    const raw = storage.getItem(LAST_SOLUTION_CALCULATED_KEY);
    archiveRaw("horticalc.catalogue_recovery::" + LAST_SOLUTION_CALCULATED_KEY, raw, storage);
    storage.removeItem(LAST_SOLUTION_CALCULATED_KEY);
    initialized = true;
    blocked = false;
  }
  return { save, restore, recover };
}
