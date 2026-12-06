const assert = require("node:assert/strict");
const { copyResultText } = require("./stock_copy_smoke.cjs");
const { assertStockMeasurementTemperature } = require("./stock_measurement_smoke.cjs");
const { assertWiredConnection } = require("./stock_wired_smoke.cjs");
const { assertAcidCapacityZeroForm } = require("./acid_capacity_smoke_helpers.cjs");
const { assertAuthenticatedGateway } = require("./ble_smoke.cjs");

async function assertStockWorkflow(page, assertNoPageOverflow) {
  await page.setViewportSize({ width: 1280, height: 900 });
  await page.locator(".rail-settings").evaluate((element) => { element.open = true; });
  await page.locator("#languageSelect").selectOption("en");
  await page.locator("#configVolumeUnit").selectOption("liter");
  await page.locator("#configSolidDoseUnit").selectOption("gram");
  await page.locator("#profileSelect").selectOption("athena_us_label_bloom_10l_01.yml");
  await page.locator("#loadProfile").click();
  await page.waitForFunction(() => document.querySelector("#profileName").value.includes("Athena US Label Bloom"));
  const athenaCalculation = page.waitForResponse((response) => response.url().endsWith("/calculate"));
  await page.locator("#calculateBtn").click();
  assert.equal((await athenaCalculation).status(), 200);
  await page.locator("#copyCalculatorResults:not([disabled])").waitFor();
  const athenaPlan = page.waitForResponse((response) =>
    response.url().endsWith("/stock-solutions/plan") && response.request().method() === "POST"
  );
  await page.locator("[data-shell-view='stocks']").click();
  assert.equal((await athenaPlan).status(), 200);
  await page.locator('#stockIngredients select[data-material="Athena Bloom A (US label)"]').waitFor();
  await page.locator("#stockDeliveryMode").selectOption("multi");
  await page.locator("#stockTankCount").selectOption("12");
  assert.equal(await page.locator("#stockDetails").evaluate((details) => details.open), true);
  assert.equal(await page.locator("#stockTankCount").inputValue(), "12");
  assert.deepEqual(await page.locator("#stockTankCount option").evaluateAll((options) =>
    options.map((option) => Number(option.value))), Array.from({ length: 11 }, (_, i) => i + 2));
  const micronutrientRole = page.locator('select[data-tank="L"][data-field="role"]');
  const roleSummary = page.locator("#stockTankSettings details").filter({ has: micronutrientRole }).locator("summary");
  await roleSummary.waitFor({ state: "visible" });
  await roleSummary.click();
  await micronutrientRole.selectOption("micronutrient");
  const expanded = page.waitForResponse((response) =>
    response.url().endsWith("/stock-solutions/plan") && Object.keys(response.request().postDataJSON().settings.tanks).length === 12
  );
  await page.locator("#suggestStocks").click();
  const expandedResponse = await expanded;
  assert.equal(expandedResponse.status(), 200);
  const expandedSettings = (await expandedResponse.json()).settings;
  assert.deepEqual(Object.keys(expandedSettings.tanks), "ABCDEFGHIJKL".split(""));
  assert.ok(Object.values(expandedSettings.tanks).every((tank) => tank.liters === 1000));
  assert.equal(expandedSettings.tanks.L.role, "micronutrient");
  assert.ok(!Object.values(expandedSettings.assignments).includes("L"));
  await page.locator("#stockIndependent").check();
  await page.locator('input[data-tank="L"][data-field="liters"]').fill("750");
  await page.locator('input[data-tank="L"][data-field="factor"]').fill("160");
  const industrialSave = page.waitForResponse((response) =>
    response.url().endsWith("/stock-solutions/plan") && response.request().postDataJSON().settings.tanks.L?.factor === 160
  );
  await page.locator("#updateStocks").click();
  assert.equal((await industrialSave).status(), 200);
  await page.waitForFunction(() => {
    const stock = JSON.parse(globalThis.localStorage.getItem("last_solution_calculated") || "{}").stock_solution;
    return stock?.tanks?.L?.liters === 750 && stock.tanks.L.factor === 160 && stock.tanks.L.role === "micronutrient";
  });
  await page.reload({ waitUntil: "domcontentloaded" });
  await page.locator("#copyCalculatorResults:not([disabled])").waitFor();
  await page.locator(".rail-settings").evaluate((element) => { element.open = true; });
  const industrialRestore = page.waitForResponse((response) => response.url().endsWith("/stock-solutions/plan"));
  await page.locator("[data-shell-view='stocks']").click();
  const restoredIndustrial = await industrialRestore;
  assert.equal(restoredIndustrial.status(), 200);
  const restoredSettings = (await restoredIndustrial.json()).settings;
  assert.equal(restoredSettings.mode, "multi");
  assert.equal(Object.keys(restoredSettings.tanks).length, 12);
  assert.equal(restoredSettings.tanks.A.liters, 1000);
  assert.equal(restoredSettings.tanks.L.liters, 750);
  assert.equal(restoredSettings.tanks.L.factor, 160);
  assert.equal(restoredSettings.tanks.L.role, "micronutrient");
  await page.locator('input[data-tank="L"][data-field="liters"]').waitFor({ state: "visible" });
  assert.equal(await page.locator("#stockTankCount").inputValue(), "12");
  assert.equal(await page.locator('input[data-tank="L"][data-field="liters"]').inputValue(), "750");
  assert.equal(await page.locator('input[data-tank="L"][data-field="factor"]').inputValue(), "160");
  await assertStockMeasurementTemperature(page);
  await page.locator("#stockDeliveryMode").selectOption("legacy");
  await page.locator("#closeStocks").click();
  await page.locator("#profileSelect").selectOption("reference_calcinit_epso_top_1g_per_l_each.yml");
  await page.locator("#loadProfile").click();
  await page.waitForFunction(() => {
    const names = Array.from(document.querySelectorAll("#fertilizerSelectTable .searchable-combobox-input")).map((input) => input.value);
    return names.join("|") === "Yara Tera CALCINIT|K+S EPSO Top Bittersalz 16-39";
  });
  await page.locator("#copyCalculatorResults:not([disabled])").waitFor();
  await page.locator('#summaryViewToggle button[data-summary-view="ion"]').click();
  const nitrogenToggle = page.locator('#ionSummaryTable button[data-ion-n-toggle]');
  if (await nitrogenToggle.getAttribute("aria-expanded") === "true") await nitrogenToggle.click();
  const ratios = await page.locator("#ionRatioList .ion-ratio-pill").evaluateAll((items) =>
    items.map((item) => [...item.children].map((element) => element.textContent.trim()))
  );
  const calciumMagnesium = await page.locator("#caMgRatio").innerText();
  const collapsedCopy = await copyResultText(page, "#copyCalculatorResults");
  assert.match(collapsedCopy, /^NO3-N\s+144$/m);
  assert.match(collapsedCopy, /^NH4-N\s+11$/m);
  assert.match(collapsedCopy, /^UREA-N\s+0$/m);
  const ratioSection = collapsedCopy.slice(collapsedCopy.lastIndexOf("Ion ratios (mg/L)"));
  for (const [label, value] of [["Ca:Mg", calciumMagnesium], ...ratios]) {
    assert.ok(ratioSection.split("\n").some((line) => line.startsWith(label) && line.endsWith(value)), `${label}: ${value}\n${ratioSection}`);
  }
  await page.locator('#ionSummaryTable button[data-ion-n-toggle]').click();
  assert.equal(await copyResultText(page, "#copyCalculatorResults"), collapsedCopy);
  const frameTop = await page.locator(".app-shell").evaluate((frame) => frame.getBoundingClientRect().top);
  await page.locator("[data-shell-view='stocks']").click();
  await page.locator("#stockIngredients tbody tr").first().waitFor();
  assert.equal(await page.locator(".app-shell").evaluate((frame) => frame.getBoundingClientRect().top), frameTop);
  assert.equal(await page.locator('[data-shell-view="stocks"]').getAttribute("aria-current"), "page");
  assert.equal(await page.locator('[data-shell-view="fertilizers"]').getAttribute("aria-current"), null);
  assert.equal(await page.locator("#copyStocks").isDisabled(), true);
  await page.locator("#suggestStocks").click();
  await page.waitForFunction(() => !document.querySelector("#copyStocks").disabled);
  assert.equal(await page.locator("#stockTankCards .stock-tank").count(), 2);
  assert.equal(await page.locator("#stockChemistrySummary").isVisible(), true);
  assert.match(await page.locator("#stockChemistrySummary").innerText(), /Recipe-linked precipitation screen/);
  assert.match(await page.locator("#stockChemistrySummary").innerText(), /no physical approval/);
  assert.match(await page.locator("#stockBatchDose").innerText(), /100 mL A \+ 100 mL B/);
  assert.match(await page.locator("#stockTankCards").innerText(), /Stock per m³ of final solution: 10 L\/m³/);
  assert.match(await page.locator("#stockTankCards").innerText(), /Stock per m³ of carrier water: 10\.2041 L\/m³/);
  assert.match(await page.locator("#stockPreparationSummary").innerText(), /Carrier water per m³ of final solution: 980 L\/m³/);
  assert.match(await page.locator("#stockPreparationSummary").innerText(), /Numerical balance confirmed \(not physical approval\)/);
  const preparationBeforeInjection = await page.locator("#stockTankCards").innerText();
  await page.locator("#stockInjectionPanel > summary").click();
  await page.locator("#stockInjectionBasis").selectOption("carrier");
  await page.locator("#stockInjectionFlow").fill("980");
  await require("./stock_measurement_smoke.cjs").assertMalformedInjectionDraft(page);
  const injectionResponse = page.waitForResponse((response) =>
    response.url().endsWith("/stock-solutions/plan") && response.request().postDataJSON().injection != null
  );
  await page.locator("#stockInjectionCalculate").click();
  const injection = await (await injectionResponse).json();
  assert.ok(Math.abs(injection.injection_plan.final_flow_l_per_h - 1000) < 1e-9);
  await page.locator("#stockInjectionResult", { hasText: "A: 10 L/h" }).waitFor();
  const copiedDraft = JSON.parse(await copyResultText(page, "#stockInjectionCopyJson"));
  assert.deepEqual(copiedDraft, injection.injection_plan.controller_draft);
  assert.equal(copiedDraft.hardware_command, false);
  assert.equal(copiedDraft.authorization, "not_authorized");
  await page.locator("#stockInjectionSave").click();
  await page.locator("#stockInjectionArchiveStatus", { hasText: "Saved locally" }).waitFor();
  await page.reload({ waitUntil: "domcontentloaded" });
  await page.locator("#copyCalculatorResults:not([disabled])").waitFor();
  await page.locator(".rail-settings").evaluate((element) => { element.open = true; });
  await page.locator("[data-shell-view='stocks']").click();
  await page.locator("#stockInjectionPanel > summary").click();
  const restoredDraft = page.waitForResponse((response) =>
    response.url().endsWith("/stock-solutions/plan") && response.request().postDataJSON().injection != null
  );
  await page.locator("#stockInjectionRestore").click();
  assert.equal((await restoredDraft).status(), 200);
  await page.locator("#stockInjectionArchiveStatus", { hasText: "revalidated" }).waitFor();
  assert.deepEqual(JSON.parse(await copyResultText(page, "#stockInjectionCopyJson")), copiedDraft);
  assert.equal(await page.locator("#stockInjectionBasis").inputValue(), "carrier");
  assert.equal(await page.locator("#stockInjectionFlow").inputValue(), "980");
  assert.equal(await page.locator("#stockTankCards").innerText(), preparationBeforeInjection);
  assert.equal(await page.locator("#copyStocks").isDisabled(), false);
  await page.locator("#stockInjectionPanel > summary").click();
  assert.equal(await page.locator("#stockIngredients tbody tr td:last-child").first().innerText(), "100 g");
  assert.equal(await page.locator("#calculatorTable").isVisible(), false);

  await page.locator("#stockFactor").fill("50");
  assert.equal(await page.locator("#copyStocks").isDisabled(), true);
  assert.equal(await page.locator("#stockOutput").isVisible(), false);
  await page.locator("#updateStocks").click();
  await page.waitForFunction(() => !document.querySelector("#copyStocks").disabled);
  assert.match(await page.locator("#stockBatchDose").innerText(), /200 mL A \+ 200 mL B/);
  if (!(await page.locator("#stockInjectionPanel").evaluate((details) => details.open))) await page.locator("#stockInjectionPanel > summary").click();
  await page.locator("#stockInjectionRestore").click();
  await page.locator("#stockInjectionResult", { hasText: "does not match" }).waitFor();
  assert.equal(await page.locator("#stockInjectionCopyJson").count(), 0);
  await assertEquipmentProfileAndCapacity(page);
  await assertWiredConnection(page);
  await assertAuthenticatedGateway(page);
  await assertIndustrialSessionPreview(page);
  // Run the same real API/runtime safety contract as the packaged platforms.
  const { exerciseSessionSafety } = await import("./p0_stock_parity.mjs");
  const runtimeApi = {
    planStocks: payload => page.evaluate(async data => (await import("/app/api.js")).planStocks(data), payload),
    validateEquipmentProfile: payload => page.evaluate(async data => (await import("/app/api.js")).validateEquipmentProfile(data), payload),
  };
  const safety = await exerciseSessionSafety(runtimeApi);
  assert.equal(safety.trace_latched, true);
  assert.equal(safety.recipe_preserved, true);
  await page.locator("#stockInjectionPanel > summary").click();

  await page.locator('#stockIngredients select[data-material="K+S EPSO Top Bittersalz 16-39"]').selectOption("A");
  await page.locator("#updateStocks").click();
  await page.locator('#stockFindings [data-severity="review"]').waitFor();
  const copied = await copyResultText(page, "#copyStocks");
  await page.locator("#stockStatus", { hasText: /copied/i }).waitFor();
  await page.evaluate(() => { const print = globalThis.print; globalThis.print = () => { globalThis.print = print; }; });
  await page.locator("#printStocks:not([disabled])").click();
  const printed = page.locator("#stockPrintableSheet");
  assert.equal(await printed.textContent(), copied);
  assert.equal(await printed.isVisible(), false);
  await page.emulateMedia({ media: "print" });
  assert.equal(await printed.isVisible(), true);
  assert.equal(await page.locator("#stockSolutionPanel").isVisible(), false);
  await page.emulateMedia({ media: "screen" });
  await page.evaluate(() => globalThis.dispatchEvent(new globalThis.Event("afterprint")));
  assert.equal(await printed.count(), 0);
  assert.match(copied, /Calcium and sulfate come from different products/);
  assert.match(copied, /1000\/|FINAL|final/);
  assert.ok(copied.split("\n").includes("Science in Hydroponics: https://scienceinhydroponics.com/2017/09/five-things-you-should-know-when-mixing-your-own-hydroponic-liquid-nutrients.html"));
  assert.doesNotMatch(copied, /Water contribution|No modeled nutrient difference/);
  const originalAssignment = await page.locator('#stockIngredients select[data-material="K+S EPSO Top Bittersalz 16-39"]').inputValue();
  const originalSnapshot = await page.evaluate(() => globalThis.localStorage.getItem("last_solution_calculated"));
  const previewResponse = page.waitForResponse((response) =>
    response.url().endsWith("/stock-solutions/plan") && response.request().postDataJSON().preview_separation === true
  );
  await page.locator("#previewStockSeparation").click();
  assert.equal((await previewResponse).status(), 200);
  await page.locator("#rejectStockSeparation").click();
  assert.equal(await page.locator('#stockIngredients select[data-material="K+S EPSO Top Bittersalz 16-39"]').inputValue(), originalAssignment);
  assert.equal(await page.evaluate(() => globalThis.localStorage.getItem("last_solution_calculated")), originalSnapshot);
  await page.reload({ waitUntil: "domcontentloaded" });
  await page.locator("#copyCalculatorResults:not([disabled])").waitFor();
  await page.locator(".rail-settings").evaluate((element) => { element.open = true; });
  const restartedResponse = page.waitForResponse((response) => response.url().endsWith("/stock-solutions/plan"));
  await page.locator('[data-shell-view="stocks"]').click();
  assert.equal((await restartedResponse).status(), 200);
  await page.locator("#previewStockSeparation").waitFor();
  assert.equal(await page.locator('#stockIngredients select[data-material="K+S EPSO Top Bittersalz 16-39"]').inputValue(), originalAssignment);
  const restartedSnapshot = await page.evaluate(() => globalThis.localStorage.getItem("last_solution_calculated"));
  for (const key of ["liters", "fertilizers", "targets", "stock_solution", "water_profile", "water_mg_l", "osmosis_percent"]) {
    assert.deepEqual(JSON.parse(restartedSnapshot)[key], JSON.parse(originalSnapshot)[key], key);
  }
  const disabledResponse = page.waitForResponse((response) =>
    response.url().endsWith("/stock-solutions/plan") && response.request().postDataJSON().assess_chemistry === false
  );
  await page.locator("#stockChemistryEnabled").uncheck();
  const disabledPlan = await disabledResponse;
  assert.equal(disabledPlan.status(), 200);
  assert.equal(disabledPlan.request().postDataJSON().settings.chemistry_screen_enabled, false);
  assert.equal((await disabledPlan.json()).settings.chemistry_screen_enabled, false);
  await page.locator("#stockChemistrySummary").waitFor({ state: "hidden" });
  await page.locator("#stockChemistryEnabled").check();
  await page.locator("#stockChemistrySummary").waitFor({ state: "visible" });
  await require("./explicit_mixing_smoke.cjs").assertExplicitMixingControls(page);

  await page.locator("#addStockC").click();
  await page.locator('#stockIngredients select[data-material="K+S EPSO Top Bittersalz 16-39"]').selectOption("C");
  await page.locator("#updateStocks").click();
  await page.waitForFunction(() => !document.querySelector("#copyStocks").disabled);
  assert.match(await page.locator("#stockTankCards").innerText(), /C ·/);

  let savedRecipe;
  const collectionHandler = async (route) => {
    if (route.request().method() === "POST") {
      savedRecipe = route.request().postDataJSON();
      await route.fulfill({ json: { status: "ok", filename: "Browser_stock_plan.yml" } });
    } else {
      const response = await route.fetch();
      const recipes = await response.json();
      await route.fulfill({ response, json: [...recipes, { name: "Browser stock plan", filename: "Browser_stock_plan.yml" }] });
    }
  };
  await page.route("**/recipes", collectionHandler);
  await page.route("**/recipes/Browser_stock_plan.yml", (route) => route.fulfill({ json: savedRecipe }));
  await page.locator("#profileName").fill("Browser stock plan");
  await page.locator("#saveProfile").click();
  await page.locator('#profileSelect option[value="Browser_stock_plan.yml"]').waitFor({ state: "attached" });
  assert.equal(savedRecipe.stock_solution.tanks.A.factor, 50);
  assert.equal(savedRecipe.stock_solution.assignments["K+S EPSO Top Bittersalz 16-39"], "C");
  assert.equal(savedRecipe.stock_solution.source_water.osmosis_percent, 100);
  // A legacy saved recipe has no top-level water analysis. Its stock snapshot is authoritative.
  assert.equal(savedRecipe.osmosis_percent, 100);
  assert.ok(savedRecipe.water_mg_l != null);
  delete savedRecipe.water_mg_l;
  delete savedRecipe.ro_mg_per_l;
  delete savedRecipe.osmosis_percent;
  savedRecipe.stock_solution.source_water = { mg_per_l: { Ca: 80 }, osmosis_percent: 0 };
  await page.locator("#stockFactor").fill("75");
  await page.locator("#profileSelect").selectOption("Browser_stock_plan.yml");
  await page.locator("#loadProfile").click();
  await page.locator("#stockSolutionPanel").waitFor({ state: "hidden" });
  await page.locator("#copyCalculatorResults:not([disabled])").waitFor();
  const restoredPlan = page.waitForResponse((response) => response.url().endsWith("/stock-solutions/plan"));
  await page.locator("[data-shell-view='stocks']").click();
  const mineralPlan = await (await restoredPlan).json();
  await page.locator("#stockIngredients tbody tr").first().waitFor();
  if (await page.locator("#copyStocks").isDisabled()) await page.locator("#suggestStocks").click();
  await page.waitForFunction(() => !document.querySelector("#copyStocks").disabled);
  assert.equal(await page.locator("#stockFactor").inputValue(), "50");
  assert.ok(Math.abs(mineralPlan.final_solution.water_elements_mg_per_l.Ca - 76.8) < 0.000001);
  assert.equal(await page.locator("#stockSidebarLabel").innerText(), "Expected diluted result");
  assert.equal(await page.locator("#stockOutput table").count(), 0);
  assert.doesNotMatch(await page.locator("#stockOutput").innerText(), /Water contribution/);
  const mineralSheet = await copyResultText(page, "#copyStocks");
  assert.match(mineralSheet, /200 mL A \+ 200 mL C/);
  assert.doesNotMatch(mineralSheet, /Water contribution|Recipe \(mg\/L\)|After stock dosing|Difference \(mg\/L\)/);
  await page.locator('#stockIngredients select[data-material="K+S EPSO Top Bittersalz 16-39"]').selectOption("");
  await page.locator("#updateStocks").click();
  await page.locator("#stockStatus", { hasText: "Assign every ingredient" }).waitFor();
  assert.equal(await page.locator("#stockSidebarLabel").innerText(), "");
  assert.equal(await page.locator("#copyStocks").isDisabled(), true);
  await page.locator('#stockIngredients select[data-material="K+S EPSO Top Bittersalz 16-39"]').selectOption("C");
  await page.locator("#updateStocks").click();
  await page.waitForFunction(() => !document.querySelector("#copyStocks").disabled);
  assert.equal(await page.locator("#stockSidebarLabel").innerText(), "Expected diluted result");
  // Current recipes preserve explicit water even if an old attachment conflicts.
  // Retain the same mass-balance assertion for both supported storage formats.
  savedRecipe.water_mg_l = { Ca: 80 };
  savedRecipe.ro_mg_per_l = { Ca: 0 };
  savedRecipe.osmosis_percent = 0;
  savedRecipe.stock_solution.source_water = { mg_per_l: { Ca: 120 }, osmosis_percent: 0 };
  await page.locator("#loadProfile").click();
  await page.locator("#stockSolutionPanel").waitFor({ state: "hidden" });
  await page.locator("#copyCalculatorResults:not([disabled])").waitFor();
  const explicitWaterPlan = page.waitForResponse((response) => response.url().endsWith("/stock-solutions/plan"));
  await page.locator("[data-shell-view='stocks']").click();
  const explicitWaterResponse = await explicitWaterPlan;
  assert.equal(explicitWaterResponse.status(), 200);
  const explicitWaterResult = await explicitWaterResponse.json();
  assert.ok(Math.abs(explicitWaterResult.final_solution.water_elements_mg_per_l.Ca - 76.8) < 0.000001);
  await page.waitForFunction(() => !document.querySelector("#copyStocks").disabled);
  await page.unroute("**/recipes", collectionHandler);
  await page.unroute("**/recipes/Browser_stock_plan.yml");

  for (const [locale, title] of [["de", "Stammlösungen"], ["nl", "Stockoplossingen"], ["es", "Soluciones madre"], ["zh", "母液"], ["en", "Stock solutions"]]) {
    await page.locator('[data-shell-view="water"]').click();
    await page.locator("#languageSelect").selectOption(locale);
    await page.locator('[data-shell-view="stocks"]').click();
    assert.equal(await page.locator("#stockTitle").innerText(), title);
    assert.equal(await page.locator("#copyStocks").isDisabled(), false);
  }
  await page.locator("#configVolumeUnit").selectOption("us_gallon");
  assert.ok(Math.abs(Number(await page.locator("#stockVolume").inputValue()) - 0.2642) < 0.0001);
  assert.match(await page.locator("#stockTankCards").innerText(), /0.2642/);
  await page.locator("#configVolumeUnit").selectOption("liter");
  await page.locator("#stockDetails > summary").click();
  await assertStockCopyAndControls(page);
  await page.locator("#stockIndependent").check();
  await page.locator('input[data-tank="C"][data-field="factor"]').fill("200");
  await page.locator("#updateStocks").click();
  await page.waitForFunction(() => !document.querySelector("#copyStocks").disabled);
  assert.match(await page.locator("#stockBatchDose").innerText(), /200 mL A \+ 50 mL C/);

  for (const width of [1920, 1280, 960, 640]) {
    await page.setViewportSize({ width, height: 900 });
    await assertNoPageOverflow(page, `${width}px stock preparation`);
  }
  await page.setViewportSize({ width: 1280, height: 900 });
  await page.locator("#uiScaleSelect").selectOption("125");
  await assertNoPageOverflow(page, "stock preparation at 125% scale");
  await page.locator("#uiScaleSelect").selectOption("100");

  await page.evaluate(() => {
    const snapshot = JSON.parse(globalThis.localStorage.getItem("last_solution_calculated"));
    snapshot.stock_solution = { ...snapshot.stock_solution, schema_version: 1,
      preparation_water: { mg_per_l: {}, osmosis_percent: 0 }, temperature_c: 20, evidence_revision: "old" };
    globalThis.localStorage.setItem("last_solution_calculated", JSON.stringify(snapshot));
  });
  await page.reload({ waitUntil: "domcontentloaded" });
  await page.locator("#copyCalculatorResults:not([disabled])").waitFor();
  await page.locator("[data-shell-view='stocks']").click();
  await page.locator("#stockIngredients tbody tr").first().waitFor();
  if (await page.locator("#copyStocks").isDisabled()) await page.locator("#suggestStocks").click();
  await page.waitForFunction(() => !document.querySelector("#copyStocks").disabled);
  assert.equal(await page.locator('input[data-tank="C"][data-field="factor"]').inputValue(), "200");
  assert.deepEqual(await page.evaluate(() => ({
    current: JSON.parse(globalThis.localStorage.getItem("last_solution_calculated")).stock_solution.schema_version,
    backup: JSON.parse(globalThis.localStorage.getItem("last_solution_calculated_stock_backup")).stock_solution.schema_version,
  })), { current: 2, backup: 1 });
  await page.locator("#closeStocks").click();
  await assertStockReviewAndScaling(page);
  await page.locator("#profileSelect").selectOption("reference_calcinit_1g_per_l.yml");
  const resetCalculation = page.waitForResponse((response) => response.url().endsWith("/calculate") && response.request().postDataJSON().liters === 10);
  await page.locator("#loadProfile").click();
  await resetCalculation;
  await page.waitForFunction(() => document.querySelectorAll("#fertilizerSelectTable .searchable-combobox-input").length === 1);
  await page.locator("#copyCalculatorResults:not([disabled])").waitFor();
  await page.locator("[data-shell-view='stocks']").click();
  await page.locator("#stockIngredients tbody tr").first().waitFor();
  if (await page.locator("#copyStocks").isDisabled()) await page.locator("#suggestStocks").click();
  await page.waitForFunction(() => !document.querySelector("#copyStocks").disabled);
  assert.equal(await page.locator("#stockFactor").inputValue(), "100");
  assert.equal(await page.locator("#stockIngredients tbody tr").count(), 1);
  await page.locator("#stockDeliveryMode").selectOption("ab");
  const material = "Yara Tera CALCINIT";
  await page.locator('#stockIngredients select[data-material="Yara Tera CALCINIT"]').selectOption("A");
  const preparedToggle = page.locator('input[data-tank="A"][data-field="prepared"]');
  await page.locator("#stockTankSettings details").filter({ has: preparedToggle }).locator("summary").click();
  await preparedToggle.check();
  await page.locator("#stockPreparedActual-A").fill("0.9");
  await page.locator("#stockPreparedAvailable-A").fill("0.8");
  await page.locator(`[id="stockPrepared-A-${material}"]`).fill("100");
  const preparedResponse = page.waitForResponse((response) =>
    response.url().endsWith("/stock-solutions/plan") && response.request().postDataJSON().settings.tanks.A.prepared != null
  );
  await page.locator("#updateStocks").click();
  const preparedPlan = await preparedResponse;
  assert.equal(preparedPlan.status(), 200);
  const preparedData = await preparedPlan.json();
  assert.equal(preparedData.tanks[0].actual_liters, 0.9);
  assert.equal(preparedData.tanks[0].available_liters, 0.8);
  assert.equal(preparedData.tanks[0].dose_l_per_final_m3, 10);
  await page.waitForFunction(() => {
    const stock = JSON.parse(globalThis.localStorage.getItem("last_solution_calculated") || "{}").stock_solution;
    return stock?.tanks?.A?.prepared?.actual_liters === 0.9 && stock.tanks.A.prepared.available_liters === 0.8;
  });
  await page.reload({ waitUntil: "domcontentloaded" });
  await page.locator("#copyCalculatorResults:not([disabled])").waitFor();
  await page.locator(".rail-settings").evaluate((element) => { element.open = true; });
  const preparedRestore = page.waitForResponse((response) => response.url().endsWith("/stock-solutions/plan"));
  await page.locator("[data-shell-view='stocks']").click();
  const restoredPrepared = await preparedRestore;
  assert.equal(restoredPrepared.status(), 200);
  const restoredPreparedData = await restoredPrepared.json();
  assert.deepEqual(restoredPreparedData.settings.tanks.A.prepared, preparedData.settings.tanks.A.prepared);
  assert.deepEqual(restoredPreparedData.settings.material_fingerprints, preparedData.settings.material_fingerprints);
  await page.locator("#stockPreparedActual-A").waitFor({ state: "visible" });
  assert.equal(await page.locator("#stockPreparedActual-A").inputValue(), "0.9");
  assert.equal(await page.locator("#stockPreparedAvailable-A").inputValue(), "0.8");
  assert.equal(await page.locator(`[id="stockPrepared-A-${material}"]`).inputValue(), "100");
  await assertPreparedAcidReceipt(page);
  await page.locator("#closeStocks").click();

  await page.evaluate(() => {
    const snapshot = JSON.parse(globalThis.localStorage.getItem("last_solution_calculated"));
    snapshot.fertilizers = [];
    snapshot.stock_solution = null;
    globalThis.localStorage.setItem("last_solution_calculated", JSON.stringify(snapshot));
  });
  await page.reload({ waitUntil: "domcontentloaded" });
  await page.locator("#copyCalculatorResults:not([disabled])").waitFor();
  await page.locator(".rail-settings").evaluate((element) => { element.open = true; });
  await page.locator("#languageSelect").selectOption("en");
  await page.locator('[data-shell-view="stocks"]').click();
  await page.locator("#stockStatus", { hasText: "Calculate the current recipe first." }).waitFor();
  assert.equal(await page.locator("#stockOutput").isVisible(), false);
  assert.equal(await page.locator("#copyStocks").isDisabled(), true);
  await page.locator("#closeStocks").click();
  assert.equal(await page.locator('[data-shell-view="fertilizers"]').getAttribute("aria-current"), "page");
  assert.equal(await page.locator("#calculatorTable").isVisible(), true);
}

async function assertPreparedAcidReceipt(page) {
  const section = page.locator('fieldset').filter({ has: page.locator('[data-acid-field="target_ph"]') });
  await section.locator("select").first().selectOption("HNO3");
  await section.locator('[data-acid-water-field="measured_ph"]').fill("7.5");
  await section.locator('[data-acid-water-field="alkalinity_mg_l_as_caco3"]').fill("120");
  await section.locator('[data-acid-field="concentration_wt_percent"]').fill("38");
  await section.locator('[data-acid-field="density_g_ml"]').fill("1.2335");
  await section.locator('[data-acid-field="target_ph"]').fill("7.5");
  const pending = page.waitForResponse(response => response.url().endsWith("/stock-solutions/plan"));
  await page.locator("#updateStocks").click();
  const response = await pending;
  assert.equal(response.status(), 200);
  const receipt = (await response.json()).delivery.acid_receipt;
  assert.equal(receipt.status, "received");
  assert.equal(receipt.independent_dose_liters, 0);
  assert.equal(receipt.hardware_command, false);
  await page.locator("#stockAcidReceipt").waitFor();
  assert.equal(await page.locator('[data-acid-receipt-field="independent_dose_liters"]').inputValue(), "0");
  const confirm = page.waitForResponse(response => response.url().endsWith("/stock-solutions/plan")
    && response.request().postDataJSON().acid_receipt_fingerprint === receipt.fingerprint);
  await page.locator("#stockConfirmAcidReceipt").click();
  const confirmed = await confirm;
  assert.equal(confirmed.status(), 200);
  assert.equal((await confirmed.json()).delivery.confirmed_acid_receipt_fingerprint, receipt.fingerprint);
  await page.locator("#stockAcidReceipt [role=status]", { hasText: "Confirmed" }).waitFor();
  await assertAcidCapacityZeroForm(page);
  await section.locator('[data-acid-field="target_ph"]').fill("7.4");
  assert.equal(await page.locator("#stockAcidReceipt").isVisible(), false);
  const changed = page.waitForResponse(response => response.url().endsWith("/stock-solutions/plan"));
  await page.locator("#updateStocks").click();
  const changedResponse = await changed;
  assert.equal(changedResponse.status(), 200);
  const newReceipt = (await changedResponse.json()).delivery.acid_receipt;
  assert.notEqual(newReceipt.fingerprint, receipt.fingerprint);
  assert.equal(newReceipt.status, "blocked");
  await page.locator("#stockConfirmAcidReceipt:disabled").waitFor();
}

async function assertStockReviewAndScaling(page) {
  await page.locator(".rail-settings").evaluate((element) => { element.open = true; });
  await page.locator("#languageSelect").selectOption("en");
  const material = "Yara Tera CALCINIT";
  const oldFingerprint = "0".repeat(64);
  const recipeHandler = async (route) => {
    const response = await route.fetch();
    const recipe = await response.json();
    await route.fulfill({ response, json: { ...recipe, stock_solution: {
      schema_version: 2, tanks: { C: { liters: 1, factor: 100 } }, assignments: { [material]: "C" },
      source_water: { mg_per_l: {}, osmosis_percent: 100 }, material_fingerprints: { [material]: oldFingerprint },
    } } });
  };
  const recipeUrl = "**/recipes/reference_calcinit_1g_per_l.yml";
  await page.route(recipeUrl, recipeHandler);
  await page.locator("#profileSelect").selectOption("reference_calcinit_1g_per_l.yml");
  await page.locator("#loadProfile").click();
  await page.waitForFunction(() => document.querySelectorAll("#fertilizerSelectTable .searchable-combobox-input").length === 1);
  await page.locator("#copyCalculatorResults:not([disabled])").waitFor();
  await page.locator("[data-shell-view='stocks']").click();
  await page.locator("#stockFindings button", { hasText: "Assignment reviewed" }).waitFor();
  assert.equal(await page.locator("#copyStocks").isDisabled(), true);
  assert.equal(await page.locator("#addStockC").isDisabled(), true);
  await page.locator("#addStockC").evaluate((button) => button.click());
  assert.deepEqual(await page.evaluate(() => Object.keys(JSON.parse(globalThis.localStorage.getItem("last_solution_calculated")).stock_solution.tanks)), ["C"]);
  const repeated = page.waitForResponse((response) => response.url().endsWith("/stock-solutions/plan"));
  await page.locator("#updateStocks").click();
  const repeatedPlan = await (await repeated).json();
  assert.equal(repeatedPlan.settings.material_fingerprints[material], oldFingerprint);
  assert.equal(repeatedPlan.exportable, false);
  const reviewResponse = page.waitForResponse((response) =>
    response.url().endsWith("/stock-solutions/plan") &&
    response.request().postDataJSON().settings.material_fingerprints[material] !== oldFingerprint);
  await page.locator("#stockFindings button", { hasText: "Assignment reviewed" }).click();
  const reviewedResponse = await reviewResponse;
  assert.equal(reviewedResponse.status(), 200);
  const reviewedPlan = await reviewedResponse.json();
  const reviewedFingerprint = reviewedPlan.settings.material_fingerprints[material];
  assert.match(reviewedFingerprint, /^[a-f0-9]{64}$/);
  assert.notEqual(reviewedFingerprint, oldFingerprint);
  assert.equal(reviewedPlan.exportable, true);
  await page.waitForFunction(() => !document.querySelector("#copyStocks").disabled);
  assert.equal(await page.locator("#stockFindings button").count(), 0);
  // Snapshot writes are serialized and await the catalogue conversion API.
  // Wait for the actual persisted fingerprint, not just the rendered plan.
  await page.waitForFunction(({ name, fingerprint }) => {
    const saved = JSON.parse(globalThis.localStorage.getItem("last_solution_calculated"));
    return saved?.stock_solution?.material_fingerprints?.[name] === fingerprint;
  }, { name: material, fingerprint: reviewedFingerprint });

  const scaled = page.waitForResponse((response) => response.url().endsWith("/stock-solutions/plan") && response.request().postDataJSON().recipe.liters === 20);
  await page.locator("#configLiters").fill("20");
  const scaledPlan = await (await scaled).json();
  await page.waitForFunction(() => !document.querySelector("#copyStocks").disabled);
  assert.equal(scaledPlan.ingredients[0].recipe_amount, 20);
  assert.equal(scaledPlan.ingredients[0].stock_amount, 100);
  assert.equal(await page.locator("#stockVolume").inputValue(), "1");
  assert.match(await page.locator("#stockBatchDose").innerText(), /200 mL C/);

  let release;
  const releaseResponse = new Promise((resolve) => { release = resolve; });
  const delayedPlan = async (route) => {
    if (route.request().postDataJSON().recipe.liters !== 40) return route.continue();
    const response = await route.fetch();
    await releaseResponse;
    await route.fulfill({ response });
  };
  await page.route("**/stock-solutions/plan", delayedPlan);
  const delayedRequest = page.waitForRequest((request) => request.url().endsWith("/stock-solutions/plan") && request.postDataJSON().recipe.liters === 40, { timeout: 5000 });
  await page.locator("#configLiters").fill("40");
  await delayedRequest;
  const returned = page.waitForResponse((response) => response.url().endsWith("/stock-solutions/plan") && response.request().postDataJSON().recipe.liters === 20);
  await page.locator("#configLiters").fill("20");
  await returned;
  await page.waitForFunction(() => !document.querySelector("#copyStocks").disabled);
  const outdated = page.waitForResponse((response) => response.url().endsWith("/stock-solutions/plan") && response.request().postDataJSON().recipe.liters === 40);
  release();
  await (await outdated).finished();
  await page.evaluate(() => new Promise((resolve) => globalThis.requestAnimationFrame(resolve)));
  assert.match(await page.locator("#stockContext").innerText(), /20 L/);
  assert.match(await page.locator("#stockBatchDose").innerText(), /200 mL C/);
  await page.unroute("**/stock-solutions/plan", delayedPlan);

  await page.locator("#configLiters").fill("200");
  await page.locator("#stockStatus", { hasText: "Export blocked" }).waitFor();
  assert.equal(await page.locator("#copyStocks").isDisabled(), true);
  assert.match(await page.locator("#stockFindings").innerText(), /less stock/);
  await page.locator("#stockVolume").fill("2");
  await page.locator("#updateStocks").click();
  await page.waitForFunction(() => !document.querySelector("#copyStocks").disabled);
  assert.match(await page.locator("#stockBatchDose").innerText(), /2000 mL C/);
  assert.match(await copyResultText(page, "#copyStocks"), /2000 mL C.*200 L FINAL/);
  await page.locator("#closeStocks").click();
  await page.unroute(recipeUrl, recipeHandler);
}

async function assertStockCopyAndControls(page) {
  assert.equal(await page.locator("#stockWater, #stockTemperature, #stockSources, #stockReferences").count(), 0);
  const readingUrls = [
    "https://scienceinhydroponics.com/2017/09/five-things-you-should-know-when-mixing-your-own-hydroponic-liquid-nutrients.html",
    "https://www.frontiersin.org/journals/agronomy/articles/10.3389/fagro.2026.1823187/full",
  ];
  const readingHandler = (route) => route.fulfill({ contentType: "text/html", body: "<p>Reading source</p>" });
  for (const url of readingUrls) await page.context().route(url, readingHandler);
  const opened = [];
  const capture = (tab) => opened.push(tab);
  page.context().on("page", capture);
  const openedBoth = page.waitForEvent("popup", { predicate: () => opened.length === 2, timeout: 5000 });
  await page.locator("#stockReading").click();
  await openedBoth;
  assert.equal(opened.length, 2);
  await Promise.all(opened.map((tab) => tab.waitForLoadState()));
  assert.deepEqual(opened.map((tab) => tab.url()).sort(), [...readingUrls].sort());
  for (const tab of opened) {
    assert.equal(await tab.evaluate(() => globalThis.opener), null);
    await tab.close();
  }
  page.context().off("page", capture);
  for (const url of readingUrls) await page.context().unroute(url, readingHandler);
  await page.locator("#stockFactor").fill("0");
  await page.locator("#updateStocks").click();
  assert.match(await page.locator("#stockStatus").innerText(), /positive stock volumes/);
  assert.equal(await page.locator("#copyStocks").isDisabled(), true);
  await page.locator("#stockFactor").fill("50");
  await page.locator("#updateStocks").click();
  await page.waitForFunction(() => !document.querySelector("#copyStocks").disabled);
  const copied = await page.locator("#stockSolutionPanel").evaluate((panel) => {
    panel.focus();
    const selection = globalThis.getSelection();
    const range = document.createRange();
    range.selectNodeContents(panel);
    selection.removeAllRanges();
    selection.addRange(range);
    const data = new globalThis.DataTransfer();
    document.dispatchEvent(new globalThis.ClipboardEvent("copy", { clipboardData: data, cancelable: true }));
    selection.removeAllRanges();
    return { types: [...data.types], text: data.getData("text/plain") };
  });
  assert.deepEqual(copied.types, ["text/plain"]);
  assert.match(copied.text, /Stock solutions/);
  assert.doesNotMatch(copied.text, /Choose…AB|Saved preparation-water analysis/);


}

async function assertSolverStockHandoff(page) {
  const response = page.waitForResponse((response) => response.url().endsWith("/stock-solutions/plan"));
  await page.locator("#makeSolverStocks").click();
  const result = await (await response).json();
  assert.ok(result.ingredients.length > 0);
  await page.locator("#stockSolutionPanel").waitFor({ state: "visible" });
  assert.equal(await page.locator("#calculatorTable").isVisible(), false);
  await page.locator("#closeStocks").click();
  await page.locator('[data-shell-view="water"]').click();
  await page.locator("#osmosisPercent").fill("99");
  assert.equal(await page.locator("#makeSolverStocks").isDisabled(), true);
  await page.locator('[data-shell-view="solver"]').click();
}

module.exports = { assertStockWorkflow, assertSolverStockHandoff };

async function assertEquipmentProfileAndCapacity(page) {
  const point = { min_flow_l_per_h: 5, max_flow_l_per_h: 100, calibrated_pressure_bar: 2 };
  const profile = { profile_id: "greenhouse-a", revision: 1, name: "Greenhouse A", transport: "manual",
    pumps: { A: point, B: point }, simultaneous_max_flow_l_per_h: 30,
    flowmeters: { main: { raw_unit: "mA", raw_low: 4, raw_high: 20, flow_low_m3_h: 0, flow_high_m3_h: 10 } } };
  await page.locator("#stockInjectionPanel > details").filter({ has: page.locator("#stockEquipmentProfileJson") }).locator(":scope > summary").click();
  await page.locator("#stockEquipmentProfileJson").fill(JSON.stringify(profile));
  await page.locator("#stockEquipmentProfileSave").click();
  await page.locator("#stockEquipmentProfileStatus", { hasText: "validated and saved" }).waitFor();
  assert.equal(await page.locator("#stockEquipmentProfile").inputValue(), profile.profile_id);
  const initialProfile = JSON.parse(await page.locator("#stockEquipmentProfileJson").inputValue());
  await page.locator("#stockFlowmeterConversion > summary").click();
  await page.locator("#stockFlowmeterChannel").selectOption("main");
  await page.locator("#stockFlowmeterRaw").fill("۱۲");
  const conversion = page.waitForResponse(response => response.url().endsWith("/stock-solutions/flowmeter/convert"));
  await page.locator("#stockFlowmeterConvert").click();
  const converted = await conversion;
  assert.equal(converted.status(), 200);
  const calibrated = await converted.json();
  assert.equal(calibrated.flow_m3_h, 5);
  assert.equal(calibrated.live_measurement, false);
  assert.equal(calibrated.counter_volume_m3, null);
  await page.locator("#stockFlowmeterResult", { hasText: "5 m³/h" }).waitFor();
  await page.locator("#stockFlowmeterRaw").fill("21");
  const outside = page.waitForResponse(response => response.url().endsWith("/stock-solutions/flowmeter/convert"));
  await page.locator("#stockFlowmeterConvert").click();
  assert.equal((await outside).status(), 400);
  await page.locator("#stockFlowmeterResult", { hasText: "outside the declared calibration range" }).waitFor();
  await page.locator("#stockFlowmeterConversion > summary").click();
  assert.equal(await page.locator("#stockInjectionSharedMax").inputValue(), "30");
  for (const channel of ["A", "B"]) {
    assert.equal(await page.locator(`#stockInjection-${channel}-min_flow_l_per_h`).inputValue(), "5");
    assert.equal(await page.locator(`#stockInjection-${channel}-max_flow_l_per_h`).inputValue(), "100");
    assert.equal(await page.locator(`#stockInjection-${channel}-calibrated_pressure_bar`).inputValue(), "2");
    assert.equal(await page.locator(`#stockInjection-${channel}-operating_pressure_bar`).inputValue(), "");
  }
  await page.locator("#stockEquipmentFields > summary").click();
  assert.equal(await page.locator("#stockEquipmentField-profile_id").inputValue(), profile.profile_id);
  assert.equal(await page.locator("#stockEquipmentField-raw_unit").inputValue(), "mA");
  await page.locator("#stockEquipmentChannel").selectOption("A");
  assert.equal(await page.locator("#stockEquipmentField-max_flow_l_per_h").inputValue(), "100");
  const power = page.locator("#stockEquipmentField-pump_rated_power_kw");
  await power.fill("۰٫۷۵");
  assert.equal(JSON.parse(await page.locator("#stockEquipmentProfileJson").inputValue()).pump_nameplates.A.rated_power_kw, 0.75);
  await power.fill("0x10");
  assert.equal(JSON.parse(await page.locator("#stockEquipmentProfileJson").inputValue()).pump_nameplates.A.rated_power_kw, "0x10");
  await page.locator("#stockEquipmentChannel").selectOption("B");
  await page.locator("#stockEquipmentField-pump_motor_serial_number").fill("000456");
  await page.locator("#stockInjectionFlow").fill("۱۲٫۵");
  await page.locator(".rail-settings").evaluate((element) => { element.open = true; });
  for (const locale of ["fa", "de", "es", "nl", "zh", "en"]) {
    await page.locator("#languageSelect").selectOption(locale);
    await page.waitForFunction((lang) => document.documentElement.lang === lang, locale);
    assert.equal(await page.locator("#stockEquipmentChannel").inputValue(), "B");
    const pending = JSON.parse(await page.locator("#stockEquipmentProfileJson").inputValue());
    assert.equal(pending.pump_nameplates.A.rated_power_kw, "0x10");
    assert.equal(pending.pump_nameplates.B.motor_serial_number, "000456");
    assert.equal(await page.locator("#stockInjectionFlow").inputValue(), "12.5");
    assert.equal(await page.locator("#stockIndustrialConfirm").isDisabled(), true);
  }
  await page.locator("#stockEquipmentProfileSave").click();
  await page.locator("#stockEquipmentProfileStatus", { hasText: /Invalid/ }).waitFor();
  await page.locator("#stockEquipmentChannel").selectOption("A");
  assert.equal(await power.inputValue(), "0x10");
  await power.fill("۰٫۷۵");
  for (const [key, value] of Object.entries({ motor_model: "Motor A", motor_serial_number: "000123",
    rated_power_kw: "0.75", rated_voltage_v: "230", rated_current_a: "4.5", rated_speed_rpm: "1400",
    rated_frequency_hz: "50" })) {
    const field = page.locator("#stockEquipmentField-pump_" + key);
    await field.fill(value);
    await field.press("Tab");
  }
  await page.locator("#stockEquipmentField-pump_supply_type").selectOption("ac_single_phase");
  await page.locator("#stockEquipmentChannel").selectOption("B");
  assert.equal(await page.locator("#stockEquipmentField-pump_motor_model").inputValue(), "");
  await page.locator("#stockEquipmentField-pump_motor_model").fill("Motor B");
  await page.locator("#stockEquipmentField-pump_motor_model").press("Tab");
  await page.locator("#stockEquipmentChannel").selectOption("A");
  assert.equal(await page.locator("#stockEquipmentField-pump_motor_serial_number").inputValue(), "000123");
  await page.locator("#stockEquipmentPumpCurve > summary").click();
  await page.locator("#stockEquipmentCurveAdd").click();
  await page.locator("#stockEquipmentCurveAdd").click();
  await page.locator("#stockEquipmentField-curve_unit").selectOption("Hz");
  await page.locator("#stockEquipmentField-curve_pressure").fill("۲");
  await page.locator("#stockEquipmentField-curve_flow_0").fill("۵");
  await page.locator("#stockEquipmentField-curve_setpoint_0").fill("10");
  await page.locator("#stockEquipmentField-curve_flow_1").fill("100");
  await page.locator("#stockEquipmentField-curve_setpoint_1").fill("50");
  await page.locator("#stockEquipmentCurveAdd").click();
  await page.locator("#stockEquipmentCurveRemove").click();
  assert.deepEqual(JSON.parse(await page.locator("#stockEquipmentProfileJson").inputValue()).pump_curves.A,
    { points: [{ flow_l_per_h: 5, setpoint: 10 }, { flow_l_per_h: 100, setpoint: 50 }], unit: "Hz", pressure_bar: 2 });
  await page.locator("#stockEquipmentChannel").selectOption("B");
  assert.equal(await page.locator("#stockEquipmentField-curve_unit").inputValue(), "");
  await page.locator("#stockEquipmentChannel").selectOption("A");
  assert.equal(await page.locator("#stockEquipmentField-curve_setpoint_1").inputValue(), "50");
  await page.locator("#stockEquipmentField-name").fill("Greenhouse A edited");
  await page.locator("#stockEquipmentField-name").press("Tab");
  await page.locator("#stockEquipmentField-revision").fill("2");
  await page.locator("#stockEquipmentField-revision").press("Tab");
  await page.locator("#stockEquipmentProfileSave").click();
  await page.locator("#stockEquipmentProfileStatus", { hasText: "validated and saved" }).waitFor();
  const formProfile = JSON.parse(await page.locator("#stockEquipmentProfileJson").inputValue());
  assert.equal(formProfile.name, "Greenhouse A edited");
  assert.equal(formProfile.revision, 2);
  assert.deepEqual(formProfile.pumps, initialProfile.pumps);
  assert.deepEqual(formProfile.flowmeters, initialProfile.flowmeters);
  assert.equal(formProfile.pump_nameplates.A.rated_power_kw, 0.75);
  assert.equal(formProfile.pump_nameplates.A.rated_voltage_v, 230);
  assert.equal(formProfile.pump_nameplates.A.motor_serial_number, "000123");
  assert.equal(formProfile.pump_nameplates.B.motor_model, "Motor B");
  await page.locator("#stockEquipmentProfile").selectOption("");
  await page.locator("#stockEquipmentProfile").selectOption(profile.profile_id);
  const reopened = JSON.parse(await page.locator("#stockEquipmentProfileJson").inputValue());
  assert.deepEqual(reopened.pump_nameplates, formProfile.pump_nameplates);
  assert.deepEqual(reopened.pump_curves.A.points, [{ flow_l_per_h: 5, setpoint: 10 }, { flow_l_per_h: 100, setpoint: 50 }]);
  await page.locator("#stockEquipmentProfileJson").fill('{"incomplete":true}');
  await page.locator("#stockEquipmentRevert").click();
  assert.deepEqual(JSON.parse(await page.locator("#stockEquipmentProfileJson").inputValue()), reopened);
  await page.locator("#stockEquipmentNew").click();
  assert.equal(await page.locator("#stockEquipmentProfile").inputValue(), "");
  assert.equal(await page.locator("#stockEquipmentField-profile_id").inputValue(), "");
  await page.locator("#stockEquipmentProfile").selectOption(profile.profile_id);
  assert.deepEqual(JSON.parse(await page.locator("#stockEquipmentProfileJson").inputValue()), reopened);
  await page.locator("#stockEquipmentFields").evaluate(element => { element.open = false; });
  await page.locator("#stockInjectionBasis").selectOption("final");
  await page.locator("#stockInjectionFlow").fill("1000");
  for (const channel of ["A", "B"]) {
    const min = page.locator(`#stockInjection-${channel}-min_flow_l_per_h`);
    await page.locator("#stockInjectionPanel > details").filter({ has: min }).locator("summary").click();
    for (const [field, value] of Object.entries({ ...point, operating_pressure_bar: 2, available_liters: 100 })) {
      await page.locator(`#stockInjection-${channel}-${field}`).fill(String(value));
    }
  }
  const calculate = async () => {
    const response = page.waitForResponse((value) => value.url().endsWith("/stock-solutions/plan") && value.request().postDataJSON().injection != null);
    await page.locator("#stockInjectionCalculate").click();
    return response;
  };
  const over = await calculate();
  assert.equal(over.status(), 200);
  const report = (await over.json()).injection_plan;
  assert.equal(report.simultaneous_capacity.total_target_flow_l_per_h, 40);
  assert.equal(report.simultaneous_capacity.max_final_flow_l_per_h, 750);
  await page.locator("#stockInjectionResult", { hasText: "Simultaneous capacity exceeded" }).waitFor();
  await page.locator("#stockInjectionFlow").fill("750");
  await assertStaleInjectionResponse(page);
  await page.locator("#stockInjectionFlow").fill("750");
  const boundary = await calculate();
  assert.equal(boundary.status(), 200);
  const boundaryDraft = (await boundary.json()).injection_plan.controller_draft;
  assert.equal(boundaryDraft.status, "calculated_draft");
  assert.equal(boundaryDraft.equipment_profile.profile.profile_id, profile.profile_id);
  assert.equal(boundaryDraft.hardware_command, false);
  await page.locator("#stockInjectionCopyJson").waitFor();
  await page.locator("#stockInjectionSave").click();
  await page.locator("#stockInjectionArchiveStatus", { hasText: "Saved locally" }).waitFor();
  await page.locator("#stockInjection-A-max_flow_l_per_h").fill("99");
  assert.equal((await calculate()).status(), 400);
  await page.locator("#stockInjectionResult", { hasText: "disagrees with equipment profile" }).waitFor();
  await page.locator("#stockEquipmentProfileJson").fill(JSON.stringify({ ...profile, revision: 3 }));
  await page.locator("#stockEquipmentProfileSave").click();
  await page.locator("#stockEquipmentProfileStatus", { hasText: "validated and saved" }).waitFor();
  await page.locator("#stockInjectionRestore").click();
  await page.locator("#stockInjectionResult", { hasText: "does not match" }).waitFor();
  assert.equal(await page.locator("#stockInjectionCopyJson").count(), 0);
}

async function assertStaleInjectionResponse(page) {
  let release;
  let received;
  let completed;
  const blocked = new Promise((resolve) => { release = resolve; });
  const ready = new Promise((resolve) => { received = resolve; });
  const finished = new Promise((resolve) => { completed = resolve; });
  const url = "**/stock-solutions/plan";
  const delayed = async (route) => {
    if (!route.request().postDataJSON().injection) { await route.continue(); return; }
    const response = await route.fetch();
    received();
    try { await blocked; await route.fulfill({ response }); }
    finally { completed(); }
  };
  await page.route(url, delayed);
  try {
    await page.locator("#stockInjectionCalculate").click();
    await ready;
    await page.locator("#stockInjectionFlow").fill("700");
    release();
    await finished;
    // Wait for the browser to process the actual delayed network response.
    await page.evaluate(() => new Promise((resolve) => globalThis.requestAnimationFrame(() =>
      globalThis.requestAnimationFrame(resolve))));
    assert.equal(await page.locator("#stockInjectionCopyJson").count(), 0);
    assert.equal(await page.locator("#stockInjectionSave").count(), 0);
  } finally {
    release();
    await page.unroute(url, delayed);
  }
}

async function assertIndustrialSessionPreview(page) {
  const calibration = { raw_unit: "register", raw_low: 0, raw_high: 10, flow_low_m3_h: 0, flow_high_m3_h: 10,
    pulses_per_liter: 10 };
  const point = { min_flow_l_per_h: 0, max_flow_l_per_h: 100, calibrated_pressure_bar: 2 };
  const profile = { profile_id: "diagnostic", name: "Diagnostic", revision: 1, transport: "manual",
    pumps: { A: point, B: point }, simultaneous_max_flow_l_per_h: 100,
    flowmeters: { main: calibration, A: calibration, B: calibration },
    pump_curves: Object.fromEntries(["A", "B"].map(channel => [channel, {
      unit: "Hz", pressure_bar: 2, points: [{ flow_l_per_h: 0, setpoint: 0 }, { flow_l_per_h: 100, setpoint: 50 }],
    }])) };
  const descriptor = await page.evaluate(async (value) => {
    const response = await globalThis.fetch("/stock-solutions/equipment-profile/validate", {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(value),
    });
    if (!response.ok) throw new Error("Profile validation failed");
    return response.json();
  }, profile);
  const sample = (raw) => ({ sampled_at_s: 100, quality: "good", raw_unit: "register", raw });
  const session = { session_id: "ui-preview", evaluated_at_s: 101, max_sample_age_s: 2, minimum_main_flow_m3_h: 0.01,
    tolerance_percent: 5, communication_ok: true, previous_stop_latched: false, main_flow_basis: "carrier",
    profile, profile_fingerprint: descriptor.fingerprint, samples: { main: sample(0.96), A: sample(0.02), B: sample(0.02) },
    pumps: { A: { ...point, operating_pressure_bar: 2, available_liters: 100 },
      B: { ...point, operating_pressure_bar: 2, available_liters: 100 } } };
  await page.locator("#stockSessionPreview > summary").click();
  await page.locator("#stockObservation_enabled").check();
  assert.equal(await page.locator("#stockSessionInput").isVisible(), false);
  assert.equal(await page.locator("#stockObservation_released").isChecked(), false);
  assert.equal(await page.locator("#stockObservation_communication").isChecked(), false);
  for (const channel of ["main", ..."ABCDEFGHIJKL", "direct"]) {
    assert.equal(await page.locator("#stockObservation_" + channel + "_raw").count(), 1);
    assert.equal(await page.locator("#stockObservation_" + channel + "_good").isChecked(), false);
  }
  await require("./stock_measurement_smoke.cjs").assertManualObservationGap(page, profile);
  await page.locator("#stockObservation_enabled").uncheck();
  await page.locator("#stockSessionInput").fill(JSON.stringify(session));
  const calculate = async () => {
    const response = page.waitForResponse((value) => value.url().endsWith("/stock-solutions/plan") && value.request().postDataJSON().session_preview != null);
    await page.locator("#stockSessionCalculate").click();
    const result = await response;
    assert.equal(result.status(), 200);
    return (await result.json()).session_preview;
  };
  const readinessResponse = page.waitForResponse((value) => value.url().endsWith("/stock-solutions/plan")
    && value.request().postDataJSON().session_preview?.mode_settings?.industrial_review === true);
  await page.locator("#stockIndustrialReview").click();
  const readiness = (await (await readinessResponse).json()).session_preview;
  assert.equal(readiness.stop_required, true);
  assert.equal(readiness.targets, null);
  assert.ok(readiness.stop_reasons.includes("ec_inlet:invalid_or_missing_sample"));
  assert.ok(readiness.stop_reasons.includes("ec_outlet:invalid_or_missing_sample"));
  assert.equal(readiness.mode_review.industrial_readiness.execution_authorized, false);
  await page.locator("#stockIndustrialReadiness", { hasText: "Industrial readiness blocked" }).waitFor();
  await page.locator('[data-injection-mode="proportional"]').click();
  const proportional = await calculate();
  assert.equal(proportional.mode_review.mode, "proportional");
  assert.equal(proportional.hardware_command, false);
  assert.equal(proportional.stop_required, false);
  assert.ok(Math.abs(proportional.targets.final_flow_l_per_h - 1000) < 1e-8);
  await page.locator("#stockSessionState", { hasText: "no hardware authorization" }).waitFor();
  await page.locator('[data-injection-mode="fixed_session"]').click();
  assert.equal(await page.locator("#stockSessionMode").inputValue(), "fixed_session");
  assert.equal(await page.locator('[data-injection-mode="fixed_session"]').getAttribute("aria-pressed"), "true");
  assert.equal(await page.locator("#stockMode_ec_target_mS_cm").isVisible(), false);
  const channelA = page.locator('#stockSessionPreview input[data-channel="A"]');
  await channelA.fill("12.5");
  await page.locator('[data-injection-mode="proportional"]').click();
  assert.equal(await channelA.inputValue(), "");
  await page.locator('[data-injection-mode="fixed_session"]').click();
  assert.equal(await channelA.inputValue(), "12.5");
  await channelA.fill("");
  const fixed = await calculate();
  assert.equal(fixed.mode_review.mode, "fixed_session");
  assert.equal(fixed.stop_required, true);
  assert.ok(fixed.stop_reasons.includes("main:session_volume_unavailable"));
  await page.locator("#stockSessionState", { hasText: "Stop required" }).waitFor();
  await page.locator('[data-injection-mode="target_ec"]').click();
  assert.equal(await page.locator("#stockMode_ec_target_mS_cm").isVisible(), true);
  await page.locator("#stockModeEcAdjustment").check();
  assert.equal(await page.locator("#stockMode_mixing_delay_s").isVisible(), true);
  await page.locator("#stockModeEcAdjustment").uncheck();
  const ec = await calculate();
  assert.equal(ec.mode_review.mode, "target_ec");
  assert.ok(ec.stop_reasons.includes("ec_evidence_not_comparable"));
  await page.locator('[data-injection-mode="hybrid"]').click();
  const hybrid = await calculate();
  assert.equal(hybrid.mode_review.mode, "hybrid");
  assert.equal(hybrid.mode_review.automatic_correction_allowed, false);

  // The actual browser/API/core must also accept valid inputs in all four modes.
  assert.equal(proportional.mode_review.setpoint_review.status, "calibrated_candidate");
  assert.ok(Math.abs(proportional.mode_review.pump_setpoints.A.value - 10) < 1e-8);
  session.counter_baselines = {};
  session.previous_counters = {};
  for (const channel of ["main", "A", "B"]) {
    session.counter_baselines[channel] = { epoch: "ui-preview", count: 1000 };
    session.previous_counters[channel] = { epoch: "ui-preview", count: 1000 };
    // Existing UI scenario is a 10 L batch, not a 1000 L batch:
    // 9.6 L carrier and 0.2 L each stock. Observe 4.8 L + 0.1 L + 0.1 L.
    session.samples[channel].counter = { epoch: "ui-preview", count: channel === "main" ? 1048 : 1001 };
  }
  await page.locator("#stockSessionInput").fill(JSON.stringify(session));
  await page.locator("#stockSessionMode").selectOption("fixed_session");
  const validFixed = await calculate();
  assert.equal(validFixed.stop_required, false, JSON.stringify(validFixed.stop_reasons));
  assert.ok(Math.abs(validFixed.mode_review.fixed_session_budget.water_target_liters - 9.6) < 1e-8);
  assert.ok(Math.abs(validFixed.mode_review.fixed_session_budget.water_remaining_liters - 4.8) < 1e-8);
  assert.ok(Math.abs(validFixed.mode_review.effective_flow_targets_l_per_h.A - 20) < 1e-8);
  assert.equal(validFixed.mode_review.setpoint_review.status, "calibrated_candidate");
  await page.locator("#stockSessionState", { hasText: "no hardware authorization" }).waitFor();

  const expectedEC = ec.mode_review.ec.expected_estimate_mS_cm;
  assert.ok(Number.isFinite(expectedEC) && expectedEC > 0);
  session.mode_settings = {
    ec_target_mS_cm: expectedEC, ec_tolerance_mS_cm: 0.01,
    ec_reading: { sampled_at_s: 100, quality: "good", value: expectedEC, unit: "mS/cm", temperature_basis_c: 25 },
    ph_reading: { sampled_at_s: 100, quality: "good", value: 6, unit: "pH" },
  };
  await page.locator("#stockSessionInput").fill(JSON.stringify(session));
  await page.locator('[data-injection-mode="target_ec"]').click();
  await page.locator("#stockMode_ec_target_mS_cm").fill(String(expectedEC));
  await page.locator("#stockMode_ec_tolerance_mS_cm").fill("0.02");
  const validEC = await calculate();
  assert.equal(validEC.mode_review.ec.target_mS_cm, expectedEC);
  assert.equal(validEC.stop_required, false, JSON.stringify(validEC.stop_reasons));
  assert.equal(validEC.mode_review.ec.comparable, true);
  assert.equal(validEC.mode_review.automatic_correction_allowed, false);
  await page.locator("#stockSessionMode").selectOption("hybrid");
  const validHybrid = await calculate();
  assert.equal(validHybrid.stop_required, false, JSON.stringify(validHybrid.stop_reasons));
  assert.equal(validHybrid.mode_review.ph.measured, 6);
  assert.equal(validHybrid.mode_review.ph.correction, "requires_stage_8");
  assert.equal(validHybrid.hardware_command, false);
  await page.locator("#stockSessionState", { hasText: "no hardware authorization" }).waitFor();
  await page.locator("#stockSessionPreview > summary").click();
}
