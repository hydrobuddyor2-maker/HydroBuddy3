import assert from "node:assert/strict";
import test from "node:test";
import { readFileSync } from "node:fs";
import { CHEMISTRY_BASES, explicitChemistryPointsValid } from "../../frontend/app/stock_explicit_chemistry_view.js";

test("local mixing controls use the real equilibrium component set", () => {
  const data = JSON.parse(readFileSync(new URL("../../src/horticalc/chemistry_25c.json", import.meta.url), "utf8"));
  assert.deepEqual(CHEMISTRY_BASES, data.bases);
});
test("local mixing validates explicit solvent, carbon and signed charge", () => {
  const p = { temperature_c: 25, measured_ph: 7, allocate_solids: false, phase_scope: "selected",
    streams: [{ solvent_kg: 1, residual_charge_eq_per_kg_water: 0, totals_mol_per_kg_water: { "CO3-2": 0, "Ca+2": 0.001 } }] };
  assert.equal(explicitChemistryPointsValid({ P1: p }), true);
  assert.equal(explicitChemistryPointsValid({ P1: { ...p, streams: [] } }), false);
  assert.equal(explicitChemistryPointsValid({ P1: { ...p, streams: [{ ...p.streams[0], residual_charge_eq_per_kg_water: null }] } }), false);
  assert.equal(explicitChemistryPointsValid({ P1: { ...p, streams: [{ ...p.streams[0], totals_mol_per_kg_water: {} }] } }), false);
  assert.equal(explicitChemistryPointsValid({ P1: { ...p, measured_ph: NaN } }), false);
  assert.equal(explicitChemistryPointsValid(undefined), true);
});

test("invalid optional point evidence cannot turn into missing data on JSON roundtrip", () => {
  const point = { temperature_c: 25, measured_ph: "6..7", allocate_solids: false, phase_scope: "selected",
    streams: [{ solvent_kg: 1, residual_charge_eq_per_kg_water: 0, totals_mol_per_kg_water: { "CO3-2": 0 } }] };
  assert.equal(explicitChemistryPointsValid({ P1: point }), false);
  assert.equal(explicitChemistryPointsValid(JSON.parse(JSON.stringify({ P1: point }))), false);
  assert.equal(explicitChemistryPointsValid({ P1: null }), false);
  assert.equal(explicitChemistryPointsValid([]), false);
  assert.equal(explicitChemistryPointsValid({ P1: { ...point, measured_ph: null } }), true);
});
