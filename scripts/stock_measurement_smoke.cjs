const assert = require("node:assert/strict");

async function assertStockMeasurementTemperature(page) {
  const policy = page.locator("[data-stock-temperature-policy]");
  await policy.selectOption("fixed_25");
  const carrierPh = page.locator('[data-acid-water-field="measured_ph"]');
  const finalPh = page.locator('[data-liquid-scope="final_temperature"][data-liquid-field="measured_ph"]');
  const tankPh = page.locator('input[data-tank="A"][data-field="measured_ph"]');
  const temperatures = [
    page.locator('[data-liquid-scope="carrier_temperature"][data-liquid-field="temperature_c"]'),
    page.locator('[data-liquid-scope="final_temperature"][data-liquid-field="temperature_c"]'),
    page.locator('input[data-tank="A"][data-field="temperature_c"]'),
  ];
  for (const field of temperatures) await field.fill("");
  await carrierPh.fill("7");
  await finalPh.fill("6");
  await tankPh.fill("5");
  for (const value of ["", "20"]) {
    if (value) {
      for (const field of temperatures) await field.fill(value);
      // Editing pH again must not overwrite previously entered temperature.
      await carrierPh.fill("7.1");
      await finalPh.fill("6.1");
      await tankPh.fill("5.1");
    }
    const pending = page.waitForResponse(response => response.url().endsWith("/stock-solutions/plan")
      && response.request().method() === "POST");
    await page.locator("#updateStocks").click();
    const response = await pending;
    assert.equal(response.status(), 200);
    const sent = response.request().postDataJSON().settings;
    const saved = (await response.json()).settings;
    for (const state of [sent, saved]) {
      for (const liquid of [state.carrier_temperature, state.final_temperature, state.tanks.A]) {
        assert.equal(liquid.temperature_c ?? null, value ? 20 : null);
      }
      assert.equal(state.carrier_temperature.chemistry_evidence.measured_ph, value ? 7.1 : 7);
      assert.equal(state.final_temperature.chemistry_evidence.measured_ph, value ? 6.1 : 6);
      assert.equal(state.tanks.A.chemistry_evidence.measured_ph, value ? 5.1 : 5);
    }
    for (const field of temperatures) assert.equal(await field.inputValue(), value);
  }
  await policy.selectOption("research_range");
}

// Exercise the real manual form and the existing API. No physical commands.
async function assertManualObservationGap(page, profile) {
  const panel = page.locator("#stockInjectionPanel > details").filter({ has: page.locator("#stockEquipmentProfileJson") });
  if (!(await panel.evaluate(element => element.open))) await panel.locator(":scope > summary").click();
  await page.locator("#stockEquipmentProfileJson").fill(JSON.stringify(profile));
  await page.locator("#stockEquipmentProfileSave").click();
  await page.locator("#stockEquipmentProfileStatus", { hasText: "validated and saved" }).waitFor();
  assert.equal(await page.locator("#stockEquipmentProfile").inputValue(), profile.profile_id);
  for (const channel of Object.keys(profile.pumps)) {
    const pressure = page.locator("#stockInjection-" + channel + "-operating_pressure_bar");
    const equipment = page.locator("#stockInjectionPanel > details").filter({ has: pressure });
    if (!(await equipment.evaluate(element => element.open))) await equipment.locator(":scope > summary").click();
    await pressure.fill("۲");
  }
  for (const [id, value] of Object.entries({
    session_id: "manual-form-gap", evaluated_at_s: "۱۰۱", sampled_at_s: "۱۰۰",
    max_sample_age_s: "۲", max_channel_skew_s: "۱", minimum_main_flow_m3_h: "۰٫۰۱",
    tolerance_percent: "۵",
  })) await page.locator("#stockObservation_" + id).fill(value);
  await page.locator("#stockObservation_communication").check();
  await page.locator("#stockObservation_released").check();
  const gap = page.locator("#stockObservation_max_observation_gap_s");
  for (const invalid of ["0", "bad"]) {
    await gap.fill(invalid);
    let requests = 0;
    const count = request => {
      if (request.url().endsWith("/stock-solutions/plan") && request.method() === "POST") requests++;
    };
    page.on("request", count);
    try {
      await page.locator("#stockSessionCalculate").click();
      await page.locator("#stockSessionResult", { hasText: "Invalid max_observation_gap_s" }).waitFor();
      assert.equal(requests, 0);
      assert.equal(await gap.inputValue(), invalid);
    } finally { page.off("request", count); }
  }
  for (const [value, expected] of [["۱٫۵", 1.5], ["", undefined]]) {
    await gap.fill(value);
    const received = page.waitForResponse(response => response.url().endsWith("/stock-solutions/plan")
      && response.request().postDataJSON().session_preview?.session_id === "manual-form-gap");
    await page.locator("#stockIndustrialReview").click();
    const response = await received;
    assert.equal(response.status(), 200, await response.text());
    const session = response.request().postDataJSON().session_preview;
    assert.equal(session.max_observation_gap_s, expected);
    assert.equal(session.evaluated_at_s, 101);
    assert.equal(session.max_sample_age_s, 2);
    assert.equal(session.profile.profile_id, profile.profile_id);
    const report = (await response.json()).session_preview;
    assert.equal(report.hardware_command, false);
    assert.equal(report.live_measurement, false);
    assert.equal(report.stop_required, true);
    assert.equal(report.mode_review.industrial_readiness.execution_authorized, false);
    await page.locator("#stockSessionState", { hasText: "Stop required" }).waitFor();
  }
  for (const [channel, amount, time] of [["main", "0.96", ""], ["A", "0.02", "۹۹"], ["B", "0.02", "۱۰۱"]]) {
    const raw = page.locator("#stockObservation_" + channel + "_raw");
    const group = page.locator("#stockObservationForm details").filter({ has: raw });
    if (!(await group.evaluate(element => element.open))) await group.locator(":scope > summary").click();
    await raw.fill(amount);
    await page.locator("#stockObservation_" + channel + "_good").check();
    await page.locator("#stockObservation_" + channel + "_time").fill(time);
  }
  const skew = page.waitForResponse(response => response.url().endsWith("/stock-solutions/plan")
    && response.request().postDataJSON().session_preview?.session_id === "manual-form-gap");
  await page.locator("#stockSessionCalculate").click();
  const skewResponse = await skew;
  assert.equal(skewResponse.status(), 200, await skewResponse.text());
  const samples = skewResponse.request().postDataJSON().session_preview.samples;
  assert.equal(samples.main.sampled_at_s, 100);
  assert.equal(samples.A.sampled_at_s, 99);
  assert.equal(samples.B.sampled_at_s, 101);
  const review = (await skewResponse.json()).session_preview;
  assert.equal(review.stop_required, true);
  assert.ok(review.stop_reasons.includes("channel_sample_skew_exceeds_declared_limit"));
  assert.equal(review.hardware_command, false);
  await page.locator("#stockSessionState", { hasText: "Stop required" }).waitFor();
  await page.locator("#stockObservationReset").click();
  assert.equal(await page.locator("#stockObservation_A_time").inputValue(), "");
}

async function assertMalformedInjectionDraft(page) {
  for (const id of ["stockInjectionFlow", "stockInjectionSharedMax"]) {
    const field = page.locator("#" + id);
    const previous = await field.inputValue();
    await field.fill("0x10");
    let requests = 0;
    const count = request => {
      if (request.url().endsWith("/stock-solutions/plan") && request.method() === "POST") requests++;
    };
    page.on("request", count);
    try {
      await page.locator("#stockInjectionCalculate").click();
      await page.locator("#stockInjectionResult", { hasText: "Invalid" }).waitFor();
      assert.equal(requests, 0);
      assert.equal(await field.inputValue(), "0x10");
      assert.equal(await page.locator("#stockInjectionCopyJson").count(), 0);
      assert.equal(await page.locator("#stockInjectionSave").count(), 0);
    } finally { page.off("request", count); }
    await field.fill(previous);
  }
}

module.exports = { assertStockMeasurementTemperature, assertManualObservationGap, assertMalformedInjectionDraft };
