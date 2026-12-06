import test from "node:test";
import assert from "node:assert/strict";
import { farmerReportText } from "../../frontend/app/farmer_report.js";
test("farmer report preserves zero, units and advisory in the same readable export", () => {
  const root = { children: [{ textContent: "P: 0 mg/kg" }, { textContent: "Verify extraction method" }] };
  assert.equal(farmerReportText(root), "Agrinest NutriLab\n\nP: 0 mg/kg\n\nVerify extraction method");
});
