import test from "node:test";
import assert from "node:assert/strict";
import { soilNutritionContext } from "../../frontend/app/science_context_view.js";
const input = { measurements: { P: { value: 0, unit: "mg/kg_dry_soil", method: "olsen" } } };
const result = { field_use_approved: false, measurements: input.measurements, professional_report: {} };
test("soil context is opt-in and preserves original units and zero without shared mutation", () => {
  assert.equal(soilNutritionContext(false, input, result), null);
  assert.equal(soilNutritionContext(true, null, result), null);
  assert.equal(soilNutritionContext(true, input, {}), null);
  const context = soilNutritionContext(true, input, result);
  assert.equal(context.input.measurements.P.value, 0);
  assert.equal(context.input.measurements.P.unit, "mg/kg_dry_soil");
  context.input.measurements.P.value = 10;
  assert.equal(input.measurements.P.value, 0);
});
