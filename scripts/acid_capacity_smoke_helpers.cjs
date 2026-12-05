const assert = require("node:assert/strict");

async function assertAcidCapacityZeroForm(page) {
  const point = { min_flow_l_per_h: 0, max_flow_l_per_h: 100, calibrated_pressure_bar: 2 };
  const meter = { raw_unit: "register", raw_low: 0, raw_high: 10, flow_low_m3_h: 0, flow_high_m3_h: 10, pulses_per_liter: 10 };
  const profile = { profile_id: "acid-capacity-zero", revision: 1, name: "Acid capacity zero test", transport: "manual",
    pumps: { C: point }, simultaneous_max_flow_l_per_h: 100,
    flowmeters: { main: { ...meter, meter_id: "carrier" }, C: { ...meter, meter_id: "acid" } },
    ph_reagent_channels: { acid: "C" }, pump_nameplates: { C: { model: "test-pump", motor_model: "test-motor", drive_type: "variable_frequency" } },
    pump_curves: { C: { unit: "Hz", pressure_bar: 2, points: [{ flow_l_per_h: 0, setpoint: 0 }, { flow_l_per_h: 100, setpoint: 50 }] } },
    ph_reagents: { acid: { chemical: "HNO3", concentration_wt_percent: 38, density_kg_l: 1.2335, density_temperature_c: 25, available_liters: 20 } } };
  await page.locator("#stockInjectionPanel").evaluate(element => { element.open = true; });
  await page.locator("#stockInjectionPanel > details").filter({ has: page.locator("#stockEquipmentProfileJson") }).evaluate(element => { element.open = true; });
  await page.locator("#stockEquipmentProfileJson").fill(JSON.stringify(profile));
  await page.locator("#stockEquipmentProfileSave").click();
  await page.waitForFunction(() => document.querySelector("#stockEquipmentProfile").value === "acid-capacity-zero");
  const form = page.locator("#stockAcidCapacityForm");
  await form.locator(":scope > summary").click();
  const values = { session_id: "acid-ui-zero", epoch: "test", sampled_at_s: "100", evaluated_at_s: "101",
    max_sample_age_s: "3", max_channel_skew_s: "1", minimum_main_flow_m3_h: "0.01", pressure: "2",
    main_raw: "1", acid_raw: "0", main_start: "0", main_previous: "0", main_count: "0",
    acid_start: "0", acid_previous: "0", acid_count: "0" };
  for (const [key, value] of Object.entries(values)) await form.locator('[data-acid-capacity-field="' + key + '"]').fill(value);
  await form.locator("#stockAcidCapacityCommunication").check();
  await form.locator("#stockAcidCapacityQuality").check();
  const review = async () => {
    const pending = page.waitForResponse(response => response.url().endsWith("/stock-solutions/plan")
      && response.request().postDataJSON().session_preview?.mode_settings?.acid_review === true);
    await form.locator("#stockAcidCapacityCalculate").click();
    const response = await pending;
    assert.equal(response.status(), 200);
    return (await response.json()).session_preview.mode_review.acid_pump_review.capacity_review;
  };
  const zero = await review();
  assert.equal(zero.status, "no_independent_dose");
  assert.equal(zero.nominal_flow_l_per_h, 0);
  assert.equal(zero.proposal, null);
  await form.getByText("no_independent_dose", { exact: false }).waitFor();
  assert.equal(await form.locator("#stockAcidCapacitySimulate").isDisabled(), true);
  await form.locator("#stockAcidCapacityQuality").uncheck();
  const unverified = await review();
  assert.equal(unverified.status, "blocked");
  assert.ok(unverified.reasons.includes("zero_dose_acid_observation_unverified"));
  await form.locator("#stockAcidCapacityQuality").check();
  await form.locator('[data-acid-capacity-field="acid_raw"]').fill("0.01");
  const blocked = await review();
  assert.equal(blocked.status, "blocked");
  assert.ok(blocked.reasons.includes("unexpected_acid_delivery_for_zero_dose"));
  assert.equal(blocked.proposal, null);
  await form.getByText("unexpected_acid_delivery_for_zero_dose", { exact: false }).waitFor();
  assert.equal(await form.locator("#stockAcidCapacityConfirm").isDisabled(), true);
}

module.exports = { assertAcidCapacityZeroForm };
