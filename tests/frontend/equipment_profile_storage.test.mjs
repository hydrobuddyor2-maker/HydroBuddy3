import assert from "node:assert/strict";
import test from "node:test";
import { applyEquipmentCalibration } from "../../frontend/app/injection_draft_view.js";

import { commitEquipmentProfile, equipmentProfileCurrent, readEquipmentProfiles, equipmentNumericDraft, requiredEquipmentNumber } from "../../frontend/app/equipment_profile_view.js";

function fixture() {
  const values = new Map();
  const storage = {
    getItem: (key) => values.get(key) ?? null,
    setItem: (key, value) => values.set(key, value),
  };
  let queue = Promise.resolve();
  const locks = {
    request(name, options, callback) {
      assert.equal(name, "horticalc.equipment_profiles.v1");
      assert.equal(options.mode, "exclusive");
      const next = queue.then(callback);
      queue = next.catch(() => {});
      return next;
    },
  };
  return { values, storage, locks };
}

function descriptor(id, revision, letter) {
  return { profile: { profile_id: id, revision, name: id, transport: "manual" },
    fingerprint: letter.repeat(64), hardware_command: false };
}

test("C9 concurrent writes preserve distinct profiles and reject an obsolete revision", async () => {
  const options = fixture();
  const a = descriptor("a", 1, "a");
  const b = descriptor("b", 1, "b");
  await Promise.all([commitEquipmentProfile(a, null, options), commitEquipmentProfile(b, null, options)]);
  assert.deepEqual(readEquipmentProfiles(options.storage), [a, b]);
  const a2 = descriptor("a", 2, "c");
  const stale = descriptor("a", 3, "d");
  await commitEquipmentProfile(a2, a.fingerprint, options);
  await assert.rejects(commitEquipmentProfile(stale, a.fingerprint, options), /changed/);
  assert.equal(equipmentProfileCurrent(a.profile, options.storage), false);
  assert.equal(equipmentProfileCurrent(a2.profile, options.storage), true);
  assert.equal(equipmentProfileCurrent({ ...a2.profile, name: "different" }, options.storage), false);
  assert.deepEqual(readEquipmentProfiles(options.storage), [b, a2]);
});

test("C9 corrupted storage and unavailable exclusion cannot overwrite records", async () => {
  const options = fixture();
  const a = descriptor("a", 1, "a");
  const key = "horticalc.equipment_profiles.v1";
  for (const raw of ["{damaged", JSON.stringify([a, a]), JSON.stringify([{ ...a, hardware_command: true }]), JSON.stringify([{ ...a, fingerprint: [a.fingerprint] }]),
    JSON.stringify([{ ...a, profile: { ...a.profile, profile_id: 123 } }])]) {
    options.storage.setItem(key, raw);
    await assert.rejects(commitEquipmentProfile(a, null, options));
    assert.equal(options.storage.getItem(key), raw);
    assert.equal(equipmentProfileCurrent(a.profile, options.storage), false);
  }
  options.values.clear();
  await assert.rejects(commitEquipmentProfile(a, null, { ...options, locks: null }), /locking unavailable/);
  assert.equal(options.storage.getItem(key), null);
  assert.equal(await commitEquipmentProfile(a, null, { ...options, isCurrent: () => false }), false);
  assert.equal(options.storage.getItem(key), null);
});

test("C9 declared calibration never infers actual operating pressure or inventory", () => {
  const profile = { pumps: { A: { min_flow_l_per_h: 5, max_flow_l_per_h: 100, calibrated_pressure_bar: 2 } } };
  const expected = { ...profile.pumps.A, available_liters: 20 };
  const selected = applyEquipmentCalibration({ A: { available_liters: 20, operating_pressure_bar: 3 } }, null, profile, ["A", "B"]);
  assert.deepEqual(selected, { A: expected });
  assert.deepEqual(applyEquipmentCalibration({ A: { ...expected, operating_pressure_bar: 2 } }, profile, profile, ["A"]),
    { A: { ...expected, operating_pressure_bar: 2 } });
  assert.deepEqual(applyEquipmentCalibration(selected, profile, null, ["A"]), { A: { available_liters: 20 } });
  const changed = { pumps: { A: { ...profile.pumps.A, calibrated_pressure_bar: 3 } } };
  assert.deepEqual(applyEquipmentCalibration({ A: { ...expected, operating_pressure_bar: 2 } }, profile, changed, ["A"]),
    { A: { ...expected, calibrated_pressure_bar: 3 } });
});


test("C16 equipment storage preserves independently declared motor nameplates", async () => {
  const options = fixture();
  const a = descriptor("a", 1, "a");
  a.profile.pump_nameplates = {
    A: { motor_serial_number: "000123", rated_power_kw: 0.75, rated_voltage_v: 230 },
    B: { motor_serial_number: "000456", rated_voltage_v: 400 },
  };
  await commitEquipmentProfile(a, null, options);
  assert.deepEqual(readEquipmentProfiles(options.storage), [a]);
  const changed = JSON.parse(JSON.stringify(a.profile));
  changed.pump_nameplates.A.rated_power_kw = 1.1;
  assert.equal(equipmentProfileCurrent(changed, options.storage), false);
  assert.equal(equipmentProfileCurrent(a.profile, options.storage), true);
});


test("equipment numeric drafts preserve localized values, zero, absence and malformed text separately", () => {
  for (const raw of ["۱۲٫۵", "١٢٫٥", "12,5", "12.5"]) assert.equal(equipmentNumericDraft(raw), 12.5);
  for (const raw of ["۰", "٠", "0"]) assert.equal(equipmentNumericDraft(raw), 0);
  assert.equal(equipmentNumericDraft(""), undefined);
  for (const raw of ["0x10", "1_000", "Infinity", "۱۲٫۳٫۴", "bad"]) {
    assert.equal(equipmentNumericDraft(raw), raw);
    assert.throws(() => requiredEquipmentNumber(raw, "port"), /Missing or invalid port/);
  }
  assert.throws(() => requiredEquipmentNumber("", "port"), /Missing or invalid port/);
  assert.equal(requiredEquipmentNumber("۵۰۲", "port"), 502);
  assert.equal(requiredEquipmentNumber("۰", "port"), 0);
});


test("equipment identity checking is fail-closed when browser storage access is denied", () => {
  const original = Object.getOwnPropertyDescriptor(globalThis, "localStorage");
  try {
    Object.defineProperty(globalThis, "localStorage", { configurable: true, get() { throw new Error("Access denied"); } });
    assert.equal(equipmentProfileCurrent(null), true);
    assert.equal(equipmentProfileCurrent(descriptor("a", 1, "a").profile), false);
  } finally {
    if (original) Object.defineProperty(globalThis, "localStorage", original);
    else delete globalThis.localStorage;
  }
});

test("equipment storage rejects malformed incoming descriptors before mutation", async () => {
  const options = fixture();
  const a = descriptor("a", 1, "a");
  await commitEquipmentProfile(a, null, options);
  const original = options.storage.getItem("horticalc.equipment_profiles.v1");
  for (const invalid of [{ ...a, hardware_command: true }, { ...a, fingerprint: [a.fingerprint] },
    { ...a, profile: { ...a.profile, profile_id: 123 } }]) {
    await assert.rejects(commitEquipmentProfile(invalid, a.fingerprint, options), /original data retained/);
    assert.equal(options.storage.getItem("horticalc.equipment_profiles.v1"), original);
  }
});
