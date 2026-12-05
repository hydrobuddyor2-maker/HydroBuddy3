// C8 acceptance probe: calls the product API on the actual platform runtime.
// Independent balance assertions only; never supplies a calculated product result.
function check(condition, message) {
  if (!condition) throw new Error("C8: " + message);
}

function near(actual, expected, label) {
  check(Number.isFinite(actual) && Number.isFinite(expected)
    && Math.abs(actual - expected) <= 1e-8 * Math.max(1, Math.abs(expected)), label);
}

function sameMap(actual, expected, label) {
  check(Object.keys(actual).length === Object.keys(expected).length, label + ": keys");
  for (const [key, value] of Object.entries(expected)) near(actual[key], value, label + ": " + key);
}

async function verifyRoundtrip(api, recipe, plan, name, tag) {
  const previous = name.replace(/_(relaunch|offline)_/, "_connected_");
  if (previous !== name) await verifyStoredRecipe(api, plan, previous + ".yml", tag + " cold restart");
  const saved = await api.saveRecipeData({ ...recipe, name, stock_solution: plan.settings });
  await verifyStoredRecipe(api, plan, saved.filename, tag);
}

async function verifyStoredRecipe(api, plan, filename, tag) {
  const reopened = await api.fetchRecipeData(filename);
  check(reopened.stock_solution, tag + " persisted stock settings");
  const restored = await api.planStocks({
    recipe: reopened, settings: reopened.stock_solution,
    injection: { flow_basis: "final", flow_l_per_h: 1000 },
  });
  check(restored.injection_plan.controller_draft.draft_fingerprint
    === plan.injection_plan.controller_draft.draft_fingerprint, tag + " restored draft");
  sameMap(restored.final_solution.elements_mg_per_l, plan.final_solution.elements_mg_per_l, tag + " restored elements");
}

async function exerciseUnequalRatios(api, recipe, plan, directFinal, expected, label, tag) {
  const tanks = Object.fromEntries(Object.keys(plan.settings.tanks).map((id, index) =>
    [id, { ...plan.settings.tanks[id], liters: 20, factor: 80 + 20 * index }]));
  const settings = { ...plan.settings, tanks };
  const withoutFlow = await api.planStocks({ recipe, settings });
  check(withoutFlow.complete && withoutFlow.delivery.duration_h == null
    && withoutFlow.injection_plan == null, tag + " independent preparation");
  const active = withoutFlow.tanks.map(tank => tank.id);
  const withdrawals = Object.fromEntries(active.map(id => [id, 1000 / tanks[id].factor]));
  const carrier = 1000 - Object.values(withdrawals).reduce((sum, volume) => sum + volume, 0)
    - withoutFlow.delivery.direct_liquid_liters;
  near(withoutFlow.delivery.carrier_water_liters, carrier, tag + " independent carrier balance");
  for (const tank of withoutFlow.tanks) {
    near(tank.factor, tanks[tank.id].factor, tag + " independent factor");
    near(tank.dose_ml / 1000, withdrawals[tank.id], tag + " independent withdrawal");
    near(tank.capacity_final_m3, tanks[tank.id].liters * tanks[tank.id].factor / 1000, tag + " tank capacity");
    near(tank.dose_l_per_carrier_m3, withdrawals[tank.id] * 1000 / carrier, tag + " carrier dose");
  }
  sameMap(Object.fromEntries(withoutFlow.tanks.flatMap(tank => tank.ingredients.map(item =>
    [item.name, item.stock_amount_per_l * withdrawals[tank.id]]))), expected, tag + " unequal factor mass balance");
  sameMap(withoutFlow.final_solution.fertilizer_elements_mg_per_l, directFinal.fertilizer_elements_mg_per_l,
    tag + " unequal factor nutrient balance");
  const injected = await api.planStocks({ recipe, settings: withoutFlow.settings,
    injection: { flow_basis: "final", flow_l_per_h: 1000 } });
  sameMap(Object.fromEntries(injected.injection_plan.channels.map(row => [row.channel_id, row.required_flow_l_per_h])),
    withdrawals, tag + " unequal factor pump targets");
  near(injected.injection_plan.duration_h, 1, tag + " unequal factor duration");
  sameMap(injected.final_solution.elements_mg_per_l, withoutFlow.final_solution.elements_mg_per_l,
    tag + " injection does not change nutrition");
  const fromCarrier = await api.planStocks({ recipe, settings: withoutFlow.settings,
    injection: { flow_basis: "carrier", flow_l_per_h: carrier } });
  near(fromCarrier.injection_plan.final_flow_l_per_h, 1000, tag + " unequal carrier/final parity");
  sameMap(Object.fromEntries(fromCarrier.injection_plan.channels.map(row => [row.channel_id, row.required_flow_l_per_h])),
    withdrawals, tag + " unequal carrier pump targets");
  await verifyRoundtrip(api, recipe, injected, label + "_unequal_" + tag, tag + " unequal");
  return { withdrawals, carrier, draft: injected.injection_plan.controller_draft.draft_fingerprint };
}

export async function exerciseStockParity(api, fixture, fertilizers, label) {
  const water = fixture.water_raw;
  const recipe = { liters: 1000, water_mg_l: water, osmosis_percent: 0, fertilizers };
  const expected = Object.fromEntries(fertilizers.filter(row => row.grams > 0).map(row => [row.name, row.grams]));
  const direct = await api.planStocks({ recipe, settings: { schema_version: 2, mode: "direct" } });
  check(direct.complete && direct.mode === "direct", "direct preparation");
  const directFinal = direct.final_solution;
  const result = [];
  const modes = [["direct", 0], ["ab", 2], ...Array.from({ length: 11 }, (_, index) => ["multi", index + 2])];
  for (const [mode, count] of modes) {
    const tag = mode + "-" + count;
    const tanks = Object.fromEntries(Array.from("ABCDEFGHIJKL".slice(0, count),
      id => [id, { liters: 10, factor: 100, temperature_c: 20 }]));
    const settings = { schema_version: 2, mode, tanks };
    const seed = mode === "direct" ? direct : await api.planStocks({ recipe, settings, suggest_assignments: true });
    check(seed.complete, tag + " preparation");
    const assignments = Object.fromEntries(seed.ingredients.map(item => [item.name, item.assignment]));
    if (mode !== "direct") {
      // Split already allocated compatible groups to exercise otherwise empty channels.
      for (const id of Object.keys(tanks)) {
        if (Object.values(assignments).includes(id)) continue;
        const name = Object.keys(assignments).find(key => assignments[key] !== "separate"
          && Object.values(assignments).filter(value => value === assignments[key]).length > 1);
        if (name) assignments[name] = id;
      }
    }
    const plan = await api.planStocks({
      recipe, settings: { ...settings, assignments },
      injection: { flow_basis: "final", flow_l_per_h: 1000 },
    });
    check(plan.complete && plan.mode === mode, tag + " complete");
    check(Object.keys(plan.settings.tanks).length === count, tag + " configured channels");
    check(plan.tanks.length === (mode === "direct" ? 0 : Math.min(count, Object.keys(expected).length)), tag + " active channels");
    const actual = mode === "direct"
      ? Object.fromEntries(plan.ingredients.map(item => [item.name, item.recipe_amount]))
      : Object.fromEntries(plan.tanks.flatMap(tank => tank.ingredients.map(item =>
        [item.name, item.stock_amount * tank.dose_ml / 1000 / tank.liters])));
    sameMap(actual, expected, tag + " reconstructed product doses");
    const delivery = plan.delivery;
    near(delivery.stock_injected_liters, 10 * plan.tanks.length, tag + " stock volume");
    near(delivery.carrier_water_liters + delivery.stock_injected_liters + delivery.direct_liquid_liters, 1000, tag + " water balance");
    sameMap(plan.final_solution.fertilizer_elements_mg_per_l, directFinal.fertilizer_elements_mg_per_l, tag + " fertilizer elements");
    for (const [key, value] of Object.entries(directFinal.water_elements_mg_per_l)) {
      near(plan.final_solution.water_elements_mg_per_l[key], value * delivery.carrier_water_liters / 1000, tag + " water " + key);
    }
    check(plan.final_solution.water_evidence.Mn.status === "below_detection_limit", tag + " water evidence");
    check(plan.final_solution.final_elements_verified_mg_per_l.N_NH4 === null, tag + " unknown NH4");
    const injection = plan.injection_plan;
    const draft = injection.controller_draft;
    check(draft.hardware_command === false && draft.authorization === "not_authorized", tag + " draft only");
    near(injection.final_flow_l_per_h, 1000, tag + " final flow");
    near(injection.duration_h, 1, tag + " duration");
    const volumes = mode === "direct" ? { direct: 1000 }
      : Object.fromEntries(plan.tanks.map(tank => [tank.id, tank.dose_ml / 1000]));
    sameMap(Object.fromEntries(injection.channels.map(row => [row.channel_id, row.required_liters])), volumes, tag + " required volume");
    sameMap(Object.fromEntries(injection.channels.map(row => [row.channel_id, row.required_flow_l_per_h])), volumes, tag + " target flow");
    if (mode !== "direct") {
      const other = await api.planStocks({
        recipe, settings: plan.settings,
        injection: { flow_basis: "carrier", flow_l_per_h: delivery.carrier_water_liters },
      });
      near(other.injection_plan.final_flow_l_per_h, 1000, tag + " carrier/final parity");
      check(other.injection_plan.controller_draft.preparation_fingerprint === draft.preparation_fingerprint, tag + " preparation identity");
      sameMap(Object.fromEntries(other.injection_plan.channels.map(row => [row.channel_id, row.required_flow_l_per_h])), volumes, tag + " carrier flow targets");
    }
    await verifyRoundtrip(api, recipe, plan, label + "_" + tag, tag);
    const unequal = mode === "direct" ? null : await exerciseUnequalRatios(api, recipe, plan, directFinal, expected, label, tag);
    result.push({ mode, count, active: plan.tanks.length, volumes, carrier: delivery.carrier_water_liters, unequal,
      preparation: draft.preparation_fingerprint, draft: draft.draft_fingerprint,
      elements: plan.final_solution.elements_mg_per_l });
  }
  check(result.length === 13, "all 13 delivery layouts");
  return result;
}

// Drive existing DOM controls; no replacement controller or mocked API.
export async function exerciseStockControls() {
  const assert = (condition, label) => { if (!condition) throw new Error("C8 UI: " + label); };
  const el = (selector) => document.querySelector(selector);
  const wait = async (predicate, label) => {
    const end = Date.now() + 180000;
    while (Date.now() < end) {
      if (predicate()) return;
      await new Promise(resolve => setTimeout(resolve, 200));
    }
    throw new Error("C8 UI timeout: " + label + "; stock status: " + (el("#stockStatus")?.textContent || "")
      + "; profile: " + (el("#profileName")?.value || "")
      + "; calculator current: " + !el("#copyCalculatorResults")?.disabled);
  };
  const set = (selector, value) => {
    const input = el(selector);
    assert(input, selector);
    input.value = String(value);
    input.dispatchEvent(new Event("input", { bubbles: true }));
    input.dispatchEvent(new Event("change", { bubbles: true }));
  };
  const tankField = (id, name) => '[data-tank="' + id + '"][data-field="' + name + '"]';
  el("[data-shell-view='fertilizers']").click();
  await wait(() => [...el("#profileSelect").options].some(o => o.value === "reference_calcinit_1g_per_l.yml"), "reference recipe");
  const option = [...el("#profileSelect").options].find(o => o.value === "reference_calcinit_1g_per_l.yml");
  const expectedName = option.textContent.replace(/^★ /, "").trim();
  set("#profileSelect", option.value);
  // A previous or empty one-row calculation can already have an enabled copy
  // button. Wait for the actual asynchronous recipe application, not that stale UI.
  set("#profileName", "");
  el("#loadProfile").click();
  await wait(() => el("#profileName").value === expectedName
    && document.querySelectorAll("#fertilizerSelectTable .searchable-combobox-input").length === 1
    && Boolean(el("#fertilizerSelectTable .searchable-combobox-input")?.value)
    && /[1-9]/.test(el("#calculatorTable tbody input")?.value || ""), "actual recipe loaded with positive dose");
  el("#calculateBtn").click();
  await wait(() => el("#copyCalculatorResults") && !el("#copyCalculatorResults").disabled,
    "current calculator result");
  el("[data-shell-view='stocks']").click();
  await wait(() => el("#stockIngredients select[data-material]"), "stock assignments");
  set("#stockDeliveryMode", "direct");
  el("#updateStocks").click();
  await wait(() => !el("#stockOutput").hidden && !el("#copyStocks").disabled, "direct result");
  el("#stockManualEC").open = true;
  set("#stockManualEC-final", "0");
  el("#stockManualECSave").click();
  await wait(() => !el("#copyStocks").disabled && el("#stockManualEC-final")?.value === "0", "recorded final EC");
  set("#stockDeliveryMode", "ab");
  assert(document.querySelectorAll('#stockTankSettings [data-field="liters"]').length === 2, "A/B controls");
  set("#stockDeliveryMode", "multi");
  for (let count = 2; count <= 12; count++) {
    set("#stockTankCount", count);
    assert(document.querySelectorAll('#stockTankSettings [data-field="liters"]').length === count, "tank count " + count);
  }
  if (!el("#stockIndependent").checked) el("#stockIndependent").click();
  set(tankField("L", "liters"), 20);
  set(tankField("L", "factor"), 160);
  set(tankField("L", "role"), "inactive");
  el(tankField("L", "prepared")).click();
  set("#stockPreparedAvailable-L", 7);
  set("#stockPreparedActual-L", 8);
  assert(el("#stockIndependent").checked && el("#stockIndependent").disabled, "prepared tank requires independent configuration");
  assert(el("#stockVolume").disabled && el("#stockFactor").disabled, "no bulk rewrite of prepared stock");
  set("#stockTankCount", 2);
  assert(el("#stockTankCount").value === "12", "prepared inventory count reduction must be rejected");
  assert(el("#stockPreparedAvailable-L").value === "7", "prepared inventory preserved");
  set("#stockDeliveryMode", "ab");
  assert(el("#stockDeliveryMode").value === "multi", "prepared inventory mode reduction must be rejected");
  assert(el("#stockPreparedActual-L").value === "8", "actual inventory preserved");
  el(tankField("L", "prepared")).click();
  assert(!el("#stockIndependent").disabled, "explicit removal releases independent configuration lock");
  set(tankField("L", "role"), "fertilizer");
  set("#stockTankCount", 2);
  assert(el("#stockTankCount").value === "2", "explicitly cleared inventory permits resize");
  set("#stockDeliveryMode", "ab");
  const assignment = el("#stockIngredients select[data-material]");
  assert(assignment && document.querySelectorAll("#stockIngredients select[data-material]").length === 1,
    "one actual recipe material");
  assignment.value = "A";
  assignment.dispatchEvent(new Event("change", { bubbles: true }));
  el("#updateStocks").click();
  await wait(() => !el("#stockOutput").hidden && !el("#copyStocks").disabled
    && el("#stockTankCards .stock-tank"), "A/B actual tank calculation");
  el("#closeStocks").click();
  return true;
}

// C15: a common runtime acceptance scenario. Inputs are explicit synthetic
// observations, never a claim of physical sensor, pump or PLC commissioning.
export async function exerciseSessionSafety(api) {
  const assert = (condition, label) => { if (!condition) throw new Error("C15: " + label); };
  const clone = value => JSON.parse(JSON.stringify(value));
  const channels = ["main", "A", "B"];
  const point = { min_flow_l_per_h: 0, max_flow_l_per_h: 100, calibrated_pressure_bar: 2 };
  const meter = { raw_unit: "register", raw_low: 0, raw_high: 10,
    flow_low_m3_h: 0, flow_high_m3_h: 10, pulses_per_liter: 10 };
  const profile = { profile_id: "c15-runtime", revision: 1, name: "C15 acceptance", transport: "manual",
    pumps: { A: point, B: point }, simultaneous_max_flow_l_per_h: 100,
    flowmeters: Object.fromEntries(channels.map(channel => [channel, meter])),
    pump_curves: Object.fromEntries(["A", "B"].map(channel => [channel, {
      unit: "Hz", pressure_bar: 2, points: [{ flow_l_per_h: 0, setpoint: 0 }, { flow_l_per_h: 100, setpoint: 50 }],
    }])) };
  const descriptor = await api.validateEquipmentProfile(profile);
  assert(descriptor.fingerprint, "equipment identity");
  const baseline = Object.fromEntries(channels.map(channel => [channel, { epoch: "c15", count: 1000 }]));
  const session = { session_id: "c15-runtime", evaluated_at_s: 101, max_sample_age_s: 2,
    minimum_main_flow_m3_h: 0.01, tolerance_percent: 5, max_channel_skew_s: 0.2,
    communication_ok: true, previous_stop_latched: false, main_flow_basis: "carrier",
    profile, profile_fingerprint: descriptor.fingerprint,
    pumps: Object.fromEntries(["A", "B"].map(channel => [channel,
      { ...point, operating_pressure_bar: 2, available_liters: 50 }])),
    counter_baselines: clone(baseline), previous_counters: clone(baseline),
    samples: Object.fromEntries(channels.map(channel => [channel, { sampled_at_s: 100, quality: "good",
      raw_unit: "register", raw: channel === "main" ? 0.98 : 0.01,
      counter: { epoch: "c15", count: channel === "main" ? 1490 : 1005 } }])) };
  const request = { recipe: { liters: 1000, water_mg_l: {}, osmosis_percent: 100,
    fertilizers: [{ name: "KNO₃", grams: 10 }, { name: "KH₂PO₄", grams: 10 }] },
    settings: { mode: "ab", tanks: { A: { liters: 1000, factor: 100 }, B: { liters: 1000, factor: 100 } },
      assignments: { "KNO₃": "A", "KH₂PO₄": "B" } } };
  const preview = async settings => api.planStocks({ ...request, session_preview: settings });
  const healthy = await preview(session);
  const reference = healthy.final_solution.elements_mg_per_l;
  const guard = report => assert(report.hardware_command === false && report.automatic_restart_allowed === false
    && report.safety_review.independent_plc_safety_verified === false
    && report.safety_review.hardware_stop_verified === false, "never claims physical authorization");
  const valid = (result, mode) => {
    const report = result.session_preview;
    guard(report);
    assert(!report.stop_required, mode + ": " + JSON.stringify(report.stop_reasons));
    sameMap(result.final_solution.elements_mg_per_l, reference, mode + " preserved recipe");
    sameMap(report.mode_review.effective_flow_targets_l_per_h, { A: 10, B: 10 }, mode + " flow");
    near(report.mode_review.pump_setpoints.A.value, 5, mode + " calibrated setpoint");
    assert(report.mode_review.automatic_correction_allowed === false, mode + " observation only");
    return report;
  };
  valid(healthy, "proportional");
  const fixed = clone(session);
  fixed.mode_settings = { mode: "fixed_session" };
  const fixedReport = valid(await preview(fixed), "fixed_session");
  near(fixedReport.mode_review.fixed_session_budget.water_remaining_liters, 931, "fixed carrier budget");
  const expectedEC = healthy.final_solution.ec.ec_mS_per_cm["25.0"];
  assert(Number.isFinite(expectedEC) && expectedEC > 0, "recipe EC");
  for (const mode of ["target_ec", "hybrid"]) {
    const input = clone(session);
    input.mode_settings = { mode, ec_target_mS_cm: expectedEC, ec_tolerance_mS_cm: 0.01,
      ec_reading: { sampled_at_s: 100, quality: "good", value: expectedEC, unit: "mS/cm", temperature_basis_c: 25 },
      ph_reading: { sampled_at_s: 100, quality: "good", value: 6, unit: "pH" } };
    const report = valid(await preview(input), mode);
    assert(report.mode_review.ec.comparable, mode + " EC basis");
    if (mode === "hybrid") assert(report.mode_review.ph.correction === "requires_stage_8", "pH not commanded");
  }
  const stopped = (result, reason) => {
    const report = result.session_preview;
    guard(report);
    assert(report.stop_required && report.stop_latched_preview && report.stop_reasons.includes(reason),
      reason + ": " + JSON.stringify(report.stop_reasons));
    assert(report.targets === null && report.proportional_contract === null
      && Object.keys(report.mode_review.pump_setpoints).length === 0
      && Object.keys(report.mode_review.effective_flow_targets_l_per_h).length === 0
      && report.mode_review.ec_adjustment === null, reason + " no active command");
    sameMap(result.final_solution.elements_mg_per_l, reference, reason + " preserved recipe");
  };
  const faults = [
    ["insufficient_main_flow", input => { input.samples.main.raw = 0; }],
    ["A:invalid_sample_quality_or_unit", input => { input.samples.A.quality = "fault"; }],
    ["communication_lost", input => { input.communication_ok = false; }],
    ["A:session_inventory_exhausted", input => { input.samples.A.counter.count = 1500; }],
    ["previous_stop_latched", input => { input.previous_stop_latched = true; }],
    ["main:invalid_sample_time", input => { input.samples.main.sampled_at_s = 98; }],
    ["A:invalid_sample_time", input => { input.samples.A.sampled_at_s = 102; }],
    ["B:missing_meter_or_sample", input => { delete input.samples.B; }],
    ["A:counter_discontinuity", input => { input.samples.A.counter.epoch = "reset"; }],
    ["pressure:invalid_or_outside_limits", input => {
      input.mode_settings = { pressure_limit: { minimum: 1, maximum: 3 },
        pressure_reading: { sampled_at_s: 100, quality: "good", value: 4, unit: "bar" } };
    }],
    ["level:invalid_or_outside_limits", input => {
      input.mode_settings = { level_limit: { minimum: 5, maximum: 50 },
        level_reading: { sampled_at_s: 100, quality: "good", value: 1, unit: "L" } };
    }],
    ["temperature:invalid_or_outside_limits", input => {
      input.mode_settings = { temperature_limit: { minimum: 10, maximum: 35 },
        temperature_reading: { sampled_at_s: 100, quality: "good", value: 40, unit: "°C" } };
    }],
  ];
  for (const [reason, mutate] of faults) {
    const input = clone(session);
    mutate(input);
    stopped(await preview(input), reason);
  }
  const steps = [102, 103].map(stamp => ({ evaluated_at_s: stamp, communication_ok: true,
    samples: Object.fromEntries(channels.map(channel => [channel, {
      ...clone(session.samples[channel]), sampled_at_s: stamp,
    }])) }));
  steps[0].samples.main.raw = 0;
  const traced = await api.planStocks({ ...request, session_trace: { initial: session,
    max_step_gap_s: 3, acknowledgement_timeout_s: 2, steps } });
  const trace = traced.session_trace;
  assert(trace.history[0].proposal !== null, "healthy simulated proposal");
  assert(trace.history[1].report.stop_reasons.includes("insufficient_main_flow")
    && trace.history[2].report.stop_reasons.includes("previous_stop_latched"), "latched trace recovery");
  assert(trace.stop_latched && trace.pending_proposal === null && trace.hardware_command === false
    && trace.automatic_restart_allowed === false, "trace never rearms");
  sameMap(traced.final_solution.elements_mg_per_l, reference, "trace preserved recipe");
  return { modes: ["proportional", "fixed_session", "target_ec", "hybrid"],
    fault_reasons: faults.map(([reason]) => reason), trace_latched: true,
    recipe_preserved: true, hardware_command: false, physical_validation: false };
}

// C16.7 uses the same real product API in HTTP, WebAssembly and native shells.
// Measurements and ACKs are supplied test observations for the software simulation.
export async function exerciseAcidSessionSafety(api, label) {
  const assert = (condition, message) => { if (!condition) throw new Error("C16.7: " + message); };
  const product = { chemical: "HNO3", concentration_wt_percent: 38, density_g_ml: 1.2335 };
  const { names: [name] } = await api.registerAcidProducts({ products: [product] });
  const recipe = { liters: 1000, fertilizers: [{ name: "KNO₃", grams: 10 }], water_mg_l: { K: 30 } };
  const settings = { mode: "ab", tanks: { A: { liters: 10, factor: 100 }, B: { liters: 10, factor: 100 } },
    assignments: { "KNO₃": "A", [name]: "separate" },
    carrier_temperature: { chemistry_evidence: { measured_ph: 7.5, alkalinity_mg_l_as_caco3: 120 } },
    irrigation_acid: { ...product, target_ph: 5.8 } };
  const advice = (await api.planStocks({ recipe, settings })).delivery.irrigation_acid;
  assert(advice.status === "estimated" && advice.delivered_product_ml > 0, "positive upstream dose");
  recipe.fertilizers.push({ name, grams: advice.delivered_product_ml });
  recipe.ph_adjuster_names = [name];
  const request = { recipe, settings };
  const delivery = await api.planStocks(request);
  const receipt = delivery.delivery.acid_receipt;
  assert(receipt.status === "received" && receipt.route === "independent"
    && receipt.hardware_command === false, "independent upstream receipt");
  near(receipt.independent_dose_liters, advice.delivered_product_ml / 1000, "independent dose");
  const confirmed = await api.planStocks({ ...request, acid_receipt_fingerprint: receipt.fingerprint });
  assert(confirmed.delivery.confirmed_acid_receipt_fingerprint === receipt.fingerprint, "verified receipt");
  const changed = { ...request, recipe: { ...recipe, fertilizers: [{ name: "KNO₃", grams: 11 }, recipe.fertilizers[1]] } };
  const changedReceipt = (await api.planStocks(changed)).delivery.acid_receipt;
  assert(changedReceipt.fingerprint !== receipt.fingerprint, "recipe change invalidates receipt");

  const point = { min_flow_l_per_h: 0, max_flow_l_per_h: 100, calibrated_pressure_bar: 2 };
  const meter = { raw_unit: "register", raw_low: 0, raw_high: 10, flow_low_m3_h: 0, flow_high_m3_h: 10, pulses_per_liter: 10 };
  const processSensors = ["ph", "ph_inlet", "temperature", "temperature_inlet"];
  const sensors = Object.fromEntries([...processSensors, "ec", "ec_inlet"].map(sensor => [
    sensor, { sensor_id: sensor, input_id: sensor, interface: "RS485", calibration_reference: "software-test",
      minimum: 0, maximum: sensor.startsWith("ph") ? 14 : 45 },
  ]));
  const profile = { profile_id: "c16-runtime", revision: 1, name: "C16 software acceptance", transport: "manual",
    pumps: { C: point }, simultaneous_max_flow_l_per_h: 100,
    flowmeters: { main: { ...meter, meter_id: "carrier" }, C: { ...meter, meter_id: "acid" } },
    ph_reagent_channels: { acid: "C" },
    pump_nameplates: { C: { model: "test-pump", motor_model: "test-motor", drive_type: "variable_frequency" } },
    pump_curves: { C: { unit: "Hz", pressure_bar: 2, points: [{ flow_l_per_h: 0, setpoint: 0 }, { flow_l_per_h: 100, setpoint: 50 }] } },
    ph_reagents: { acid: { chemical: product.chemical, concentration_wt_percent: product.concentration_wt_percent,
      density_kg_l: product.density_g_ml, density_temperature_c: 25, available_liters: 20 } },
    chemistry_module: { module_id: "simulation", model: "software-test", acid_sensor_max_skew_s: 1, sensors } };
  const descriptor = await api.validateEquipmentProfile(profile);
  const count = n => ({ epoch: "c16", count: n });
  const reading = (sampled_at_s, value, unit) => ({ sampled_at_s, value, unit, quality: "good" });
  const observations = stamp => Object.fromEntries([...processSensors.map(sensor =>
    sensor.startsWith("ph") ? [sensor, 7, "pH"] : [sensor, 25, "°C"]), ["pressure", 2, "bar"], ["level", 20, "L"]]
    .map(([sensor, value, unit]) => [sensor + "_reading", reading(stamp, value, unit)]));
  const limits = Object.fromEntries(processSensors.map(sensor => [sensor + "_limit", sensor.startsWith("ph")
    ? { minimum: 4, maximum: 9 } : { minimum: 5, maximum: 45 }]));
  const samples = (stamp, main) => ({
    main: { sampled_at_s: stamp, quality: "good", raw_unit: "register", raw: 1, counter: count(main) },
    C: { sampled_at_s: stamp, quality: "good", raw_unit: "register", raw: 0, counter: count(0) },
  });
  const baselines = { main: count(0), C: count(0) };
  const initial = { session_id: "c16-runtime", evaluated_at_s: 101, max_sample_age_s: 3,
    max_channel_skew_s: 1, minimum_main_flow_m3_h: 0.01, tolerance_percent: 0, communication_ok: true,
    previous_stop_latched: false, profile: descriptor.profile, profile_fingerprint: descriptor.fingerprint,
    main_flow_basis: "carrier", acid_receipt_fingerprint: receipt.fingerprint,
    samples: samples(100, 0), counter_baselines: baselines, previous_counters: baselines,
    mode_settings: { acid_review: true, ...limits, ...observations(100), acid_level_channel: "C",
      pressure_limit: { minimum: 1, maximum: 3 }, level_limit: { minimum: 0.1, maximum: 25 } } };
  const capacity = async (payload, session) =>
    (await api.planStocks({ ...payload, session_preview: session })).session_preview.mode_review.acid_pump_review.capacity_review;
  const reviewed = await capacity(request, initial);
  assert(reviewed.status === "diagnostic_candidate" && reviewed.proposal?.fingerprint
    && reviewed.execution_authorized === false, "calibrated diagnostic capacity " + JSON.stringify(reviewed.reasons));
  const session = { ...initial, acid_capacity_fingerprint: reviewed.proposal.fingerprint };
  const accepted = await capacity(request, session);
  assert(accepted.diagnostic_confirmed && !accepted.plc_acknowledged && !accepted.execution_authorized, "capacity confirmation");
  assert((await capacity(changed, session)).proposal === null, "old receipt cannot produce a revised recipe proposal");

  const acid_feedback = { tolerance_ph: 0.1, mixing_delay_s: 1, observation_window_s: 1, maximum_fraction: 0.5,
    maximum_step_fraction: 0.2, outlet_minimum_ph: 4, outlet_maximum_ph: 9 };
  const simulate = steps => api.planStocks({ ...request, session_trace: { initial: session, acid_capacity_only: true,
    acid_feedback, max_step_gap_s: 3, acknowledgement_timeout_s: 2, steps } });
  const started = (await simulate([])).session_trace;
  const proposal = started.pending_proposal;
  assert(proposal?.kind === "acid_feedback_simulation" && proposal.hardware_command === false, "simulated numbered proposal");
  const step = (stamp, main) => ({ evaluated_at_s: stamp, communication_ok: true,
    samples: samples(stamp, main), mode_readings: { ...initial.mode_settings, ...observations(stamp) } });
  const ack = { sequence: proposal.sequence, fingerprint: proposal.fingerprint, status: "accepted", acknowledged_at_s: 102 };
  const atAck = { ...step(102, 1), acknowledgement: ack };
  const duringMix = (await simulate([atAck])).session_trace;
  assert(duringMix.history[1].acknowledgement === "acknowledged" && duringMix.pending_proposal === null
    && !duringMix.stop_latched, "acknowledgement must wait for mixing");
  const mixed = await simulate([atAck, step(105, 2)]);
  const report = mixed.session_trace.acid_report;
  assert(mixed.session_trace.pending_proposal?.sequence > proposal.sequence && !mixed.session_trace.stop_latched,
    "fresh mixed sample permits the next proposal: " + JSON.stringify({ proposal: mixed.session_trace.pending_proposal,
      last: mixed.session_trace.history.at(-1).report.mode_review.acid_feedback,
      stop: mixed.session_trace.history.at(-1).report.stop_reasons }));
  assert(report.receipt_fingerprint === receipt.fingerprint && report.hardware_command === false
    && report.live_measurement === false && report.upstream_review.recipe_changed === false
    && report.upstream_review.automatic_recalculation === false && report.upstream_review.observed_liters === 0,
  "report preserves observation and authority boundaries");
  near(report.upstream_review.difference_liters, -receipt.independent_dose_liters, "signed dose difference");
  sameMap(mixed.final_solution.fertilizer_elements_mg_per_l, delivery.final_solution.fertilizer_elements_mg_per_l, "acid trace preserved fertilizer inventory");
  const failedAck = (await simulate([{ ...atAck, acknowledgement: { ...ack, fingerprint: "0".repeat(64) } }])).session_trace;
  assert(failedAck.stop_latched && failedAck.pending_proposal === null, "reject unrelated acknowledgement");
  const lost = (await simulate([atAck, { ...step(103, 1), communication_ok: false }, step(104, 2)])).session_trace;
  assert(lost.stop_latched && lost.pending_proposal === null && lost.automatic_restart_allowed === false
    && lost.acid_report.upstream_review.observed_liters === null, "communication recovery cannot rearm or invent delivery");

  const verifySavedReceipt = async filename => {
    const reopened = await api.fetchRecipeData(filename);
    const restored = await api.planStocks({ recipe: reopened, settings: reopened.stock_solution });
    assert(restored.delivery.acid_receipt.fingerprint === receipt.fingerprint && !restored.session_trace,
      "restored recipe keeps the receipt without rearming a session: " + JSON.stringify(restored.delivery.acid_receipt));
  };
  const connectedLabel = label.replace(/_(relaunch|offline)(?=_|$)/, "_connected");
  if (connectedLabel !== label) await verifySavedReceipt(connectedLabel + ".yml");
  const stored = await api.saveRecipeData({ ...recipe, name: label, stock_solution: delivery.settings });
  await verifySavedReceipt(stored.filename);
  return { receipt_verified: true, numbered_ack: true, mixing_delay: true, recipe_preserved: true,
    stale_receipt_rejected: true, wrong_ack_latched: true, disconnect_latched: true,
    restored_receipt: true, hardware_command: false, physical_validation: false };
}
