import { stockNumericDraftValid } from "../../frontend/app/stock_explicit_chemistry_view.js";
import assert from "node:assert/strict";
import test from "node:test";
import en from "../../frontend/i18n/en.js";
import { buildStockClipboardText, preparationSummaryLines, stockSolubilityDetails } from "../../frontend/app/stocks.js";
import { createUnitService } from "../../frontend/app/units.js";

const t = (key, params = {}) => en[key].replace(/\{(\w+)\}/g, (_, name) => params[name]);

test("stock clipboard uses aligned doses and keeps preparation water in the instructions", () => {
  const units = createUnitService();
  units.setFertilizers([{ name: "Trace", liquid: false }, { name: "Liquid", liquid: true }]);
  units.setSolidDoseUnit("kilogram");
  const solid = { name: "Trace", stock_amount: 0.000001 };
  const liquid = { name: "Liquid", assignment: "separate", recipe_amount: 2 };
  const plan = {
    complete: true,
    exportable: true,
    liters: 10,
    tanks: [{ id: "A", liters: 1, factor: 100, ingredients: [solid], dose_ml: 100, dose_ml_per_l: 10, capacity_liters: 100 }],
    ingredients: [solid, liquid],
    settings: { source_water: { mg_per_l: { Ca: 106.99999999999999, KH: 2 }, osmosis_percent: 66 } },
    findings: [{ code: "pair_risk", tank: "A", materials: ["Trace", "Liquid"], severity: "review", risks: ["magnesium_phosphorus"] }],
    final_solution: { elements_mg_per_l: { Ca: 99.6362 } },
  };
  const sheet = buildStockClipboardText(plan, t, units);
  assert.match(sheet, /Trace\s+1\.0000e-9\s+kg/);
  assert.match(sheet, /Liquid\s+2\s+mL/);
  assert.match(sheet, /100 mL A/);
  assert.match(sheet, /100× the recipe dose per litre/);
  assert.match(sheet, /Dose into final nutrient solution\s+10 mL\/L/);
  assert.match(sheet, /Final nutrient solution yield\s+100 L/);
  assert.ok(sheet.includes(t("stock.concentrateEcUnavailable")));
  assert.doesNotMatch(sheet, /Final batch water|RO-water proportion|Ca 107|KH 2/);
  assert.match(sheet, /Prepare all stocks with distilled, RO or other mineral-free water/);
  assert.ok(sheet.indexOf("Prepare all stocks") > sheet.indexOf("Preparation and dosing"));
  assert.doesNotMatch(sheet, /106\.999|Saved preparation|Reference temperature/);
  assert.match(sheet, /Needs review: A/);
  assert.match(sheet, /Precipitation depends on pH and concentration/);
  assert.doesNotMatch(sheet, /Metal form|chelator|not recorded/);
  assert.doesNotMatch(sheet, /Water contribution|Recipe \(mg\/L\)|After stock dosing|Difference \(mg\/L\)/);
  assert.ok(sheet.split("\n").includes("Science in Hydroponics: https://scienceinhydroponics.com/2017/09/five-things-you-should-know-when-mixing-your-own-hydroponic-liquid-nutrients.html"));
  assert.ok(sheet.split("\n").includes("Frontiers in Agronomy: https://www.frontiersin.org/journals/agronomy/articles/10.3389/fagro.2026.1823187/full"));
  assert.equal(buildStockClipboardText({ ...plan, complete: false, exportable: false }, t, units), "");
  assert.equal(buildStockClipboardText({ ...plan, exportable: false }, t, units), "");
});


test("stock solubility presents API evidence and missing limits without inventing values", () => {
  const rows = Object.fromEntries(stockSolubilityDetails({
    status: "within_reference", temperature_c: 20, concentration_per_l: 100, concentration_unit: "g/L",
    limit_g_per_l: 200, reference_occupancy_percent: 50, reference_headroom_g_per_l: 100,
    reference_product: "Test MAP", reference_grade: "technical grade", source: "source document",
    basis: "single_product_g_per_l_solution_conservative_reference", reference_notes: "density convention",
  }, t));
  assert.equal(rows[en["stock.solubilityDetail.occupancy"]], "50 %");
  assert.equal(rows[en["stock.solubilityDetail.headroom"]], "100 g/L");
  assert.equal(rows[en["stock.solubilityDetail.grade"]], "technical grade");
  assert.equal(rows[en["stock.solubilityDetail.source"]], "source document");
  const unknown = Object.fromEntries(stockSolubilityDetails({
    status: "not_checked", temperature_c: null, concentration_per_l: 12, concentration_unit: "g/L",
    reason: "no_matching_product_and_basis",
  }, t));
  assert.equal(unknown[en["stock.solubilityDetail.limit"]], "—");
  assert.equal(unknown[en["stock.solubilityDetail.temperature"]], "—");
  assert.equal(unknown[en["stock.solubilityDetail.reason"]], en["stock.solubilityReason.no_matching_product_and_basis"]);
});


test("stock headroom labels distinguish tank mass, evidence kind and interpolation", () => {
  const rows = Object.fromEntries(stockSolubilityDetails({
    status: "within_reference", temperature_c: 20, concentration_per_l: 100, concentration_unit: "g/L",
    limit_g_per_l: 200, reference_occupancy_percent: 50, reference_headroom_g_per_l: 100,
    reference_limit_kind: "documented_basis_screen", reference_temperature_method: "linear_interpolation",
    reference_limit_g_in_tank: 2000, reference_headroom_g_in_tank: 1000,
  }, t));
  assert.equal(rows[en["stock.solubilityDetail.tankLimit"]], "2000 g");
  assert.equal(rows[en["stock.solubilityDetail.tankHeadroom"]], "1000 g");
  assert.equal(rows[en["stock.solubilityDetail.kind"]], en["stock.solubilityKind.documented_basis_screen"]);
  assert.equal(rows[en["stock.solubilityDetail.method"]], en["stock.solubilityMethod.linear_interpolation"]);
});


test("historical reference warning explicitly identifies absent preparation-water evidence", () => {
  const rows = stockSolubilityDetails({
    status: "within_reference", temperature_c: 20, concentration_per_l: 100, concentration_unit: "g/L",
    reference_limit_kind: "historical_density_one_screen", density_assumed_g_per_ml: 1,
    historical_reference_requirements: ["missing_preparation_water_mass"],
  }, t);
  assert.ok(rows.some(([label, value]) => label === en["stock.solubilityDetail.historicalWarning"] && value === en["stock.solubilityHistoricalWarning"]));
  assert.ok(rows.some(([, value]) => value === en["stock.solubilityReason.missing_preparation_water_mass"]));
});


test("analogue relationship and source limitations appear even without numeric limits", () => {
  const rows = Object.fromEntries(stockSolubilityDetails({
    status: "not_checked", temperature_c: 20, concentration_per_l: 100, concentration_unit: "g/L",
    analogue_review: { relation: "macro_grade_only", source_check: "Different N forms; litre basis unspecified." },
    reason: "ambiguous_source_basis",
  }, t));
  assert.equal(rows[en["stock.solubilityDetail.analogueRelation"]], en["stock.solubilityAnalogueRelation.macro_grade_only"]);
  assert.equal(rows[en["stock.solubilityDetail.analogueSourceReview"]], "Different N forms; litre basis unspecified.");
});


test("unresolved volume basis retains raw value and explicitly lists both missing source inputs", () => {
  const rows = Object.fromEntries(stockSolubilityDetails({
    status: "not_checked", temperature_c: 20, concentration_per_l: 100, concentration_unit: "g/L",
    reference_source_basis: "unknown_volume_basis", unqualified_source_value: 600,
    basis_review: { source_check: "SDS does not define the volume or temperature.", missing: ["volume_denominator", "source_temperature"] },
    reason: "ambiguous_source_basis",
  }, t));
  assert.equal(rows[en["stock.solubilityDetail.basisReview"]], "SDS does not define the volume or temperature.");
  assert.ok(rows[en["stock.solubilityDetail.missingSourceInputs"]].includes(en["stock.solubilityMissingSource.source_temperature"]));
  assert.equal(rows[en["stock.solubilityDetail.unqualified"]], `600 ${en["stock.solubilitySourceBasis.unknown_volume_basis"]}`);
});


test("stock preparation recommendation is separate from saturation", () => {
  const rows = Object.fromEntries(stockSolubilityDetails({
    status: "not_checked", temperature_c: 20, concentration_per_l: 100, concentration_unit: "g/L",
    stock_preparation_guidance: { value: 90, basis: "g_per_l_water", source: "manufacturer", normalized_g_per_l: 72, above_recommendation: true },
    reason: "reference_temperature_unspecified",
  }, t));
  assert.equal(rows[en["stock.solubilityDetail.preparationGuidanceNormalized"]], "72 g/L");
  assert.equal(rows[en["stock.solubilityDetail.preparationGuidanceStatus"]], en["stock.preparationGuidance.above"]);
  assert.equal(rows[en["stock.solubilityDetail.limit"]], "—");
});


test("liquid mass and qualified temperature coverage are displayed separately from saturation", () => {
  const rows = Object.fromEntries(stockSolubilityDetails({
    status: "not_checked", temperature_c: 20, concentration_per_l: 100, concentration_unit: "mL/L",
    aqueous_dose: { nominal_density_g_per_ml: 1.2, nominal_mass_g_per_l: 120, nominal_mass_g_in_tank: 1200, volume_percent: 10 },
    temperature_range: { status: "not_checked", coverage: "incomplete", qualified_coverage: "incomplete", samples: [] },
  }, t));
  assert.equal(rows[en["stock.solubilityDetail.liquidMass"]], "120 g/L");
  assert.equal(rows[en["stock.solubilityDetail.liquidTankMass"]], "1200 g");
  assert.equal(rows[en["stock.solubilityDetail.qualifiedCoverage"]], en["stock.temperatureCoverage.incomplete"]);
  assert.equal(rows[en["stock.solubilityDetail.limit"]], "—");
});


test("acid comparison clipboard separates existing water excess from acid contribution and marks lower bounds", () => {
  const water = { water_known_mg_per_l: 41.7, water_complete: true, acid_mg_per_l: 0, target_mg_per_l: 32, excess_mg_per_l: 9.7 };
  const unknown = { water_known_mg_per_l: 0, water_complete: false, acid_mg_per_l: 60, target_mg_per_l: 50, excess_mg_per_l: 10 };
  const plan = {
    complete: true, exportable: true, liters: 1000, mode: "direct", tanks: [], ingredients: [], findings: [],
    delivery: {
      preparation: { carrier_water_l_per_final_m3: 1000 },
      irrigation_acid: {
        status: "estimated", chemical: "HNO3", final_liters: 1000, carrier_liters: 1000,
        estimated_product_liters: 1, estimated_product_ml: 1000, estimated_treated_water_liters: 800,
        measured_inlet_ph: 7.5, target_ph: 5.8, element: "N_NO3",
        estimated_final_mg_l: 10, model_temperature_c: 25, water_alkalinity_mg_l_as_caco3: 120,
        nutrient_comparison: {
          water_budget: { S: water },
          candidates: [{ chemical: "HNO3", status: "within_targets" }, { chemical: "H3PO4", status: "excess", nutrients: { P: unknown } }],
        },
      },
    },
  };
  const sheet = buildStockClipboardText(plan, t, createUnitService());
  assert.match(sheet, /Initial water alkalinity used: 120 mg\/L as CaCO3/);
  assert.match(sheet, /Estimated product per m³ of treated water: 1250 mL/);
  assert.match(sheet, /Measure pH again in the mixed final solution/);
  assert.match(sheet, /Water-only nutrient budget/);
  assert.match(sheet, /S · Water 41\.7 \+ acid 0; target 32; excess 9\.7 mg\/L/);
  assert.match(sheet, /P · Water — \+ acid 60; target 50; excess ≥10 mg\/L · Remaining need — mg\/L/);
  assert.match(sheet, /Within declared targets for nutrients supplied by this acid/);
});


test("blocked stock preparation retains diagnostic acid advice without export instructions", () => {
  const plan = {
    complete: true, exportable: false, liters: 1000, mode: "direct", tanks: [], ingredients: [], findings: [],
    delivery: {
      preparation: { carrier_water_l_per_final_m3: 1000 },
      irrigation_acid: { chemical: "HNO3", status: "unavailable", reason: "missing_alkalinity", final_liters: 1000, carrier_liters: 1000 },
    },
  };
  assert.equal(buildStockClipboardText(plan, t, createUnitService()), "");
  const diagnostic = preparationSummaryLines(plan, t).join("\n");
  assert.match(diagnostic, /missing_alkalinity/);
  assert.match(diagnostic, /Do not add the estimated dose twice/);
});

test("preparation sheet preserves measured-data gaps, zero and partial EC coverage", () => {
  const final_solution = {
    ec: { ec_mS_per_cm: { "25.0": 0, "18.0": null }, coverage: { ignored_ions: ["Zn2+"] } },
    elements_mg_per_l: { K: 0, P: null }, water_calculation_provisional: true,
  };
  const lines = preparationSummaryLines({ complete: true, final_solution }, t).join("\n");
  assert.match(lines, /25 °C · 0 mS\/cm/);
  assert.doesNotMatch(lines, /18 °C/);
  assert.ok(lines.includes("Zn2+"));
  assert.ok(lines.includes("K 0 · P —"));
  assert.ok(lines.includes(t("stock.provisionalEc")));
  assert.deepEqual(preparationSummaryLines({ complete: false, final_solution }, t), []);
});

test("preparation reports all additive volume components and never replaces an unknown with zero", () => {
  const preparation = { carrier_water_l_per_final_m3: 980, stock_l_per_final_m3: 20, direct_liquid_l_per_final_m3: 0 };
  const plan = { complete: true, exportable: true, liters: 1000, mode: "direct", tanks: [], ingredients: [], findings: [],
    delivery: { preparation } };
  const lines = preparationSummaryLines(plan, t);
  const sheet = buildStockClipboardText(plan, t, createUnitService());
  for (const [label, value] of [["stock.carrierPerFinalM3", 980], ["stock.stockPerFinalM3", 20], ["stock.separateLiquidPerFinalM3", 0]]) {
    const expected = t(label) + ": " + value + " L/m³";
    assert.ok(lines.includes(expected));
    assert.ok(sheet.includes(expected));
  }
  preparation.stock_l_per_final_m3 = null;
  assert.ok(preparationSummaryLines(plan, t).includes(t("stock.stockPerFinalM3") + ": —"));
});

test("manual EC report retains zero, separates estimates and hides stale observations", () => {
  const plan = { complete: true, exportable: true, liters: 1000, mode: "direct", tanks: [], ingredients: [], findings: [],
    delivery: { preparation: {}, manual_ec: { status: "recorded", values_mS_cm_at_25: { final: 0 } } } };
  const expected = t("stock.finalVolume") + " · " + t("stock.manualEcRecorded") + ": 0 mS/cm";
  assert.ok(preparationSummaryLines(plan, t).includes(expected));
  assert.ok(buildStockClipboardText(plan, t, createUnitService()).includes(expected));
  plan.delivery.manual_ec.status = "stale";
  assert.ok(preparationSummaryLines(plan, t).includes(t("stock.manualEcStale")));
  assert.ok(!preparationSummaryLines(plan, t).includes(expected));
});

test("stock numeric drafts distinguish blank, zero, Persian numerals and malformed input", async () => {
  const { numericDraft } = await import("../../frontend/app/formatting.js");
  assert.equal(numericDraft(""), null);
  assert.equal(numericDraft("۰"), 0);
  assert.equal(numericDraft("۲٫۵", 1000), 2500);
  for (const raw of ["0x10", "bad", "1e999", "6..7"]) {
    const draft = { tanks: { A: { liters: 100, factor: 50 } },
      final_temperature: { chemistry_evidence: { measured_ph: numericDraft(raw) } } };
    assert.equal(JSON.parse(JSON.stringify(draft)).final_temperature.chemistry_evidence.measured_ph, raw);
    assert.equal(stockNumericDraftValid(draft), false);
  }
  assert.equal(stockNumericDraftValid({ tanks: { A: { liters: 100, factor: 50 } },
    final_temperature: { chemistry_evidence: { residual_charge_eq_per_kg_water: 0, measured_ph: null } } }), true);
  assert.equal(stockNumericDraftValid({ tanks: { A: { injection_flow_l_per_h: "invalid" } } }), false);
  assert.equal(stockNumericDraftValid({ final_flow_l_per_h: "invalid" }), false);
  assert.equal(stockNumericDraftValid({ tanks: { A: { prepared: { actual_liters: "bad" } } } }), false);
  assert.equal(stockNumericDraftValid({ tanks: { A: { prepared: { amounts_per_l: { MAP: "bad" } } } } }), false);
  assert.equal(stockNumericDraftValid({ tanks: { A: { prepared: { amounts_per_l: { MAP: 0 }, available_liters: 0 } } } }), true);
});
