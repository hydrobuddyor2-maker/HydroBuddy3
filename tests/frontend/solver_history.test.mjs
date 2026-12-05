import assert from "node:assert/strict";
import test from "node:test";

import {
  compactSolverHistoryPreview,
  formatSolverHistorySummary,
} from "../../frontend/app/history.js";
import { buildReviewedSolverPrintableText, buildSolverPrintableText, manualReportAllowed } from "../../frontend/app/solver_printable.js";
import { createUnitService } from "../../frontend/app/units.js";

const t = (key, params = {}) => `${key}${params.unit ? ` (${params.unit})` : ""}`;

test("solver history summaries follow current volume units and retain compact NPK targets", () => {
  const units = createUnitService();
  const entry = {
    created_at: "invalid",
    liters: 10,
    targets_mg_per_l: { N_total: 100, P: 20, K: 150 },
  };

  assert.equal(
    formatSolverHistorySummary(entry, { locale: "en", units }),
    "– · 10 L · N100/P20/K150",
  );
  units.setVolumeUnit("us_gallon");
  assert.match(formatSolverHistorySummary(entry, { locale: "en", units }), /2\.6417 US gal/);
});

test("printable solver history uses stored fertilizer kinds and canonical calculation data", () => {
  const units = createUnitService();
  const result = {
    solver_model: "mass_nnls",
    fertilizers: [
      { name: "Solid", grams: 10 },
      { name: "Liquid", grams: 20 },
    ],
    targets_mg_per_l: { N_total: 100 },
    achieved_elements_mg_per_l: { N_total: 99 },
    errors_mg_per_l: { N_total: -1 },
  };
  const calculation = {
    npk_metrics: { npk_all_pct: "1-2-3" },
    ec: { ec_mS_per_cm: { "25.0": 1.2, "18.0": 1.1 } },
    elements_mg_per_l: { N_total: 99, K: 150 },
  };

  const text = buildSolverPrintableText({
    result,
    calculation,
    liters: 10,
    osmosisPercent: 25,
    fertilizerKinds: { Solid: "solid", Liquid: "liquid" },
    t,
    units,
  });

  assert.match(text, /Solid\s+10\s+g/);
  assert.match(text, /Liquid\s+20\s+mL/);
  assert.match(text, /1-2-3/);
  assert.match(text, /1\.200/);
  assert.match(text, /N\s+100\s+99\s+-1/);
});

test("solver printout distinguishes missing and provisional EC from measured zero", () => {
  const units = createUnitService();
  const ec = { ec_mS_per_cm: { "25.0": null, "18.0": 0 } };
  const print = (calculation) => buildSolverPrintableText({ calculation, t, units, liters: 1000 });
  assert.match(print({ ec }), /common\.ec 25°C\s+-/);
  assert.match(print({ ec }), /common\.ec 18°C\s+0\.000/);
  assert.match(print({ ec, water_calculation_provisional: true }), /common\.ec 18°C\s+-/);
});

test("solver history hover preview is a bounded excerpt with a dialog hint", () => {
  const text = Array.from({ length: 24 }, (_, index) => `line ${index + 1}`).join("\n");
  const preview = compactSolverHistoryPreview(text, "Click for the complete output", 5);

  assert.equal(
    preview,
    "line 1\nline 2\nline 3\nline 4\nline 5\n\n… Click for the complete output",
  );
  assert.equal(compactSolverHistoryPreview("line 1\nline 2", "More", 5), "line 1\nline 2");
});

test("manual report override never changes the dose or unlocks unverified stock instructions", () => {
  const units = createUnitService();
  const result = {
    liters: 1000,
    solver_model: "mass_nnls",
    fertilizers: [{ name: "Calcium material", grams: 269.078 }],
    targets_mg_per_l: { Ca: 100 },
    achieved_elements_mg_per_l: { Ca: 60 },
    nutrient_diagnostics: {
      feasibility: {
        application_status: "draft_only", status: "infeasible", warnings: [],
        constraint_checks: { Ca: { basis: "declared", status: "within", minimum_mg_per_l: null, maximum_mg_per_l: 60, final_mg_per_l: 60 } },
      },
      manual_nutrient_limits: { can_export_with_warning: true, violations: [], target_deviations: ["Ca"] },
      elements: { Ca: { target_mg_per_l: 100, final_mg_per_l: 60, delta_mg_per_l: -40, water_mg_per_l: 10, fertilizer_mg_per_l: 50 } },
    },
    delivery_checks: { can_apply: false, can_export_manual: true, blocking_reasons: ["nutrient_targets_unverified"] },
    delivery_plan: { exportable: true, mode: "direct" },
  };
  const before = JSON.stringify(result);
  const translate = (key, params = {}) => `${key} ${Object.values(params).join(" ")}`;
  const options = { result, units, t: translate, liters: 1000 };
  const strict = buildReviewedSolverPrintableText(options);
  const permissive = buildReviewedSolverPrintableText({ ...options, allowManualReport: true });
  assert.doesNotMatch(strict, /Calcium material/);
  assert.match(permissive, /Calcium material\s+269\.078/);
  assert.match(permissive, /solver\.diagnostic\.targetDeviation Ca 100 60 -40/);
  assert.match(permissive, /solver\.diagnostic\.manualAdvisory/);
  assert.equal(JSON.stringify(result), before);
  assert.equal(buildReviewedSolverPrintableText(options), strict);
  // Non-nutrient delivery blockers remain authoritative even when the farmer opts in.
  const blocked = { ...result, delivery_checks: { ...result.delivery_checks, can_export_manual: false, blocking_reasons: ["pair_risk"] } };
  assert.equal(manualReportAllowed(blocked), false);
  assert.doesNotMatch(buildReviewedSolverPrintableText({ ...options, result: blocked, allowManualReport: true }), /Calcium material/);
  const unknown = { ...result, nutrient_diagnostics: { ...result.nutrient_diagnostics, manual_nutrient_limits: { can_export_with_warning: false } } };
  assert.equal(manualReportAllowed(unknown), false);
  assert.doesNotMatch(buildReviewedSolverPrintableText({ ...options, result: unknown, allowManualReport: true }), /Calcium material/);
});
