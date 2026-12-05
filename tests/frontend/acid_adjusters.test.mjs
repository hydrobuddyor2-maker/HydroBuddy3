import assert from "node:assert/strict";
import test from "node:test";
import { acidAccountingQuantities, confirmedAcidRows, manualAcidSolveSettings, iranAcidPreset, readManualAcidInputs, readManualWaterInputs, readPreparationAcidInputs, replaceAcidAdjusters } from "../../frontend/app/stock_acid_view.js";

test("a confirmed acid plan replaces former adjusters and preserves fertilizer amounts", () => {
  const allowed = ["KNO3", "old acid", "other fertilizer"];
  const fixed = { KNO3: 25, "old acid": 50 };
  const next = replaceAcidAdjusters(allowed, fixed, ["old acid"], { "new acid": 20 });
  assert.deepEqual(next, {
    allowed: ["KNO3", "other fertilizer", "new acid"],
    fixed: { KNO3: 25, "new acid": 20 },
    roles: ["new acid"],
  });
  assert.deepEqual(replaceAcidAdjusters(next.allowed, next.fixed, next.roles, { "new acid": 20 }), next);
  assert.deepEqual(fixed, { KNO3: 25, "old acid": 50 });
});

test("minimum acid entry supports local digits and optional temperature and density", () => {
  const parsed = readManualAcidInputs("HNO3", { target_ph: "۵٫۸", concentration_wt_percent: "۳۸" });
  assert.deepEqual(parsed, { advice: { chemical: "HNO3", target_ph: 5.8, concentration_wt_percent: 38 }, invalid: [], missing: [] });
  assert.deepEqual(readManualAcidInputs("", { target_ph: "bad" }), { advice: null, invalid: [], missing: [] });
});

test("incomplete or malformed acid entry leaves the ordinary recipe available", () => {
  const partial = readManualAcidInputs("HNO3", { target_ph: "5,8" });
  assert.equal(partial.advice, null);
  assert.deepEqual(partial.missing, ["concentration_wt_percent"]);
  for (const [key, value] of [["target_ph", "15"], ["concentration_wt_percent", "101"], ["density_g_ml", "0"], ["water_temperature_c", "abc"]]) {
    const parsed = readManualAcidInputs("HNO3", { target_ph: "5.8", concentration_wt_percent: "38", [key]: value });
    assert.equal(parsed.advice, null);
    assert.deepEqual(parsed.invalid, [key]);
  }
});

test("temperature provenance is included only with a real declared value", () => {
  const raw = { target_ph: "5.8", concentration_wt_percent: "38", water_temperature_source: "measured" };
  assert.equal(readManualAcidInputs("HNO3", raw).advice.water_temperature_source, undefined);
  const measured = readManualAcidInputs("HNO3", { ...raw, water_temperature_c: "۲۷٫۵" }).advice;
  assert.equal(measured.water_temperature_c, 27.5);
  assert.equal(measured.water_temperature_source, "measured");
  const approximate = readManualAcidInputs("HNO3", { ...raw, water_temperature_c: "20", water_temperature_source: "approximate" }).advice;
  assert.equal(approximate.water_temperature_source, "approximate");
});

test("invalid explicit water evidence cannot silently fall back to a prior analysis", () => {
  const raw = { target_ph: "5.8", concentration_wt_percent: "38" };
  const invalidWater = { measured_ph: "۷٫۵", alkalinity_mg_l_as_caco3: "-1" };
  assert.deepEqual(readManualWaterInputs(invalidWater), {
    values: { measured_ph: 7.5, alkalinity_mg_l_as_caco3: null },
    invalid: ["alkalinity_mg_l_as_caco3"],
  });
  assert.equal(readManualAcidInputs("HNO3", raw, invalidWater).advice, null);
  assert.deepEqual(readManualAcidInputs("HNO3", raw, { measured_ph: "bad" }).invalid, ["measured_ph"]);
  assert.ok(readManualAcidInputs("HNO3", raw, { measured_ph: "7.5", alkalinity_mg_l_as_caco3: "" }).advice);
  assert.ok(readManualAcidInputs("HNO3", raw, { measured_ph: "7.5", alkalinity_mg_l_as_caco3: "120" }).advice);
});

test("citric form and product-specific urea endpoint do not invent concentration", () => {
  const raw = { target_ph: "5.8", concentration_wt_percent: "99", citric_form: "monohydrate", density_g_ml: "1.3" };
  const citric = readManualAcidInputs("C6H8O7", raw).advice;
  assert.equal(citric.citric_form, "monohydrate");
  assert.equal(citric.density_g_ml, undefined);
  assert.equal(readManualAcidInputs("urea_sulfuric", raw).advice, null);
  const urea = readManualAcidInputs("urea_sulfuric", { target_ph: "5.8", endpoint_product_g_per_l_water: "0.25", endpoint_nitrogen_wt_percent: "10", endpoint_sulfur_wt_percent: "18", endpoint_inlet_ph: "7.5", endpoint_target_ph: "5.8", endpoint_temperature_c: "25", endpoint_alkalinity_mg_l_as_caco3: "120" }).advice;
  assert.equal(urea.urea_sulfuric_endpoint.product_g_per_l_water, 0.25);
  assert.equal(urea.concentration_wt_percent, undefined);
});

test("complete optional urea evidence remains available for mineral acid comparison", () => {
  const raw = { target_ph: "5.8", concentration_wt_percent: "38", endpoint_product_g_per_l_water: "0.25", endpoint_nitrogen_wt_percent: "10", endpoint_sulfur_wt_percent: "18", endpoint_inlet_ph: "7.5", endpoint_target_ph: "5.8", endpoint_temperature_c: "25", endpoint_alkalinity_mg_l_as_caco3: "120" };
  assert.equal(readManualAcidInputs("HNO3", raw).advice.urea_sulfuric_endpoint.nitrogen_wt_percent, 10);
  const partial = readManualAcidInputs("HNO3", { ...raw, endpoint_temperature_c: "" });
  assert.ok(partial.advice);
  assert.equal(partial.endpointIncomplete, true);
  assert.equal(partial.advice.urea_sulfuric_endpoint, undefined);
});

test("Iranian product preset never invents endpoint or solution concentration", () => {
  assert.deepEqual(iranAcidPreset("C6H8O7", "monohydrate"), { concentration_wt_percent: "99.5" });
  assert.deepEqual(iranAcidPreset("C6H8O7", "solution"), {});
  assert.deepEqual(iranAcidPreset("urea_sulfuric"), { endpoint_nitrogen_wt_percent: "15", endpoint_sulfur_wt_percent: "18", density_g_ml: "1.5" });
  assert.deepEqual(iranAcidPreset("HNO3"), {});
});


test("a verified zero acid demand clears the old dose without registering a product", () => {
  const zero = { status: "estimated", delivered_product_ml: 0 };
  const positive = { status: "estimated", delivered_recipe_amount: 10, product_declaration: { chemical: "C6H8O7" } };
  assert.deepEqual(confirmedAcidRows([undefined, zero]), []);
  assert.deepEqual(confirmedAcidRows([zero, positive]), [positive]);
  assert.equal(confirmedAcidRows([zero, { status: "unavailable" }]), null);
  assert.equal(confirmedAcidRows([{ status: "estimated", delivered_product_ml: null }]), null);
  assert.equal(confirmedAcidRows([]), null);
  const next = replaceAcidAdjusters(["KNO3", "acid"], { KNO3: 25, acid: 50 }, ["acid"], {});
  assert.deepEqual(next, { allowed: ["KNO3"], fixed: { KNO3: 25 }, roles: [] });
});

test("zero acid still sends the manual stock settings to the solver", () => {
  const settings = { mode: "ab", assignments: { KNO3: "A" }, tanks: { A: { liters: 100 } }, irrigation_acid: { target_ph: 7.5 } };
  assert.deepEqual(manualAcidSolveSettings(settings, []), settings);
  const updated = manualAcidSolveSettings(settings, ["acid"]);
  assert.deepEqual(updated, { ...settings, assignments: { KNO3: "A", acid: "separate" } });
  assert.deepEqual(settings.assignments, { KNO3: "A" });
  assert.equal(manualAcidSolveSettings({ mode: "direct" }, []), null);
});


test("acid accounting renders unknown proposed dose separately from an actual zero", () => {
  const t = (_, values) => `Proposed ${values.expected} mL; in recipe ${values.actual} mL`;
  assert.equal(acidAccountingQuantities({ expected_ml: null, recipe_ml: 10 }, t), " · Proposed — mL; in recipe 10 mL");
  assert.equal(acidAccountingQuantities({ expected_ml: 0, recipe_ml: 10 }, t), " · Proposed 0 mL; in recipe 10 mL");
  assert.equal(acidAccountingQuantities({ expected_g: null, recipe_g: 10 }, t), " · — g / 10 g");
});


test("preparation acid inputs accept local digits and reject impossible assay or alkalinity", () => {
  const raw = { water_liters: "۸۰", alkalinity_meq_l: "۳", residual_meq_l: "۱", concentration_wt_percent: "۳۸", density_g_ml: "۱٫۲۳" };
  assert.deepEqual(readPreparationAcidInputs("HNO3", raw).advice, {
    chemical: "HNO3", water_liters: 80, alkalinity_meq_l: 3, residual_meq_l: 1, concentration_wt_percent: 38, density_g_ml: 1.23,
  });
  for (const [key, value] of [["water_liters", "0"], ["alkalinity_meq_l", "-1"], ["residual_meq_l", "4"], ["concentration_wt_percent", "101"], ["density_g_ml", "bad"]]) {
    const parsed = readPreparationAcidInputs("HNO3", { ...raw, [key]: value });
    assert.equal(parsed.advice, null);
    assert.ok(parsed.invalid.includes(key));
  }
  assert.deepEqual(readPreparationAcidInputs("HNO3", { ...raw, density_g_ml: "" }).missing, ["density_g_ml"]);
});
