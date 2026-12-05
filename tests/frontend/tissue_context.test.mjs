import test from "node:test";
import assert from "node:assert/strict";
import { tissueNutritionContext } from "../../frontend/app/plant_tissue.js";

const input = { composition: { N: 4, Fe: null, K: 0 }, wue_g_dry_per_l: 3 };
const result = { method: "hydrobuddy-tissue-wue-dry-mass", targets_mg_per_l: { N_total: 120, Fe: null, K: 0 } };

test("tissue context is opt-in and clears when no current result", () => {
  assert.equal(tissueNutritionContext(false, "tissue", result, input), null);
  assert.equal(tissueNutritionContext(true, "tissue", null, input), null);
  assert.equal(tissueNutritionContext(true, "tissue", result, null), null);
});

test("tissue context preserves raw input, zero, unknown and scientific result without shared mutation", () => {
  const context = tissueNutritionContext(true, "tissue", result, input);
  assert.deepEqual(context, { mode: "tissue", input, result });
  context.result.targets_mg_per_l.N_total = 999;
  assert.equal(result.targets_mg_per_l.N_total, 120);
});

test("diagnostic context is allowed; commercial and incompatible results are excluded", () => {
  const diagnosis = { reference_id: "pepper_veg", rows: [{ element: "N", value: 4, status: "sufficient" }] };
  assert.deepEqual(tissueNutritionContext(true, "diagnosis", diagnosis, input).result, diagnosis);
  assert.equal(tissueNutritionContext(true, "diagnosis", result, input), null);
  assert.equal(tissueNutritionContext(true, "commercial", result, input), null);
});
