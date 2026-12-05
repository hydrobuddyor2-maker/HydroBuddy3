const assert = require("node:assert/strict");

async function plan(page, button, predicate) {
  const pending = page.waitForResponse(response => response.url().endsWith("/stock-solutions/plan")
    && predicate(response.request().postDataJSON()));
  await page.locator(button).click();
  const response = await pending;
  assert.equal(response.status(), 200, await response.text());
  return response.json();
}

async function readDownload(download) {
  const stream = await download.createReadStream();
  let text = "";
  for await (const chunk of stream.setEncoding("utf8")) text += chunk;
  return text;
}

async function fillFields(panel, attribute, fields) {
  for (const [name, value] of Object.entries(fields)) {
    await panel.locator("[" + attribute + '="' + name + '"]').fill(String(value));
  }
}

async function assertAcidFeedbackReview(page, acidName) {
  await page.locator("#applySolverToCalculatorInline:not([disabled])").click();
  await page.locator("#copyCalculatorResults:not([disabled])").waitFor();
  await page.locator('[data-shell-view="stocks"]').click();
  await page.locator("#stockDeliveryMode").selectOption("ab");
  const assignments = page.locator("#stockIngredients select[data-material]");
  for (const choice of await assignments.all()) {
    const name = await choice.getAttribute("data-material");
    await choice.selectOption(name === acidName ? "separate" : "A");
  }
  const prepared = await plan(page, "#updateStocks", payload => payload.settings.mode === "ab" && !payload.session_preview);
  const receipt = prepared.delivery.acid_receipt;
  assert.equal(receipt.status, "received", JSON.stringify(receipt));
  assert.ok(receipt.independent_dose_liters > 0);
  const confirmed = await plan(page, "#stockConfirmAcidReceipt", payload => payload.acid_receipt_fingerprint === receipt.fingerprint);
  assert.equal(confirmed.delivery.confirmed_acid_receipt_fingerprint, receipt.fingerprint);

  const meter = { raw_unit: "register", raw_low: 0, raw_high: 10, flow_low_m3_h: 0, flow_high_m3_h: 10, pulses_per_liter: 10 };
  const sensors = Object.fromEntries(["ph", "ph_inlet", "temperature", "temperature_inlet", "ec", "ec_inlet"].map(name => [
    name, { sensor_id: name, input_id: name, interface: "RS485", calibration_reference: "software-test",
      minimum: 0, maximum: name.startsWith("ph") ? 14 : 45 },
  ]));
  const profile = { profile_id: "acid-feedback-test", revision: 1, name: "Acid feedback software test", transport: "manual",
    pumps: { C: { min_flow_l_per_h: 0, max_flow_l_per_h: 100, calibrated_pressure_bar: 2 } },
    simultaneous_max_flow_l_per_h: 100,
    flowmeters: { main: { ...meter, meter_id: "carrier" }, C: { ...meter, meter_id: "acid" } },
    ph_reagent_channels: { acid: "C" },
    pump_nameplates: { C: { model: "test-pump", motor_model: "test-motor", drive_type: "variable_frequency" } },
    pump_curves: { C: { unit: "Hz", pressure_bar: 2, points: [{ flow_l_per_h: 0, setpoint: 0 }, { flow_l_per_h: 100, setpoint: 50 }] } },
    ph_reagents: { acid: { chemical: "HNO3", concentration_wt_percent: 38, density_kg_l: 1.2335, density_temperature_c: 25, available_liters: 20 } },
    chemistry_module: { module_id: "simulation", model: "software-test", acid_sensor_max_skew_s: 1, sensors } };
  await page.locator("#stockInjectionPanel > summary").click();
  await page.locator("#stockInjectionPanel > details").filter({ has: page.locator("#stockEquipmentProfileJson") })
    .locator(":scope > summary").click();
  await page.locator("#stockEquipmentProfileJson").fill(JSON.stringify(profile));
  const validation = page.waitForResponse(response => response.url().endsWith("/equipment-profile/validate"));
  await page.locator("#stockEquipmentProfileSave").click();
  const validated = await validation;
  assert.equal(validated.status(), 200, await validated.text());
  await page.waitForFunction(() => document.querySelector("#stockEquipmentProfile").value === "acid-feedback-test");

  const capacity = page.locator("#stockAcidCapacityForm");
  await capacity.locator(":scope > summary").click();
  await fillFields(capacity, "data-acid-capacity-field", { session_id: "acid-ui-positive", epoch: "test", sampled_at_s: 100,
    evaluated_at_s: 101, max_sample_age_s: 3, max_channel_skew_s: 1, minimum_main_flow_m3_h: 0.01, pressure: 2,
    main_raw: 1, acid_raw: 0, main_start: 0, main_previous: 0, main_count: 0, acid_start: 0, acid_previous: 0, acid_count: 0 });
  await capacity.locator("#stockAcidCapacityCommunication").check();
  await capacity.locator("#stockAcidCapacityQuality").check();
  const sensorPanel = capacity.locator(":scope > details").filter({ has: page.locator('[data-acid-feedback-field="ph_inlet_min"]') });
  await sensorPanel.locator(":scope > summary").click();
  await fillFields(sensorPanel, "data-acid-feedback-field", { ph: 7, ph_min: 4, ph_max: 9, ph_inlet: 7, ph_inlet_min: 4, ph_inlet_max: 9,
    temperature: 25, temperature_min: 5, temperature_max: 45, temperature_inlet: 25, temperature_inlet_min: 5,
    temperature_inlet_max: 45, pressure_min: 1, pressure_max: 3, level: 20, level_min: 0.1, level_max: 25 });
  const reviewed = await plan(page, "#stockAcidCapacityCalculate", payload => payload.session_preview?.mode_settings?.acid_review);
  const capacityReview = reviewed.session_preview.mode_review.acid_pump_review.capacity_review;
  assert.equal(capacityReview.status, "diagnostic_candidate", JSON.stringify(capacityReview));
  const reconciled = await plan(page, "#stockAcidCapacityConfirm", payload => payload.session_preview?.acid_capacity_fingerprint);
  assert.equal(reconciled.session_preview.mode_review.acid_pump_review.capacity_review.diagnostic_confirmed, true);

  const feedback = page.locator("#stockAcidFeedbackForm");
  await feedback.locator(":scope > summary").click();
  await fillFields(feedback, "data-acid-feedback-field", { tolerance_ph: 0.1, mixing_delay_s: 1, observation_window_s: 1,
    maximum_fraction: 0.5, maximum_step_fraction: 0.2, outlet_minimum_ph: 4, outlet_maximum_ph: 9,
    max_step_gap_s: 3, acknowledgement_timeout_s: 2 });
  const initial = (await plan(page, "#stockAcidFeedbackStart", payload => payload.session_trace?.acid_feedback)).session_trace;
  assert.equal(initial.pending_proposal.kind, "acid_feedback_simulation");
  assert.equal(initial.hardware_command, false);
  const next = feedback.locator(":scope > fieldset");
  await fillFields(next, "data-acid-feedback-field", { evaluated_at_s: 102, sampled_at_s: 102,
    main_raw: 1, acid_raw: 0, main_count: 1, acid_count: 0, pressure: 2, level: 20, ph: 7, ph_inlet: 7,
    temperature: 25, temperature_inlet: 25 });
  await next.getByLabel("All supplied readings have good quality").check();
  await next.getByLabel("Communication available in simulation").check();
  await next.getByLabel("Simulate acceptance of the pending numbered proposal").check();
  const advanced = (await plan(page, "#stockAcidFeedbackAdvance", payload => payload.session_trace?.steps?.length === 1)).session_trace;
  assert.equal(advanced.history[1].acknowledgement, "acknowledged");
  assert.equal(advanced.stop_latched, false);
  const report = advanced.acid_report;
  assert.equal(report.receipt_fingerprint, receipt.fingerprint);
  assert.equal(report.upstream_review.observed_liters, 0);
  assert.equal(report.upstream_review.difference_liters, -receipt.independent_dose_liters);
  await page.locator("#stockAcidReport > summary").click();
  await page.getByRole("button", { name: "Save current simulation to history" }).click();
  await page.locator("#stockAcidReport [role=status]", { hasText: "Saved locally" }).waitFor();

  const jsonDownload = page.waitForEvent("download");
  await page.getByRole("button", { name: "Export upstream review JSON" }).click();
  assert.deepEqual(JSON.parse(await readDownload(await jsonDownload)), report);
  const csvDownload = page.waitForEvent("download");
  await page.getByRole("button", { name: "Export CSV" }).click();
  const csv = await readDownload(await csvDownload);
  assert.match(csv, /"planned_liters","observed_liters","difference_liters"/);
  assert.ok(csv.includes("," + report.upstream_review.planned_liters + ",0," + report.upstream_review.difference_liters + ","));

  let solves = 0;
  page.on("request", request => { if (request.url().endsWith("/solve")) solves += 1; });
  await page.getByRole("button", { name: "Review acid difference in nutrient solver" }).click({ timeout: 3000 });
  const review = page.locator("#solverAcidSimulationReview");
  await review.waitFor();
  assert.match(await review.innerText(), /acid-ui-positive/);
  assert.ok((await review.innerText()).includes(String(report.upstream_review.difference_liters)));
  assert.ok((await review.innerText()).includes(receipt.fingerprint));
  assert.equal(await page.locator('#solverTargetsTable input[data-target-key="K"]').inputValue(), "100");
  assert.equal(solves, 0);
  await page.locator('[data-shell-view="stocks"]').click();
  for (const id of ["stockInjectionPanel", "stockAcidCapacityForm", "stockAcidFeedbackForm", "stockAcidReport"]) {
    const details = page.locator("#" + id);
    if (!(await details.evaluate(element => element.open))) await details.locator(":scope > summary").click();
  }
  await page.getByRole("button", { name: "Open saved report (read only)" }).click();
  await page.locator("#stockAcidReport [role=status]", { hasText: "no active session restored" }).waitFor();
  assert.equal(await page.locator("#stockAcidFeedbackAdvance").isDisabled(), true);
  await page.getByRole("button", { name: "Review acid difference in nutrient solver" }).click();
  await review.waitFor();
  assert.match(await review.innerText(), /Local historical archive/);
  assert.equal(solves, 0);
  console.log("C16.4/C16.6: real API → simulated numbered ACK → archive → explicit read-only solver review.");
}

module.exports = { assertAcidFeedbackReview };
