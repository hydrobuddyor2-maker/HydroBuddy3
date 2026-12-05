import assert from "node:assert/strict";
import test from "node:test";

import {
  catalogueStorageReferences, createBrowserSnapshotStore, migrateStoredSelections, remapSolverCatalogueState,
  readCatalogueSelection, saveCatalogueSelection,
} from "../../frontend/app/browser_catalogue_storage.js";
import { LAST_SOLUTION_CALCULATED_KEY } from "../../frontend/app/constants.js";

function memoryStorage(values = {}) {
  const data = new Map(Object.entries(values));
  return {
    get length() { return data.size; },
    key: (index) => [...data.keys()][index] ?? null,
    getItem: (key) => data.get(key) ?? null,
    setItem: (key, value) => data.set(key, value),
    removeItem: (key) => data.delete(key),
  };
}
const catalogue = [
  { name: "Renamed nitrate", chemical_catalogue_identity: { persisted_id: "fert-0001", legacy_names: ["Old nitrate"] } },
  { name: "Custom", chemical_catalogue_identity: { persisted_id: null } },
];

test("all browser contexts migrate to IDs without losing custom or unavailable references", () => {
  const key = "last_fertilizers_allowed::global";
  const other = "last_fertilizers_allowed::custom.yml";
  const storage = memoryStorage({
    [key]: '["Old nitrate", "Custom", "Unavailable"]',
    [other]: '["Renamed nitrate"]',
    unrelated: "unchanged",
  });
  migrateStoredSelections(catalogue, storage);
  assert.deepEqual(JSON.parse(storage.getItem(key)), ["fert-0001", "Custom", "Unavailable"]);
  assert.deepEqual(JSON.parse(storage.getItem(other)), ["fert-0001"]);
  assert.equal(storage.getItem("horticalc.catalogue_v1_backup::" + key), '["Old nitrate", "Custom", "Unavailable"]');
  assert.equal(storage.getItem("unrelated"), "unchanged");
  const refs = catalogueStorageReferences(catalogue);
  assert.equal(refs.restored("fert-0001"), "Renamed nitrate");
  assert.equal(refs.restored("Old nitrate"), "Renamed nitrate");
  const count = storage.length;
  migrateStoredSelections(catalogue, storage);
  assert.equal(storage.length, count);
});

test("ambiguous migration does not replace the original selection", () => {
  const key = "last_fertilizers_allowed::global";
  const original = '["Old nitrate","Renamed nitrate"]';
  const storage = memoryStorage({ [key]: original });
  assert.throws(() => migrateStoredSelections(catalogue, storage), /collision/);
  assert.equal(storage.getItem(key), original);
});

test("snapshot store backs up migration and serializes writes without changing restored values", async () => {
  const key = LAST_SOLUTION_CALCULATED_KEY;
  const original = '{"fertilizers":[{"name":"Old nitrate","grams":12}]}';
  const storage = memoryStorage({ [key]: original });
  const refs = catalogueStorageReferences(catalogue);
  const convert = async (value) => ({
    stable: { ...value, fertilizers: value.fertilizers.map((row) => ({ ...row, name: refs.stable(row.name) })) },
    restored: { ...value, fertilizers: value.fertilizers.map((row) => ({ ...row, name: refs.restored(row.name) })) },
  });
  const store = createBrowserSnapshotStore({ convert, storage });
  const restored = await store.restore();
  assert.equal(restored.fertilizers[0].name, "Renamed nitrate");
  assert.equal(JSON.parse(storage.getItem(key)).fertilizers[0].name, "fert-0001");
  assert.equal(storage.getItem("horticalc.catalogue_v1_backup::" + key), original);
  await Promise.all([store.save({ fertilizers: [{ name: "Renamed nitrate", grams: 20 }] }),
    store.save({ fertilizers: [{ name: "Renamed nitrate", grams: 30 }] })]);
  assert.equal((await store.restore()).fertilizers[0].grams, 30);
  assert.equal(storage.getItem("horticalc.catalogue_v1_backup::" + key), original);
});

test("failed conversion preserves the browser snapshot", async () => {
  const key = LAST_SOLUTION_CALCULATED_KEY;
  const original = '{"liters":1000}';
  const storage = memoryStorage({ [key]: original });
  const store = createBrowserSnapshotStore({ convert: async () => { throw new Error("collision"); }, storage });
  await assert.rejects(store.restore(), /collision/);
  assert.equal(storage.getItem(key), original);
});


test("catalogue refresh preserves fixed dose and pH role by ID, but removes deleted materials", () => {
  const previous = [
    { name: "Old nitrate", chemical_catalogue_identity: { persisted_id: "fert-0001" } },
    { name: "Deleted", chemical_catalogue_identity: { persisted_id: "fert-0002" } },
    { name: "Custom" },
  ];
  const result = remapSolverCatalogueState(previous, catalogue, ["Old nitrate", "Deleted", "Custom"],
    { "Old nitrate": 125, Deleted: 9, Custom: 17.5 }, new Set(["Old nitrate", "Deleted"]));
  assert.deepEqual(result, { allowed: ["Renamed nitrate", "Custom"],
    fixed: { "Renamed nitrate": 125, Custom: 17.5 }, adjusters: ["Renamed nitrate"] });
});


test("failed migration preflights every context; explicit clear archives the damaged one", () => {
  const key = "last_fertilizers_allowed::global";
  const bad = "last_fertilizers_allowed::broken.yml";
  const original = '["Old nitrate"]';
  const corrupt = '["Old nitrate","Renamed nitrate"]';
  const storage = memoryStorage({ [key]: original, [bad]: corrupt });
  assert.throws(() => migrateStoredSelections(catalogue, storage), /collision/);
  assert.equal(storage.getItem(key), original);
  assert.equal(storage.getItem(bad), corrupt);
  assert.throws(() => readCatalogueSelection(catalogue, bad, storage), /collision/);
  assert.throws(() => saveCatalogueSelection(catalogue, bad, [], { storage }), /collision/);
  assert.equal(storage.getItem(bad), corrupt);
  saveCatalogueSelection(catalogue, bad, [], { storage, recover: true });
  assert.equal(storage.getItem("horticalc.catalogue_recovery::" + bad), corrupt);
  assert.deepEqual(readCatalogueSelection(catalogue, bad, storage), []);
  migrateStoredSelections(catalogue, storage);
  assert.deepEqual(JSON.parse(storage.getItem(key)), ["fert-0001"]);
});

test("malformed snapshot blocks saves until explicitly archived", async () => {
  const key = LAST_SOLUTION_CALCULATED_KEY;
  const corrupt = '{"fertilizers":';
  const storage = memoryStorage({ [key]: corrupt });
  const convert = async (value) => ({ stable: value, restored: value });
  const store = createBrowserSnapshotStore({ convert, storage });
  await assert.rejects(store.restore(), SyntaxError);
  await assert.rejects(store.save({ liters: 123 }), /requires recovery/);
  assert.equal(storage.getItem(key), corrupt);
  await store.recover();
  assert.equal(storage.getItem("horticalc.catalogue_recovery::" + key), corrupt);
  assert.equal(storage.getItem(key), null);
  await store.save({ liters: 123 });
  assert.deepEqual(await store.restore(), { liters: 123 });
});

test("legacy stock and catalogue conversion are atomic; retry after a transient error", async () => {
  const key = LAST_SOLUTION_CALCULATED_KEY;
  const original = '{"liters":1000,"stock_solution":{"schema_version":1}}';
  const storage = memoryStorage({ [key]: original });
  let fail = true;
  const store = createBrowserSnapshotStore({
    storage, migrateStock: async () => ({ schema_version: 2 }),
    convert: async (value) => {
      if (fail) throw new Error("Temporary unavailable");
      return { stable: value, restored: value };
    },
  });
  await assert.rejects(store.restore(), /Temporary unavailable/);
  assert.equal(storage.getItem(key), original);
  assert.equal(storage.getItem(key + "_stock_backup"), null);
  await assert.rejects(store.save({ liters: 2 }), /requires recovery/);
  fail = false;
  assert.equal((await store.restore()).stock_solution.schema_version, 2);
  assert.equal(storage.getItem(key + "_stock_backup"), original);
  assert.equal(storage.getItem("horticalc.catalogue_v1_backup::" + key), original);
});

test("recovery backup write failure never removes original data", async () => {
  const key = LAST_SOLUTION_CALCULATED_KEY;
  const storage = memoryStorage({ [key]: "broken" });
  storage.setItem = () => { throw new Error("quota exceeded"); };
  const store = createBrowserSnapshotStore({ storage, convert: async (value) => ({ stable: value, restored: value }) });
  await assert.rejects(store.restore(), SyntaxError);
  await assert.rejects(store.recover(), /quota exceeded/);
  assert.equal(storage.getItem(key), "broken");
  await assert.rejects(store.save({ liters: 2 }), /requires recovery/);
});
