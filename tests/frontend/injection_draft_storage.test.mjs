import assert from "node:assert/strict";
import test from "node:test";

import { matchesInjectionArchive, readInjectionArchive, saveInjectionArchive, invalidInjectionNumericField } from "../../frontend/app/injection_draft_storage.js";

test("injection archive keeps non-executable draft and rejects stale fingerprints", () => {
  const values = new Map();
  const storage = { getItem: (key) => values.get(key) ?? null, setItem: (key, value) => values.set(key, value) };
  const request = { flow_basis: "carrier", flow_l_per_h: 980, pumps: {} };
  const draft = { schema: "agrinest.injection-targets", schema_version: 1, hardware_command: false,
    authorization: "not_authorized", requires_operator_review: true, preparation_fingerprint: "a".repeat(64),
    draft_fingerprint: "b".repeat(64) };
  assert.equal(readInjectionArchive(storage), null);
  assert.equal(saveInjectionArchive(request, draft, storage), true);
  const saved = readInjectionArchive(storage);
  assert.deepEqual(saved, { version: 1, request, draft });
  assert.equal(matchesInjectionArchive(saved, draft), true);
  assert.equal(matchesInjectionArchive(saved, { ...draft, preparation_fingerprint: "c".repeat(64) }), false);
  assert.equal(matchesInjectionArchive(saved, { ...draft, draft_fingerprint: "c".repeat(64) }), false);
  assert.equal(saveInjectionArchive(request, { ...draft, hardware_command: true }, storage), false);
  assert.equal(matchesInjectionArchive(saved, { ...draft, authorization: "authorized" }), false);
  assert.deepEqual(readInjectionArchive(storage), saved);
  assert.equal(saveInjectionArchive({ ...request, flow_l_per_h: 0 }, draft, storage), false);
  const broken = { getItem: () => { throw new Error("denied"); }, setItem: () => { throw new Error("denied"); } };
  assert.equal(saveInjectionArchive(request, draft, broken), false);
  assert.equal(readInjectionArchive(broken), null);
});

test("malformed injection evidence remains distinct from optional missing readings", () => {
  const request = { flow_basis: "carrier", flow_l_per_h: 980, pumps: {} };
  assert.equal(invalidInjectionNumericField(request), null);
  assert.equal(invalidInjectionNumericField({ ...request, simultaneous_max_flow_l_per_h: null }), null);
  assert.equal(invalidInjectionNumericField({ ...request, flow_l_per_h: "bad" }), "flow_l_per_h");
  assert.equal(invalidInjectionNumericField({ ...request, simultaneous_max_flow_l_per_h: "0x10" }), "simultaneous_max_flow_l_per_h");
  assert.equal(invalidInjectionNumericField({ ...request, pumps: { A: { available_liters: "bad" } } }), "A · available_liters");
  assert.equal(invalidInjectionNumericField({ ...request, pumps: { A: { available_liters: 0 } } }), null);
  const draft = { schema: "agrinest.injection-targets", schema_version: 1, hardware_command: false,
    authorization: "not_authorized", requires_operator_review: true, preparation_fingerprint: "a".repeat(64),
    draft_fingerprint: "b".repeat(64) };
  const storage = { getItem: () => null, setItem: () => assert.fail("Malformed evidence cannot be saved") };
  assert.equal(saveInjectionArchive({ ...request, simultaneous_max_flow_l_per_h: "bad" }, draft, storage), false);
});

test("injection archive refuses malformed pump records, unsafe descriptors and absent storage", () => {
  const request = { flow_basis: "final", flow_l_per_h: 1000, pumps: {} };
  const draft = { schema: "agrinest.injection-targets", schema_version: 1, hardware_command: false,
    authorization: "not_authorized", requires_operator_review: true, preparation_fingerprint: "a".repeat(64),
    draft_fingerprint: "b".repeat(64) };
  const storage = { getItem: () => null, setItem: () => assert.fail("Invalid archive must not be written") };
  for (const pumps of [{ A: null }, { A: [] }, { A: "invalid" }, { main: {} }]) {
    assert.equal(saveInjectionArchive({ ...request, pumps }, draft, storage), false);
  }
  for (const equipment_profile of [{}, { profile: null }, { profile: { profile_id: "a" }, fingerprint: "a".repeat(64), hardware_command: true }]) {
    assert.equal(saveInjectionArchive(request, { ...draft, equipment_profile }, storage), false);
    assert.equal(readInjectionArchive({ getItem: () => JSON.stringify({ version: 1, request, draft: { ...draft, equipment_profile } }) }), null);
  }
  assert.equal(saveInjectionArchive(request, draft, null), false);
  assert.equal(readInjectionArchive(null), null);
});
