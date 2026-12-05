import assert from "node:assert/strict";
import test from "node:test";
import en from "../../frontend/i18n/en.js";
import solverAlternatives from "../../frontend/i18n/solver_alternatives.js";
import { renderRecommendationStatus } from "../../frontend/app/solver_rendering.js";

import {
  activeFixedAmountCount,
  buildNutrientSolutionPayload,
  buildSolvePayload,
  nutrientSolutionHasSetup,
} from "../../frontend/app/solver_payload.js";

test("target-only profiles omit every Solver setup field", () => {
  assert.deepEqual(buildNutrientSolutionPayload({
    name: "Leaf target",
    targets: { N_total: 120, K: 180 },
    includeSetup: false,
    liters: 10,
    waterProfile: "tap.yml",
    waterMgPerL: { Ca: 10 },
    roMgPerL: { Ca: 0 },
    osmosisPercent: 25,
    allowedFertilizers: ["A"],
    fixedGrams: { A: 2 },
    ureaAsNh4: true,
    solverConfig: { solver_model: "mass_nnls" },
  }), {
    name: "Leaf target",
    source: "Horticalc UI",
    targets_mg_per_l: { N_total: 120, K: 180 },
  });
});

test("Solver setup profiles preserve inputs and only positive fixed amounts", () => {
  const payload = buildNutrientSolutionPayload({
    name: "Fixed micronutrients",
    targets: { N_total: 100 },
    includeSetup: true,
    liters: 10,
    waterProfile: "tap.yml",
    osmosisPercent: 15,
    allowedFertilizers: ["Compo Fetrilon Combi 1", "ICL Nova PeKacid 0-60-20"],
    fixedGrams: {
      "Compo Fetrilon Combi 1": 2,
      "ICL Nova PeKacid 0-60-20": 6,
      Unused: 0,
    },
    ureaAsNh4: false,
    solverConfig: { solver_model: "hierarchical" },
  });

  assert.deepEqual(payload, {
    name: "Fixed micronutrients",
    source: "Horticalc UI",
    targets_mg_per_l: { N_total: 100 },
    liters: 10,
    water_profile: "tap",
    osmosis_percent: 15,
    fertilizers_allowed: ["Compo Fetrilon Combi 1", "ICL Nova PeKacid 0-60-20"],
    fixed_grams: {
      "Compo Fetrilon Combi 1": 2,
      "ICL Nova PeKacid 0-60-20": 6,
    },
    urea_as_nh4: false,
    solver_config: { solver_model: "hierarchical" },
  });
  assert.equal(nutrientSolutionHasSetup(payload), true);
  assert.equal(activeFixedAmountCount(payload.fixed_grams), 2);
});

test("profiles containing only solver_config still report saved setup", () => {
  assert.equal(nutrientSolutionHasSetup({
    name: "Legacy",
    targets_mg_per_l: { K: 100 },
    solver_config: { solver_model: "mass_nnls" },
  }), true);
  assert.equal(nutrientSolutionHasSetup({ targets_mg_per_l: { K: 100 } }), false);
});

test("declared pH role is retained only for positive fixed doses", () => {
  const setup = {
    liters: 1000, waterProfile: "tap", waterMgPerL: { P: 0 }, roMgPerL: { P: 2 },
    osmosisPercent: 20, allowedFertilizers: ["Acid", "MKP"], fixedGrams: { Acid: 10, MKP: 0 },
    phAdjusterNames: ["Acid", "MKP"], targets: { P: 16 }, targetValues: { P: 16 },
    includeSetup: true, name: "Role", solverConfig: {},
  };
  assert.deepEqual(buildSolvePayload(setup).ph_adjuster_names, ["Acid"]);
  const profile = buildNutrientSolutionPayload(setup);
  assert.deepEqual(profile.ph_adjuster_names, ["Acid"]);
  assert.deepEqual(profile.water_mg_l, { P: 0 });
  assert.deepEqual(profile.ro_mg_per_l, { P: 2 });
  assert.deepEqual(buildSolvePayload(setup).water_profile.ro_mg_per_l, { P: 2 });
});


test("recommendation exposes priced alternatives and their costs per cubic meter", () => {
  const output = { textContent: "" };
  const t = (key, params = {}) => (en[key] ?? solverAlternatives.en[key]).replace(/\{(\w+)\}/g, (_, name) => params[name]);
  renderRecommendationStatus(output, {
    recommended_names: ["A"], candidate_names: ["A", "B"], selected_alternative: "all_bank",
    alternatives: {
      all_bank: { cost: { total_cost: 0, cost_per_m3: 0 } },
      focused_bank: {},
      farmer_selected: { cost: { total_cost: 10, cost_per_m3: 5 } },
    },
    delivery_checks: { can_apply: true },
  }, t, String);
  assert.match(output.textContent, /Whole catalogue · Total cost 0 · Cost per m³ 0/);
  assert.match(output.textContent, /Grower-selected products · Total cost 10 · Cost per m³ 5/);
  assert.doesNotMatch(output.textContent, /Focused catalogue/);
});
