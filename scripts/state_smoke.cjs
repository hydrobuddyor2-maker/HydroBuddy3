const assert = require("node:assert/strict");
const fs = require("node:fs");
const { URL } = require("node:url");
const { chromium } = require("playwright");
const { assertHistoryComparisonRequests, assertHistoryListRequests } = require("./history_list_smoke.cjs");

const browserCandidates = process.platform === "win32"
  ? ["C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe", "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe"]
  : ["/usr/bin/google-chrome", "/usr/bin/chromium", "/usr/bin/chromium-browser"];
const executablePath = process.env.HORTICALC_BROWSER_PATH
  || browserCandidates.find((candidate) => fs.existsSync(candidate));
const selectedFertilizer = "Yara Tera CALCINIT";
const allowedStorageKey = "last_fertilizers_allowed::global";

async function calculationReady(page) {
  await page.locator("#copyCalculatorResults:not([disabled])").waitFor({ state: "attached" });
}

async function assertSolverSelection(page) {
  await page.locator('[data-shell-view="solver"]').click();
  assert.deepEqual(await page.locator("#solverAllowedFertilizers input:checked")
    .evaluateAll((inputs) => inputs.map((input) => input.value)), [selectedFertilizer]);
  const selected = page.locator(`#solverAllowedFertilizers input[value="${selectedFertilizer}"]`);
  await selected.uncheck();
  assert.deepEqual(await page.evaluate((key) => JSON.parse(globalThis.localStorage.getItem(key)), allowedStorageKey), []);
  await selected.check();
  await page.reload();
  await page.locator('#apiStatus[data-state="ready"]').waitFor();
  await page.locator('[data-shell-view="solver"]').click();
  assert.equal(await selected.isChecked(), true);
}

async function assertCatalogPruning(page) {
  const catalog = await (await page.request.get("/fertilizers")).json();
  const withoutSelected = catalog.filter(({ name }) => name !== selectedFertilizer);
  const handler = (route) => route.fulfill({ json: withoutSelected });
  await page.route("**/fertilizers", handler);
  await page.locator('[data-shell-view="editor"]').click();
  await page.locator("#fertEditorLoad").click();
  await page.waitForFunction(() => !Array.from(document.querySelectorAll(
    '#fertilizerEditorTable input[data-field="name"]',
  )).some((input) => input.value === "Yara Tera CALCINIT"));
  assert.deepEqual(await page.evaluate((key) => JSON.parse(globalThis.localStorage.getItem(key)), allowedStorageKey), []);
  await page.unroute("**/fertilizers", handler);
  await page.locator("#fertEditorLoad").click();
  await page.waitForFunction(() => Array.from(document.querySelectorAll(
    '#fertilizerEditorTable input[data-field="name"]',
  )).some((input) => input.value === "Yara Tera CALCINIT"));
  await page.locator('[data-shell-view="solver"]').click();
  await page.locator(`#solverAllowedFertilizers input[value="${selectedFertilizer}"]`).check();
}

async function assertTraceScaling(page) {
  await page.locator('[data-shell-view="fertilizers"]').click();
  await page.locator(".rail-settings").evaluate((details) => { details.open = true; });
  const volume = page.locator("#configLiters");
  await volume.fill("1");
  const fertilizer = page.locator("#fertilizerSelectTable .searchable-combobox-input").first();
  await fertilizer.fill("Calcinit");
  await fertilizer.press("Enter");
  const amount = page.locator("#calculatorTable tbody input").first();
  await amount.fill("0.0002");
  await calculationReady(page);
  await page.locator("#calculatorScaleUp").click();
  await calculationReady(page);
  assert.ok(Math.abs(Number(await amount.inputValue()) / 0.00021 - 1) < 1e-10);
  await volume.fill("2");
  await calculationReady(page);
  assert.ok(Math.abs(Number(await amount.inputValue()) / 0.00042 - 1) < 1e-10);
  await volume.fill("1");
  await calculationReady(page);
  await page.locator("#calculatorScaleDown").click();
  await calculationReady(page);
  assert.equal(Number(await amount.inputValue()), 0.0002);
}

async function assertInvalidCalculatorDose(page) {
  const amount = page.locator("#calculatorTable tbody input").first();
  await amount.fill("wrong");
  assert.equal(await amount.getAttribute("aria-invalid"), "true");
  assert.equal(await page.locator("#copyCalculatorResults").isDisabled(), true);
  await amount.blur();
  assert.equal(await amount.inputValue(), "wrong");
  await amount.fill("۰٫۰۰۰۲");
  await calculationReady(page);
  assert.equal(await amount.getAttribute("aria-invalid"), "false");
}

async function assertWaterEditing(page, dialogs) {
  await page.locator('[data-shell-view="water"]').click();
  await page.locator("#osmosisPercent").fill("0");
  await calculationReady(page);
  const ordinary = page.waitForResponse((response) => response.url().endsWith("/calculate")
    && response.request().postDataJSON().water_mg_l.Ca === 123);
  await page.locator('[data-water-key="Ca"]').fill("123");
  assert.equal(await page.locator("#copyCalculatorResults").isDisabled(), true);
  const result = await (await ordinary).json();
  assert.ok(Math.abs(result.water_elements_mg_per_l.Ca - 123) < 1e-10);
  await calculationReady(page);
  const masses = await (await page.request.get("/molar-masses")).json();
  const bicarbonate = 2 * 17.848 * masses.HCO3 / (masses.CaCO3 / 2);
  const hardness = page.locator('[data-water-key="KH"]');
  const bicarbonateInput = page.locator('[data-water-key="HCO3"]');
  const carbonate = page.locator('[data-water-key="CO3"]');
  await bicarbonateInput.fill("");
  await carbonate.fill("");
  await page.locator('[data-water-key="CaCO3"]').fill("");
  await calculationReady(page);
  const helper = page.waitForResponse((response) => response.url().endsWith("/calculate")
    && response.request().postDataJSON().water_mg_l.KH === 2);
  await hardness.fill("2");
  await hardness.press("Enter");
  const helperResponse = await helper;
  assert.ok(helperResponse.ok());
  assert.equal(helperResponse.request().postDataJSON().water_mg_l.HCO3, undefined);
  const helperResult = await helperResponse.json();
  assert.ok(Math.abs(helperResult.water_blend.carbonate_alkalinity_meq_per_l - bicarbonate / masses.HCO3) < 1e-10);
  await calculationReady(page);
  assert.equal(await hardness.inputValue(), "2");
  assert.equal(await bicarbonateInput.inputValue(), "");
  const conflict = Promise.all([
    page.waitForResponse((response) => response.url().endsWith("/calculate")
      && response.request().postDataJSON().water_mg_l.HCO3 === 10),
    page.waitForEvent("dialog", { timeout: 5000 }),
  ]);
  await bicarbonateInput.fill("10");
  const [conflictResponse] = await conflict;
  assert.equal(conflictResponse.status(), 400);
  assert.equal(conflictResponse.request().postDataJSON().water_mg_l.KH, 2);
  assert.equal(dialogs.pop(), "Enter carbonate/bicarbonate or one alkalinity basis per source");
  assert.equal(await page.locator("#copyCalculatorResults").isDisabled(), true);
  await hardness.fill("");
  await bicarbonateInput.fill(String(bicarbonate));
  await calculationReady(page);
  const separateIons = page.waitForResponse((response) => {
    if (!response.url().endsWith("/calculate") || !response.ok()) return false;
    const analysis = response.request().postDataJSON().water_mg_l;
    return analysis.CO3 === 24 && Math.abs(analysis.HCO3 - bicarbonate) < 1e-10;
  });
  await carbonate.fill("۲۴");
  const carbonateResult = await (await separateIons).json();
  assert.ok(carbonateResult.water_blend.carbonate_alkalinity_meq_per_l > bicarbonate / masses.HCO3);
  assert.equal(await carbonate.inputValue(), "۲۴");
  await carbonate.blur();
  assert.equal(Number(await carbonate.inputValue()), 24);
  await carbonate.fill("");
  await calculationReady(page);
  const ratio = page.locator("#osmosisPercent");
  const calciumSummary = page.locator("#waterSummaryTable tbody .col-cao");
  assert.equal(await calciumSummary.textContent(), "123");
  await ratio.fill("abc");
  await ratio.blur();
  assert.equal(await ratio.inputValue(), "abc");
  assert.equal(await ratio.getAttribute("aria-invalid"), "true");
  await page.locator("#copyCalculatorResults[disabled]").waitFor({ state: "attached" });
  assert.equal(await calciumSummary.textContent(), "-");
  await ratio.fill("۱۰۱");
  await ratio.blur();
  assert.equal(await ratio.getAttribute("aria-invalid"), "true");
  await ratio.fill("۰");
  await ratio.blur();
  await calculationReady(page);
  assert.equal(await ratio.inputValue(), "0");
  assert.equal(await ratio.getAttribute("aria-invalid"), "false");

  const selected = await page.locator("#waterProfileSelect").inputValue();
  await page.locator("#languageSelect").selectOption("de");
  assert.equal(await page.locator("#waterProfileSelect").inputValue(), selected);
  assert.equal(Number(await page.locator('[data-water-key="Ca"]').inputValue()), 123);
  const calcium = page.locator('[data-water-key="Ca"]');
  await calcium.fill("۱۲۳٫۴۵۶");
  await calcium.blur();
  await calcium.press("Enter");
  assert.equal(await calcium.inputValue(), "123.456");
  const precise = page.waitForResponse((response) => response.url().endsWith("/calculate")
    && response.request().postDataJSON().osmosis_percent === 1);
  await ratio.fill("1");
  assert.equal((await precise).request().postDataJSON().water_mg_l.Ca, 123.456);
  const invalidAssay = Promise.all([
    page.waitForResponse((response) => response.url().endsWith("/calculate")),
    page.waitForEvent("dialog", { timeout: 5000 }),
  ]);
  await calcium.fill("0x10");
  const [rejectedCalculation] = await invalidAssay;
  assert.equal(rejectedCalculation.status(), 400);
  assert.equal(rejectedCalculation.request().postDataJSON().water_mg_l.Ca, "0x10");
  assert.equal((await rejectedCalculation.json()).detail, "Invalid value for Ca");
  assert.equal(dialogs.pop(), "Invalid value for Ca");
  assert.equal(await page.locator("#copyCalculatorResults").isDisabled(), true);
  await calcium.fill("123.456");
  await calculationReady(page);
  await page.locator("#languageSelect").selectOption("fa");
  assert.equal(await page.locator("html").getAttribute("dir"), "rtl");
  assert.equal(await page.locator("html").getAttribute("lang"), "fa");
  assert.equal(await page.locator("#waterContinueToSolver").innerText(), "ادامه به انتخاب فرمول و تنظیم نسخه");
  await ratio.fill("۱۰۱");
  await page.locator("#waterContinueToSolver").click();
  assert.equal(await ratio.evaluate((element) => document.activeElement === element), true);
  await ratio.fill("۰");
  await page.locator("#waterContinueToSolver").click();
  await page.locator("#solverMode").waitFor();
  await page.locator("#languageSelect").selectOption("en");
  assert.equal(await page.locator("html").getAttribute("dir"), "ltr");
  await page.locator('[data-shell-view="water"]').click();

  const profiles = await (await page.request.get("/water-profiles")).json();
  let updatedProfiles = [...profiles, { name: "Refresh", filename: "Refresh.yml" }];
  const collectionHandler = (route) => route.fulfill({
    json: route.request().method() === "GET" ? updatedProfiles : { status: "ok" },
  });
  await page.route("**/water-profiles", collectionHandler);
  await page.locator("#waterProfileName").fill("State test");
  await page.locator("#saveWaterProfile").click();
  await page.locator('#waterProfileSelect option[value="Refresh.yml"]').waitFor({ state: "attached" });
  assert.equal(await page.locator("#waterProfileSelect").inputValue(), selected);
  updatedProfiles = [];
  await page.locator("#saveWaterProfile").click();
  await page.waitForFunction(() => document.querySelector("#waterProfileSelect").options.length === 1);
  assert.equal(await page.locator("#waterProfileSelect").inputValue(), "");
  updatedProfiles = profiles;
  await page.locator("#saveWaterProfile").click();
  await page.locator('#waterProfileSelect option[value="default.yml"]').waitFor({ state: "attached" });
  await page.unroute("**/water-profiles", collectionHandler);
  await page.locator("#waterProfileSelect").selectOption("default.yml");
  await page.locator("#loadWaterProfile").click();
  await calculationReady(page);
}

async function assertMeasuredRoWater(page) {
  await page.locator('[data-shell-view="water"]').click();
  await page.locator('[data-water-key="Ca"]').fill("۱۲۰");
  await page.locator("#osmosisPercent").fill("۲۵");
  await page.locator("#useMeasuredRo").check();
  const calcium = page.locator('[data-ro-water-key="Ca"]');
  const magnesium = page.locator('[data-ro-water-key="Mg"]');
  const mixed = page.waitForResponse((response) => {
    if (!response.url().endsWith("/calculate") || !response.ok()) return false;
    const request = response.request().postDataJSON();
    return request.ro_mg_per_l?.Ca === 20 && request.ro_mg_per_l?.Mg === 0;
  });
  await calcium.fill("٢٠");
  await magnesium.fill("۰");
  const result = await (await mixed).json();
  assert.equal(result.water_blend.ro_basis, "measured_analysis");
  assert.ok(Math.abs(result.water_elements_verified_mg_per_l.Ca - 95) < 1e-10);
  const { well, ro } = result.contribution_balance.water_sources;
  assert.ok(Math.abs(well.verified_contribution_mg_per_l.Ca - 90) < 1e-10);
  assert.ok(Math.abs(ro.verified_contribution_mg_per_l.Ca - 5) < 1e-10);
  assert.equal(ro.input_evidence.Mg.status, "explicit_zero");
  assert.equal(ro.verified_contribution_mg_per_l.K, null);
  await page.locator("#waterSourceBreakdown summary").click();
  const calciumSources = await page.locator('[data-water-contribution="Ca"] td').allTextContents();
  assert.equal(Number(calciumSources[1]), 90);
  assert.equal(Number(calciumSources[2]), 5);
  await page.locator("#waterSourceBreakdown summary").click();

  await page.locator("#waterProfileName").fill("Measured RO smoke");
  const saving = page.waitForResponse((response) => response.url().endsWith("/water-profiles")
    && response.request().method() === "POST" && response.ok());
  await page.locator("#saveWaterProfile").click();
  const saved = await (await saving).json();
  await page.locator("#useMeasuredRo").uncheck();
  await page.locator("#roAnalysisPanel").waitFor({ state: "hidden" });
  await page.locator("#waterProfileSelect").selectOption(saved.filename);
  await page.locator("#loadWaterProfile").click();
  await calcium.waitFor();
  assert.equal(await page.locator("#useMeasuredRo").isChecked(), true);
  assert.equal(await calcium.inputValue(), "20");
  assert.equal(await magnesium.inputValue(), "0");
  assert.equal(await page.locator("#osmosisPercent").inputValue(), "25");

  await calcium.fill("35");
  await page.locator('[data-ro-water-key="K"]').fill("Trace");
  await page.locator('[data-shell-view="solver"]').click();
  const target = page.locator('#solverTargetsTable input[data-target-key="Ca"]');
  const originalTarget = await target.inputValue();
  await target.fill("120");
  await page.locator("#solverMode details.solver-advanced-config").evaluate((details) => { details.open = true; });
  const autoApply = await page.locator("#solverAutoApply").isChecked();
  await page.locator("#solverAutoApply").uncheck();
  const solveSetup = async () => {
    const pending = page.waitForResponse((response) => response.url().endsWith("/solve") && response.ok());
    await page.locator("#solveBtn").click();
    const response = await pending;
    return { request: response.request().postDataJSON(), result: await response.json() };
  };
  const before = await solveSetup();
  assert.ok(before.result.fertilizers.length > 0);
  const balance = before.result.nutrient_diagnostics.contribution_balance;
  assert.equal(balance.water_sources.ro.input_evidence.Mg.status, "explicit_zero");
  assert.equal(balance.water_sources.ro.input_evidence.K.status, "trace");
  assert.equal(balance.water_sources.ro.verified_contribution_mg_per_l.K, null);
  assert.ok(balance.elements.Ca.fertilizer_contribution_mg_per_l > 0);

  await page.locator("#includeSolverSetup").check();
  await page.locator("#profileName").fill("Frozen RO Solver setup");
  const savingSetup = page.waitForResponse((response) => response.url().endsWith("/nutrient-solutions")
    && response.request().method() === "POST" && response.ok());
  await page.locator("#saveProfile").click();
  const savedSetupResponse = await savingSetup;
  const savedSetup = await savedSetupResponse.json();
  assert.deepEqual(savedSetupResponse.request().postDataJSON().ro_mg_per_l, { Ca: 35, Mg: 0, K: "Trace" });
  await target.fill("180");
  await page.locator('[data-shell-view="water"]').click();
  await calcium.fill("40");
  await page.locator('[data-ro-water-key="K"]').fill("0");
  await page.locator('[data-shell-view="solver"]').click();
  await page.locator("#profileSelect").selectOption(savedSetup.filename);
  await page.locator("#loadProfile").click();
  await page.waitForFunction(() => document.querySelector('[data-ro-water-key="Ca"]').value === "35");
  const after = await solveSetup();
  assert.deepEqual(after.request, before.request);
  assert.deepEqual(after.result, before.result);
  await target.fill(originalTarget);
  await page.locator("#solverAutoApply").setChecked(autoApply);
  await page.locator("#includeSolverSetup").uncheck();
  await page.locator('[data-shell-view="water"]').click();
  assert.equal(await calcium.inputValue(), "35");

  await page.locator("#resetWaterProfile").click();
  await page.locator("#roAnalysisPanel").waitFor({ state: "hidden" });
  await calculationReady(page);
}

async function assertSolverNutrientLimits(page) {
  await page.locator('[data-shell-view="water"]').click();
  await page.locator('[data-water-key="B"]').fill("1");
  await page.locator('[data-shell-view="solver"]').click();
  await page.locator('[data-target-key="Ca"]').fill("100");
  await page.locator("#solverNutrientLimits summary").click();
  const maximum = page.locator('[data-nutrient-limit-element="B"][data-nutrient-limit-side="maximum"]');
  await maximum.fill("۰");
  await page.locator("#solverInventory summary").click();
  await page.locator("#solverInventoryEnabled").check();
  for (const [id, value] of [["Solid", "۱"], ["Liquid", "۰"], ["Volume", "۰"], ["Water", "۰٫١"]]) {
    await page.locator(`#solverInventory${id}`).fill(value);
  }
  await page.locator("#solverEconomics summary").click();
  await page.locator("#solverEconomicsEnabled").check();
  const allowed = await page.locator("#solverAllowedFertilizers input:checked").evaluateAll((fields) =>
    fields.map((field) => field.value));
  assert.ok(allowed.length > 0);
  for (const name of allowed) {
    await page.locator(`[data-price-for=${JSON.stringify(name)}]`).fill("۵۰");
    await page.locator(`[data-stock-for=${JSON.stringify(name)}]`).fill("۰٫۰۰۱");
  }
  const chemistry = page.locator("#solverSolutionChemistry");
  await chemistry.locator("summary").click();
  await chemistry.locator("[data-chemistry-enabled]").check();
  for (const [key, value] of [
    ["temperature_c", "۲۵"], ["solvent_kg_per_l", "۱"], ["inorganic_carbon_mmol_per_l", "۰"],
    ["measured_final_ph", "۶٫۵"],
  ]) {
    await chemistry.locator(`[data-chemistry-key="${key}"]`).fill(value);
  }
  const solved = page.waitForResponse((response) => response.url().endsWith("/solve")
    && response.ok() && response.request().postDataJSON().nutrient_bounds_mg_per_l?.B?.maximum === 0);
  await page.locator("#solveBtn").click();
  const received = await solved;
  const submitted = received.request().postDataJSON().fertilizer_prices_per_kg;
  assert.deepEqual(submitted, Object.fromEntries(allowed.map((name) => [name, 50])));
  assert.deepEqual(received.request().postDataJSON().fertilizer_stock_kg,
    Object.fromEntries(allowed.map((name) => [name, 0.001])));
  assert.deepEqual(received.request().postDataJSON().solution_chemistry, {
    phase_scope: "selected", allocate_solids: false, temperature_c: 25, solvent_kg_per_l: 1,
    inorganic_carbon_mmol_per_l: 0, measured_final_ph: 6.5,
  });
  const response = await received.json();
  assert.ok(response.nutrient_diagnostics.solution_chemistry.status);
  await chemistry.locator("[data-chemistry-output]").waitFor();
  const { economics, contribution_balance: balance } = response.nutrient_diagnostics;
  const mass = Object.values(balance.material_sources).reduce((sum, item) => sum + item.product_mass_g, 0);
  assert.ok(Math.abs(economics.total_cost - mass * 0.05) < 1e-10);
  assert.ok(Object.values(balance.material_sources).every((item) => item.product_mass_g <= 1 + 1e-10));
  await page.locator("#solverEconomicsResult").waitFor();
  assert.match(await page.locator("#solverEconomicsResult").textContent(), /Cost per m³/);
  const { feasibility, inventory_uncertainty: uncertainty } = response.nutrient_diagnostics;
  assert.ok(Math.abs(uncertainty.elements.B.lower_mg_per_l - 0.9) < 1e-10);
  assert.ok(Math.abs(uncertainty.elements.B.upper_mg_per_l - 1.1) < 1e-10);
  await page.locator('#solverInventoryBounds [data-inventory-element="B"]').waitFor();
  assert.equal(await page.locator("#applySolverToCalculator").isDisabled(), true);
  // Persist the complete advanced input through the real profile API and restore it
  // after deliberately replacing the live form values. Compare actual solve evidence.
  const baselineRequest = received.request().postDataJSON();
  await page.locator("#includeSolverSetup").check();
  await page.locator("#profileName").fill("Advanced solver roundtrip");
  const savePending = page.waitForResponse(item => item.url().endsWith("/nutrient-solutions")
    && item.request().method() === "POST" && item.ok());
  await page.locator("#saveProfile").click();
  const saved = await (await savePending).json();
  await maximum.fill("2");
  await chemistry.locator('[data-chemistry-key="measured_final_ph"]').fill("7");
  await page.locator("#solverInventoryEnabled").uncheck();
  await page.locator("#solverEconomicsEnabled").uncheck();
  await page.locator(`[data-stock-for=${JSON.stringify(allowed[0])}]`).fill("1");
  await page.locator("#profileSelect").selectOption(saved.filename);
  assert.equal(await page.locator("#includeSolverSetup").isChecked(), true);
  const loadedPending = page.waitForResponse(item =>
    new URL(item.url()).pathname === "/nutrient-solutions/" + encodeURIComponent(saved.filename));
  await page.locator("#loadProfile").click();
  const loaded = await loadedPending;
  assert.equal(loaded.ok(), true, await loaded.text());
  const setup = await loaded.json();
  for (const field of ["nutrient_bounds_mg_per_l", "inventory_uncertainty", "fertilizer_prices_per_kg",
    "fertilizer_stock_kg", "solution_chemistry"]) {
    assert.deepEqual(setup[field], baselineRequest[field], field);
  }
  try {
    await page.waitForFunction(() => document.querySelector('#solverSolutionChemistry [data-chemistry-key="measured_final_ph"]').value === "6.5"
      && document.querySelector("#solverEconomicsEnabled").checked
      && document.querySelector("#solverInventoryEnabled").checked);
  } catch (error) {
    console.error("Advanced restore UI", await page.evaluate(() => ({
      ph: document.querySelector('#solverSolutionChemistry [data-chemistry-key="measured_final_ph"]').value,
      economics: document.querySelector("#solverEconomicsEnabled").checked,
      inventory: document.querySelector("#solverInventoryEnabled").checked,
      includeSetup: document.querySelector("#includeSolverSetup").checked,
    })));
    throw error;
  }
  const restoredSolve = page.waitForResponse(item => item.url().endsWith("/solve") && item.ok());
  await page.locator("#solveBtn").click();
  const restored = await restoredSolve;
  assert.deepEqual(restored.request().postDataJSON(), baselineRequest);
  assert.deepEqual(await restored.json(), response);
  await page.locator("#includeSolverSetup").uncheck();

  await chemistry.locator("[data-chemistry-enabled]").uncheck();
  await chemistry.locator("summary").click();
  await page.locator("#solverInventoryEnabled").uncheck();
  await page.locator("#solverInventoryResult").waitFor({ state: "hidden" });
  await page.locator("#solverInventory summary").click();
  assert.equal(feasibility.constraint_checks.B.status, "outside");
  assert.equal(feasibility.application_status, "draft_only");
  await page.locator("#solverEconomicsEnabled").uncheck();
  for (const name of allowed) {
    await page.locator(`[data-stock-for=${JSON.stringify(name)}]`).fill("");
  }
  await page.locator("#solverEconomics summary").click();
  await maximum.fill("");
  await page.locator('[data-target-key="Ca"]').fill("");
  await page.locator("#solverNutrientLimits summary").click();
  await page.locator('[data-shell-view="water"]').click();
  await page.locator("#resetWaterProfile").click();
  await calculationReady(page);
}

async function assertWaterPhosphorus(page) {
  const masses = await (await page.request.get("/molar-masses")).json();
  const cases = [
    { P: 5 },
    { PO4: 5 * masses.PO4 / masses.P },
    { P: 5, PO4: 5 * masses.PO4 / masses.P },
    { P2O5: 5 * masses.P2O5 / (2 * masses.P) },
  ];
  for (const [index, mgPerL] of cases.entries()) {
    const saved = await page.request.post("/water-profiles", {
      data: { name: `Phosphorus ${index}`, mg_per_l: mgPerL, osmosis_percent: 25 },
    });
    assert.equal(saved.ok(), true, await saved.text());
  }
  // The next navigation is intentional. Wait for the preceding form's
  // queued preference writes before replacing the browser document.
  await page.evaluate(async () => {
    const api = await import("/app/api.js");
    await api.persistPreferences({});
  });
  await page.reload();
  await page.locator('#apiStatus[data-state="ready"]').waitFor();
  await page.locator('[data-shell-view="water"]').click();
  const assertLoaded = async (name) => {
    await page.locator("#waterProfileSelect").selectOption({ label: name });
    const calculated = page.waitForResponse((response) => response.url().endsWith("/calculate")
      && response.request().postDataJSON().water_mg_l.P > 0);
    await page.locator("#loadWaterProfile").click();
    const response = await calculated;
    const request = response.request().postDataJSON();
    assert.ok(Math.abs(request.water_mg_l.P - 5) < 1e-10);
    assert.equal(Object.prototype.hasOwnProperty.call(request.water_mg_l, "PO4"), false);
    assert.ok(Math.abs((await response.json()).water_elements_mg_per_l.P - 3.75) < 1e-10);
    await calculationReady(page);
  };
  for (const index of cases.keys()) {
    await assertLoaded(`Phosphorus ${index}`);
    const name = `Phosphorus roundtrip ${index}`;
    await page.locator("#waterProfileName").fill(name);
    await page.locator("#saveWaterProfile").click();
    await page.locator("#waterProfileSelect option").filter({ hasText: name }).waitFor({ state: "attached" });
    await assertLoaded(name);
  }
  await page.locator("#waterProfileSelect").selectOption("default.yml");
  await page.locator("#loadWaterProfile").click();
  await calculationReady(page);
}

async function assertDeclaredAdjusterRole(page) {
  await page.locator('[data-shell-view="solver"]').click();
  await page.locator("#solverOverrides").evaluate((details) => { details.open = true; });
  const row = page.locator("#solverFixedTable tbody tr").first();
  const role = row.locator("button[data-ph-adjuster]");
  const name = await role.getAttribute("data-ph-adjuster");
  await row.locator("input").fill("2");
  await role.click();
  assert.equal(await role.getAttribute("aria-pressed"), "true");
  const pending = page.waitForResponse((response) => response.url().endsWith("/solve"));
  await page.locator("#solveBtn").click();
  const response = await pending;
  assert.equal(response.status(), 200);
  assert.deepEqual(response.request().postDataJSON().ph_adjuster_names, [name]);
  const result = await response.json();
  assert.equal(result.nutrient_diagnostics.contribution_balance.material_sources[name].role, "ph_adjuster");
  await row.locator("input").fill("0");
  assert.equal(await role.isDisabled(), true);
  assert.equal(await role.getAttribute("aria-pressed"), "false");
}

async function assertSolverInvalidation(page) {
  await page.locator('[data-shell-view="solver"]').click();
  await page.locator("#solverMode details.solver-advanced-config").evaluate((details) => { details.open = true; });
  await page.locator("#solverAutoApply").uncheck();
  await page.locator("#solverTargetsTable tbody input").first().fill("155");
  const targetInputs = page.locator("#solverTargetsTable tbody input");
  await targetInputs.nth(1).fill("0");
  await targetInputs.nth(2).fill("");
  await targetInputs.nth(3).fill("");
  await page.locator("#solveBtn").click();
  await page.locator("#copySolverResults:not([disabled])").waitFor();
  // Missing/ambiguous water cannot silently be passed into production actions.
  // The specific invalid case is exercised through the real API below.
  await page.locator("#solverTargetScaleUp").click();
  for (const id of ["copySolverResults", "saveSolverAsRecipe", "applySolverToCalculatorInline", "makeSolverStocks"]) {
    assert.equal(await page.locator(`#${id}`).isDisabled(), true, id);
  }
  let release;
  const held = new Promise((resolve) => { release = resolve; });
  const handler = async (route) => {
    const response = await route.fetch();
    const targets = route.request().postDataJSON().targets;
    assert.equal(targets.N_NH4, 0);
    assert.equal(Object.prototype.hasOwnProperty.call(targets, "N_NO3"), false);
    assert.equal(Object.prototype.hasOwnProperty.call(targets, "N_UREA"), false);
    await held;
    await route.fulfill({ response });
  };
  await page.route("**/solve", handler);
  const requested = page.waitForRequest("**/solve");
  await page.locator("#solveBtn").click();
  await requested;
  await page.locator("#solverTargetScaleDown").click();
  const response = page.waitForResponse((item) => item.url().endsWith("/solve"));
  release();
  await (await response).finished();
  await page.waitForTimeout(100);
  assert.equal(await page.locator("#copySolverResults").isDisabled(), true);
  assert.equal(await page.locator("#solverTargetsResultsTable tbody tr").count(), 0);
  await page.unroute("**/solve", handler);
  await page.locator("#solveBtn").click();
  await page.locator("#copySolverResults:not([disabled])").waitFor();
  await page.locator('[data-shell-view="water"]').click();
  await page.locator('[data-water-key="NH4"]').fill("Trace");
  await page.locator('[data-shell-view="solver"]').click();
  const responseDraft = page.waitForResponse(response => response.url().endsWith("/solve"));
  await page.locator("#solveBtn").click();
  const draft = await (await responseDraft).json();
  assert.equal(draft.nutrient_diagnostics.feasibility.application_status, "draft_only");
  await page.locator("#copySolverResults:not([disabled])").waitFor();
  for (const id of ["saveSolverAsRecipe", "applySolverToCalculatorInline", "makeSolverStocks"]) {
    assert.equal(await page.locator(`#${id}`).isDisabled(), true, id);
  }
  await page.locator('[data-shell-view="water"]').click();
  await page.locator('[data-water-key="NH4"]').fill("0");
}

async function assertInvalidSolverTarget(page) {
  await page.locator('[data-shell-view="solver"]').click();
  const target = page.locator('#solverTargetsTable input[data-target-key="N_total"]');
  await target.fill("-1");
  assert.equal(await target.getAttribute("aria-invalid"), "true");
  await target.blur();
  assert.equal(await target.inputValue(), "-1");
  assert.equal(await page.locator("#makeSolverStocks").isDisabled(), true);
  await target.fill("۱۵۵");
  assert.equal(await target.getAttribute("aria-invalid"), "false");
  await target.blur();
  assert.equal(await target.inputValue(), "155");
}

async function assertManualAdvisoryReport(page) {
  await page.locator('[data-shell-view="water"]').click();
  const calcium = page.locator('[data-water-key="Ca"]');
  const previousWater = await calcium.inputValue();
  await calcium.fill("10");
  await page.locator('[data-shell-view="solver"]').click();

  const nitrogen = page.locator('#solverTargetsTable input[data-target-key="N_total"]');
  const ammonium = page.locator('#solverTargetsTable input[data-target-key="N_NH4"]');
  const target = page.locator('#solverTargetsTable input[data-target-key="Ca"]');
  const previousTargets = await Promise.all([nitrogen.inputValue(), ammonium.inputValue(), target.inputValue()]);
  await nitrogen.fill("");
  await ammonium.fill("");
  await target.fill("100");

  const limits = page.locator("#solverNutrientLimits");
  await limits.evaluate((details) => { details.open = true; });
  const maximum = limits.locator('[data-nutrient-limit-element="Ca"][data-nutrient-limit-side="maximum"]');
  await maximum.fill("60");
  const response = page.waitForResponse((item) => item.url().endsWith("/solve") && item.ok());
  await page.locator("#solveBtn").click();
  const http = await response;
  assert.notEqual(http.request().postDataJSON().advisory_nutrient_bounds, true);
  const diagnosis = (await http.json()).nutrient_diagnostics;
  assert.ok(Math.abs(diagnosis.elements.Ca.final_mg_per_l - 60) < 0.001);
  assert.equal(await page.locator("#solverStrictReport").isChecked(), true);
  await page.getByRole("button", { name: "Copy diagnostic report" }).waitFor();
  await page.locator("#solverStrictReport").uncheck();
  assert.equal(diagnosis.manual_nutrient_limits.can_export_with_warning, true, JSON.stringify(diagnosis.feasibility));
  assert.equal(diagnosis.feasibility.application_status, "draft_only");
  await page.getByRole("button", { name: "Copy manual prescription with warnings" }).waitFor();
  await page.context().grantPermissions(["clipboard-read", "clipboard-write"]);
  await page.evaluate(() => globalThis.navigator.clipboard.writeText(""));
  await page.locator("#copySolverResults").click();
  await page.locator("#copySolverResultsStatus", { hasText: "Copied" }).waitFor();
  const report = await page.evaluate(() => globalThis.navigator.clipboard.readText());
  assert.match(report, /Manual prescription:/);
  assert.match(report, /Ca: target 100, calculated 60, signed deviation -40/);
  await page.locator("#solverStrictReport").check();
  await page.getByRole("button", { name: "Copy diagnostic report" }).waitFor();
  assert.equal(await page.locator("#applySolverToCalculatorInline").isDisabled(), true);
  assert.equal(await page.locator("#makeSolverStocks").isDisabled(), true);

  await maximum.fill("");
  await limits.evaluate((details) => { details.open = false; });
  await nitrogen.fill(previousTargets[0]);
  await ammonium.fill(previousTargets[1]);
  await target.fill(previousTargets[2]);
  await page.locator('[data-shell-view="water"]').click();
  await calcium.fill(previousWater);
}

async function assertProfileLoadIdentity(page, getPreferences) {
  const waterSaved = await page.request.post("/water-profiles", {
    data: { name: "Delayed water", mg_per_l: { Ca: 43 } },
  });
  assert.equal(waterSaved.ok(), true, await waterSaved.text());
  const waterFile = (await waterSaved.json()).filename;
  const recipeFiles = [];
  for (const [index, label] of ["A", "B"].entries()) {
    const saved = await page.request.post("/recipes", { data: {
      name: `Delayed recipe ${label}`,
      liters: (index + 1) * 11,
      water_profile: index === 0 ? waterFile : "default",
      fertilizers: [{ name: selectedFertilizer, grams: index + 1 }],
      fertilizers_allowed: index === 0 ? [selectedFertilizer] : [],
    } });
    assert.equal(saved.ok(), true, await saved.text());
    recipeFiles.push((await saved.json()).filename);
  }
  await page.reload();
  await page.locator('#apiStatus[data-state="ready"]').waitFor();
  await calculationReady(page);
  const origin = new URL(page.url()).origin;
  const withDelayedResponse = async (path, start, changeSelection) => {
    let markRequested;
    let release;
    const requested = new Promise((resolve) => { markRequested = resolve; });
    const held = new Promise((resolve) => { release = resolve; });
    const url = `${origin}${path}`;
    const handler = async (route) => {
      const response = await route.fetch();
      markRequested();
      await held;
      await route.fulfill({ response });
    };
    await page.route(url, handler);
    await start();
    await requested;
    await changeSelection();
    const received = page.waitForResponse(url);
    release();
    await (await received).finished();
    await page.evaluate(() => new Promise((resolve) => {
      globalThis.requestAnimationFrame(() => globalThis.requestAnimationFrame(resolve));
    }));
    await page.unroute(url, handler);
  };
  const beforeLiters = await page.locator("#configLiters").inputValue();
  const beforeName = await page.locator("#profileName").inputValue();
  const startRecipe = async () => {
    await page.locator("#profileSelect").selectOption(recipeFiles[0]);
    await page.locator("#loadProfile").click();
  };
  for (const path of [`/recipes/${recipeFiles[0]}`, `/water-profiles/${waterFile}`]) {
    await withDelayedResponse(path, startRecipe, () => page.locator("#profileSelect").selectOption(recipeFiles[1]));
    assert.equal(await page.locator("#configLiters").inputValue(), beforeLiters);
    assert.equal(await page.locator("#profileName").inputValue(), beforeName);
    assert.equal(await page.evaluate((key) => globalThis.localStorage.getItem(key),
      `last_fertilizers_allowed::${recipeFiles[0]}`), null);
  }
  await withDelayedResponse(`/recipes/${recipeFiles[0]}`, startRecipe, async () => {
    await page.locator("#profileSelect").selectOption(recipeFiles[1]);
    await page.locator("#profileSelect").selectOption(recipeFiles[0]);
  });
  assert.equal(await page.locator("#configLiters").inputValue(), beforeLiters);
  assert.equal(await page.locator("#profileName").inputValue(), beforeName);
  await page.locator('[data-shell-view="solver"]').click();
  await page.locator("#includeSolverSetup").check();
  const solutions = [];
  for (const [index, label] of ["A", "B"].entries()) {
    const saved = await page.request.post("/nutrient-solutions", { data: {
      name: `Delayed legacy target ${label}`,
      targets_mg_per_l: { N_total: 100 + index },
      water_profile: "default",
    } });
    assert.equal(saved.ok(), true, await saved.text());
    solutions.push((await saved.json()).filename);
  }
  await page.reload();
  await page.locator('#apiStatus[data-state="ready"]').waitFor();
  await page.locator('[data-shell-view="solver"]').click();
  await page.locator("#includeSolverSetup").check();
  const [first, second] = solutions;
  const beforeTarget = await page.locator("#solverTargetsTable tbody input").first().inputValue();
  const beforeSolutionName = await page.locator("#profileName").inputValue();
  const startSolution = async () => {
    await page.locator("#profileSelect").selectOption(first);
    await page.locator("#loadProfile").click();
  };
  for (const path of [`/nutrient-solutions/${first}`, "/water-profiles/default"]) {
    await withDelayedResponse(path, startSolution, () => page.locator("#profileSelect").selectOption(second));
    assert.equal(await page.locator("#solverTargetsTable tbody input").first().inputValue(), beforeTarget);
    assert.equal(await page.locator("#profileName").inputValue(), beforeSolutionName);
  }
  await withDelayedResponse("/water-profiles/default", startSolution,
    () => page.locator("#includeSolverSetup").uncheck());
  assert.equal(await page.locator("#solverTargetsTable tbody input").first().inputValue(), beforeTarget);
  assert.equal(await page.locator("#profileName").inputValue(), beforeSolutionName);
  await page.locator('[data-shell-view="water"]').click();
  const beforeCalcium = await page.locator('[data-water-key="Ca"]').inputValue();
  const beforePreference = getPreferences().last_water_profile;
  await withDelayedResponse(`/water-profiles/${waterFile}`, async () => {
    await page.locator("#waterProfileSelect").selectOption(waterFile);
    await page.locator("#loadWaterProfile").click();
  }, () => page.locator("#waterProfileSelect").selectOption("default.yml"));
  assert.equal(await page.locator('[data-water-key="Ca"]').inputValue(), beforeCalcium);
  assert.equal(getPreferences().last_water_profile, beforePreference);
  const waterSelect = page.locator("#waterProfileSelect");
  await withDelayedResponse("/water-profiles/default", () => page.locator("#resetWaterProfile").click(),
    () => waterSelect.selectOption(waterFile));
  assert.equal(await waterSelect.inputValue(), waterFile);
  assert.equal(await page.locator('[data-water-key="Ca"]').inputValue(), beforeCalcium);
  assert.equal(getPreferences().last_water_profile, beforePreference);
  await page.locator('[data-shell-view="fertilizers"]').click();
  for (const [index, filename] of recipeFiles.entries()) {
    await page.locator("#profileSelect").selectOption(filename);
    await page.locator("#loadProfile").click();
    await page.waitForFunction((liters) => Number(document.querySelector("#configLiters").value) === liters,
      (index + 1) * 11);
    assert.equal(await page.locator("#profileName").inputValue(), `Delayed recipe ${index === 0 ? "A" : "B"}`);
    assert.deepEqual(await page.evaluate((key) => JSON.parse(globalThis.localStorage.getItem(key)),
      `last_fertilizers_allowed::${filename}`), index === 0 ? [selectedFertilizer] : []);
  }
  await calculationReady(page);
}

async function assertHistoryDialogRequests(page) {
  const entries = ["A", "B", "C", "D"].map((id, index) => ({
    id,
    fingerprint: id === "B" ? "" : `fingerprint-${id}`,
    created_at: "2026-01-01T00:00:00Z",
    liters: (index + 1) * 10,
    targets_mg_per_l: { N_total: 101 + index },
  }));
  const pending = new Map();
  for (const id of ["A", "C", "D"]) {
    let markRequested;
    let release;
    const requested = new Promise((resolve) => { markRequested = resolve; });
    const response = new Promise((resolve) => { release = resolve; });
    pending.set(id, { requested, response, markRequested, release });
  }
  const origin = new URL(page.url()).origin;
  await page.route(`${origin}/solver-history`, (route) => route.fulfill({ json: { entries, limit: 1000 } }));
  await page.route(`${origin}/solver-history/*`, async (route) => {
    const id = new URL(route.request().url()).pathname.split("/").at(-1);
    const held = pending.get(id);
    if (held) {
      held.markRequested();
      await held.response;
    }
    if (id === "C") {
      await route.fulfill({ status: 500, json: { detail: "obsolete history failure" } });
      return;
    }
    const entry = entries.find((item) => item.id === id);
    await route.fulfill({ json: {
      id,
      fingerprint: entry.fingerprint,
      setup: {
        liters: entry.liters,
        targets: entry.targets_mg_per_l,
        fertilizers_allowed: [selectedFertilizer],
        water_profile: { mg_per_l: {} },
      },
      result: { targets_mg_per_l: entry.targets_mg_per_l },
    } });
  });
  await page.mouse.move(0, 0);
  await page.reload();
  await page.locator('#apiStatus[data-state="ready"]').waitFor();
  const open = (id) => page.locator(`[data-history-id="${id}"]`).click();
  const close = () => page.locator("#solverHistoryDialog form button").click();
  const settle = async (id) => {
    const received = page.waitForResponse(`${origin}/solver-history/${id}`);
    pending.get(id).release();
    await (await received).finished();
    await page.evaluate(() => new Promise((resolve) => {
      globalThis.requestAnimationFrame(() => globalThis.requestAnimationFrame(resolve));
    }));
  };
  await open("A");
  await pending.get("A").requested;
  await close();
  await open("B");
  await page.locator("#restoreSolverHistoryEntry:not([disabled])").waitFor();
  const expected = await page.locator("#solverHistoryDialogOutput").innerText();
  await settle("A");
  assert.equal(await page.locator("#solverHistoryDialogOutput").innerText(), expected);
  await page.context().grantPermissions(["clipboard-read", "clipboard-write"]);
  await page.locator("#copySolverHistoryEntry").click();
  await page.locator("#solverHistoryDialogStatus:not(:empty)").waitFor();
  const copied = await page.evaluate(() => globalThis.navigator.clipboard.readText());
  assert.equal(copied.replaceAll("\r\n", "\n"), expected);
  await page.locator("#restoreSolverHistoryEntry").click();
  assert.equal(Number(await page.locator("#configLiters").inputValue()), 20);
  assert.equal(Number(await page.locator("#solverTargetsTable tbody input").first().inputValue()), 102);
  for (const id of ["C", "D"]) {
    await open(id);
    await pending.get(id).requested;
    await close();
    await settle(id);
    assert.equal(await page.locator("#solverHistoryDialog").evaluate((dialog) => dialog.open), false);
    assert.equal(await page.locator("#copySolverHistoryEntry").isDisabled(), true);
    assert.equal(await page.locator("#restoreSolverHistoryEntry").isDisabled(), true);
  }
  await page.locator("#solverHistoryDialog").evaluate((dialog) => {
    Object.defineProperty(dialog, "showModal", { value: undefined, configurable: true });
    Object.defineProperty(dialog, "open", { value: undefined, configurable: true });
  });
  await open("B");
  await page.locator("#restoreSolverHistoryEntry:not([disabled])").waitFor();
  assert.equal(await page.locator("#solverHistoryDialogOutput").innerText(), expected);
  await close();
  await page.locator("#solverHistoryDialog").evaluate((dialog) => {
    delete dialog.showModal;
    delete dialog.open;
  });
  await assertHistoryComparisonRequests(page, { origin, open, close });
  await page.unroute(`${origin}/solver-history`);
  await page.unroute(`${origin}/solver-history/*`);
}

async function assertIgnoredObjectives(page, setConfig) {
  setConfig({ solver_model: "mass_nnls", ignored_elements: ["Cu"] });
  await page.reload();
  await page.locator('#apiStatus[data-state="ready"]').waitFor();
  for (const model of ["mass_nnls", "nnls_tuning", "hierarchical"]) {
    await page.locator('[data-shell-view="solver"]').click();
    await page.locator("#solverMode details.solver-advanced-config").evaluate((details) => { details.open = true; });
    await page.locator("#solverAutoApply").uncheck();
    await page.locator("#solverTargetsTable tbody input").first().fill("100");
    await page.locator("#solverTargetsTable tbody tr").filter({ hasText: /^Cu/ }).locator("input").fill("1");
    const persisted = page.waitForResponse((response) => response.url().endsWith("/preferences")
      && response.request().method() === "PUT");
    await page.locator("#solverConfigModel").selectOption(model);
    assert.deepEqual((await (await persisted).json()).solver_config.ignored_elements, ["Cu"]);
    const solved = page.waitForResponse((response) => response.url().endsWith("/solve"));
    await page.locator("#solveBtn").click();
    const response = await solved;
    const config = response.request().postDataJSON().solver_config;
    assert.deepEqual(config.ignored_elements, ["Cu"]);
    assert.equal(Object.hasOwn(config.target_priorities, "Cu"), false);
    assert.equal((await response.json()).objective_elements.includes("Cu"), false);
    await page.locator("#includeSolverSetup").check();
    await page.locator("#profileName").fill(`Ignored objectives ${model}`);
    const saved = page.waitForResponse((item) => item.url().endsWith("/nutrient-solutions")
      && item.request().method() === "POST");
    await page.locator("#saveProfile").click();
    assert.deepEqual((await saved).request().postDataJSON().solver_config.ignored_elements, ["Cu"]);
    await page.locator("#profileSelect option").filter({ hasText: `Ignored objectives ${model}` })
      .waitFor({ state: "attached" });
    await page.reload();
    await page.locator('#apiStatus[data-state="ready"]').waitFor();
  }
  await page.locator('[data-shell-view="solver"]').click();
  const copper = page.locator("#solverTargetsTable tbody tr").filter({ hasText: /^Cu/ });
  await copper.locator("input").fill("1");
  const persisted = page.waitForResponse((response) => response.url().endsWith("/preferences")
    && response.request().method() === "PUT");
  await copper.locator("select").first().selectOption("3");
  const config = (await (await persisted).json()).solver_config;
  assert.deepEqual(config.ignored_elements, []);
  assert.deepEqual(config.target_priorities.Cu, { under: 3, over: 0 });
  await page.locator("#solverMode details.solver-advanced-config").evaluate((details) => { details.open = true; });
  const reset = page.waitForResponse((response) => response.url().endsWith("/preferences")
    && response.request().method() === "PUT");
  await page.locator("#solverConfigResetDefaults").click();
  assert.deepEqual((await (await reset).json()).solver_config, {});
  await page.locator("#includeSolverSetup").check();
  await page.locator("#profileSelect").selectOption({ label: "Ignored objectives mass_nnls" });
  await page.locator("#loadProfile").click();
  await page.waitForFunction(() => document.querySelector("#solverConfigModel").value === "mass_nnls");
  const solved = page.waitForResponse((response) => response.url().endsWith("/solve"));
  await page.locator("#solveBtn").click();
  const response = await solved;
  assert.deepEqual(response.request().postDataJSON().solver_config.ignored_elements, ["Cu"]);
  assert.equal((await response.json()).objective_elements.includes("Cu"), false);
}

async function assertPreferenceFailures(page, dialogs, failWrites) {
  await page.locator(".rail-settings").evaluate((details) => { details.open = true; });
  failWrites(true);
  const limit = page.locator("#solverHistoryLimit");
  await limit.fill("25");
  await limit.press("Tab");
  await page.waitForFunction(() => document.querySelector("#solverHistoryLimit").value === "1000"
    && !document.querySelector("#solverHistoryLimit").disabled);
  assert.equal(await page.locator("#solverHistorySettingsStatus").innerText(), "");
  assert.equal(dialogs.pop(), "disk unavailable");
  const themeFailure = page.waitForEvent("dialog");
  await page.locator("#themeSelect").selectOption("soil");
  await themeFailure;
  assert.equal(await page.locator("body").getAttribute("data-theme"), "soil");
  assert.equal(dialogs.pop(), "disk unavailable");
  failWrites(false);
  await limit.fill("25");
  await limit.press("Tab");
  await page.locator("#solverHistorySettingsStatus:not(:empty)").waitFor();
  assert.equal(await limit.inputValue(), "25");
  await page.locator('[data-shell-view="fertilizers"]').click();
  await page.locator("#profileSelect").selectOption({ index: 1 });
  const favorite = page.locator("#favoriteProfile");
  const previous = await favorite.getAttribute("aria-pressed");
  failWrites(true);
  await favorite.click();
  await page.waitForFunction((value) => {
    const button = document.querySelector("#favoriteProfile");
    return !button.disabled && button.getAttribute("aria-pressed") === value;
  }, previous);
  assert.equal(dialogs.pop(), "disk unavailable");
  failWrites(false);
  await favorite.click();
  await page.waitForFunction((value) => {
    const button = document.querySelector("#favoriteProfile");
    return !button.disabled && button.getAttribute("aria-pressed") !== value;
  }, previous);
}

(async () => {
  assert.ok(executablePath, "Chrome or Chromium is required; set HORTICALC_BROWSER_PATH");
  const browser = await chromium.launch({ headless: true, executablePath });
  try {
    const baseURL = process.env.HORTICALC_TEST_URL || "http://127.0.0.1:8765";
    const page = await browser.newPage({ baseURL, viewport: { width: 1280, height: 900 } });
    const errors = [];
    const dialogs = [];
    let preferences = {};
    let failPreferences = false;
    let phase = "startup";
    let phaseStarted = Date.now();
    function enterPhase(next) {
      console.log(`[state-smoke] ${phase} completed in ${Date.now() - phaseStarted} ms; starting ${next}`);
      phase = next;
      phaseStarted = Date.now();
    }
    page.on("requestfailed", (request) => {
      console.error(`[${phase}] requestfailed ${request.method()} ${request.url()}: ${request.failure()?.errorText}`);
    });
    page.on("console", (message) => {
      if (message.text().startsWith("[state-smoke alert]")) console.error(`[${phase}] ${message.text()}`);
    });
    await page.addInitScript(() => {
      const originalAlert = globalThis.alert;
      globalThis.alert = function (message) {
        console.warn("[state-smoke alert]", message, new Error().stack);
        return originalAlert.call(globalThis, message);
      };
    });
    page.on("pageerror", (error) => errors.push(error.message));
    page.on("dialog", async (dialog) => { dialogs.push(dialog.message()); await dialog.dismiss(); });
    await page.addInitScript(({ key, fertilizer }) => {
      if (globalThis.localStorage.getItem(key) === null) {
        globalThis.localStorage.setItem(key, JSON.stringify([fertilizer, "Removed fertilizer"]));
      }
    }, { key: allowedStorageKey, fertilizer: selectedFertilizer });
    await page.route(`${new URL(baseURL).origin}/preferences`, async (route) => {
      if (route.request().method() === "PUT") {
        if (failPreferences) {
          await route.fulfill({ status: 500, json: { detail: "disk unavailable" } });
          return;
        }
        preferences = { ...preferences, ...route.request().postDataJSON() };
      }
      await route.fulfill({ json: preferences });
    });
    await page.goto(baseURL);
    await page.locator('#apiStatus[data-state="ready"]').waitFor();
    enterPhase("assertSolverSelection");
    await assertSolverSelection(page);
    enterPhase("assertCatalogPruning");
    await assertCatalogPruning(page);
    enterPhase("assertTraceScaling");
    await assertTraceScaling(page);
    enterPhase("assertInvalidCalculatorDose");
    await assertInvalidCalculatorDose(page);
    enterPhase("assertWaterEditing");
    await assertWaterEditing(page, dialogs);
    enterPhase("assertMeasuredRoWater");
    await assertMeasuredRoWater(page);
    enterPhase("assertSolverNutrientLimits");
    await assertSolverNutrientLimits(page);
    enterPhase("assertWaterPhosphorus");
    await assertWaterPhosphorus(page);
    enterPhase("assertSolverInvalidation");
    await assertSolverInvalidation(page);
    enterPhase("assertInvalidSolverTarget");
    await assertInvalidSolverTarget(page);
    enterPhase("assertManualAdvisoryReport");
    await assertManualAdvisoryReport(page);
    enterPhase("assertDeclaredAdjusterRole");
    await assertDeclaredAdjusterRole(page);
    enterPhase("assertPreferenceFailures");
    await assertPreferenceFailures(page, dialogs, (value) => { failPreferences = value; });
    enterPhase("assertIgnoredObjectives");
    await assertIgnoredObjectives(page, (config) => { preferences.solver_config = config; });
    enterPhase("assertHistoryDialogRequests");
    await assertHistoryDialogRequests(page);
    enterPhase("assertHistoryListRequests");
    await assertHistoryListRequests(page);
    enterPhase("assertProfileLoadIdentity");
    await assertProfileLoadIdentity(page, () => preferences);
    enterPhase("final assertions");
    assert.equal(await page.locator("#apiStatus").getAttribute("data-state"), "ready");
    assert.deepEqual(dialogs, []);
    assert.deepEqual(errors, []);
  } finally {
    await browser.close();
  }
})().catch((error) => { console.error(error); process.exitCode = 1; });
