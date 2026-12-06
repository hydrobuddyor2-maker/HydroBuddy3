const assert = require("node:assert/strict");
const fs = require("node:fs");
const { URL } = require("node:url");
const { chromium } = require("playwright");

const candidates = process.platform === "win32"
  ? ["C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe", "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe"]
  : ["/usr/bin/google-chrome", "/usr/bin/chromium", "/usr/bin/chromium-browser"];
const executablePath = process.env.HORTICALC_BROWSER_PATH || candidates.find(candidate => fs.existsSync(candidate));
const planPath = "/stock-solutions/plan";
const material = "KNO₃";

function localizedNumber(value) {
  return String(value).replace(/[0-9]/g, digit => "۰۱۲۳۴۵۶۷۸۹"[Number(digit)]).replace(".", "٫");
}

async function submit(page, endpoint, selector, matches = () => true) {
  const request = page.waitForResponse(item =>
    new URL(item.url()).pathname === endpoint && item.request().method() === "POST"
    && matches(item.request().postDataJSON()));
  await page.locator(selector).click();
  const response = await request;
  assert.equal(response.status(), 200, await response.text());
  return { payload: response.request().postDataJSON(), result: await response.json() };
}

async function copy(page, selector) {
  const confirmation = selector === "#copySolverResults"
    ? page.locator("#copySolverResultsStatus", { hasText: "Copied" })
    : null;
  if (confirmation) await confirmation.waitFor({ state: "detached" });
  await page.evaluate(() => globalThis.navigator.clipboard.writeText(""));
  await page.locator(selector).click();
  if (confirmation) await confirmation.waitFor();
  // Capture the nonempty clipboard value in the same polling evaluation.
  // A second clipboard read can race with the first successful observation.
  const snapshot = await page.waitForFunction(async () => {
    const value = await globalThis.navigator.clipboard.readText();
    return value.trim() ? value : false;
  });
  try {
    const value = await snapshot.jsonValue();
    assert.ok(typeof value === "string" && value.trim(), "Copy produced no report text: " + selector);
    return value;
  } finally {
    await snapshot.dispose();
  }
}

async function acceptManualLayouts(page, expectedPotassium) {
  const modes = [["direct", 0], ["ab", 2], ...Array.from({ length: 11 }, (_, i) => ["multi", i + 2])];
  await page.evaluate(() => { globalThis.print = () => {}; });
  for (const [mode, count] of modes) {
    await page.locator("#stockDeliveryMode").selectOption(mode);
    if (mode === "multi") await page.locator("#stockTankCount").selectOption(String(count));
    if (count) await page.locator(`#stockIngredients select[data-material="${material}"]`).selectOption("A");
    const planned = await submit(page, planPath, "#updateStocks", payload => payload.settings.mode === mode);
    if (count) assert.equal(Object.keys(planned.result.settings.tanks).length, count);
    assert.equal(planned.result.tanks.length, count ? 1 : 0);
    assert.equal(planned.result.complete, true);
    assert.equal(planned.result.exportable, true);
    assert.ok(Math.abs(planned.result.final_solution.fertilizer_elements_mg_per_l.K
      - expectedPotassium) < 1e-8);
    const sheet = await copy(page, "#copyStocks");
    assert.match(sheet, /Stock solutions/);
    await page.locator("#printStocks").click();
    assert.equal(await page.locator("#stockPrintableSheet").textContent(), sheet);
    await page.emulateMedia({ media: "print" });
    assert.equal((await page.pdf()).subarray(0, 5).toString(), "%PDF-");
    await page.emulateMedia({ media: "screen" });
    await page.evaluate(() => globalThis.dispatchEvent(new globalThis.Event("afterprint")));
    const name = "Stage 07 layout " + mode + " " + count;
    await page.locator("#profileName").fill(name);
    const saved = await submit(page, "/recipes", "#saveProfile", payload => payload.name === name);
    const filename = saved.result.filename;
    assert.equal(saved.payload.stock_solution.mode, mode);
    assert.deepEqual(saved.payload.stock_solution.tanks, planned.result.settings.tanks);
    await page.locator("#profileSelect").selectOption(filename);
    const restored = page.waitForResponse(response => new URL(response.url()).pathname === "/recipes/" + filename);
    await page.locator("#loadProfile").click();
    const response = await restored;
    assert.equal(response.status(), 200);
    assert.deepEqual((await response.json()).stock_solution, saved.payload.stock_solution);
    await page.locator('[data-shell-view="stocks"]').click();
    await page.locator("#copyStocks:not([disabled])").waitFor();
    assert.equal(await page.locator("#stockDeliveryMode").inputValue(), mode);
    assert.equal(await page.locator("#stockTankCards .stock-tank").count(), count ? 1 : 0);
  }
  console.log("13 manual layouts: real stock API, clipboard, PDF, recipe save and restore.");
}

async function prepareVirtualWiredRecipe(page, water, proofFile) {
  const secondMaterial = "KH₂PO₄";
  await page.locator('[data-shell-view="fertilizers"]').click();
  await page.locator("#addFertilizerRow").click();
  const chooser = page.locator("#fertilizerSelectTable .searchable-combobox-input").last();
  await chooser.fill(secondMaterial);
  await chooser.press("Enter");
  await page.locator("#calculatorTable tbody input").last().fill("۱۰");
  const computed = await submit(page, "/calculate", "#calculateBtn",
    payload => payload.fertilizers.some(item => item.name === secondMaterial && item.grams === 10));
  assert.deepEqual(computed.payload.water_mg_l, water);
  await page.locator('[data-shell-view="stocks"]').click();
  await page.locator("#stockDeliveryMode").selectOption("ab");
  await page.locator(`#stockIngredients select[data-material="${material}"]`).selectOption("A");
  await page.locator(`#stockIngredients select[data-material="${secondMaterial}"]`).selectOption("B");
  const prepared = await submit(page, planPath, "#updateStocks", payload => payload.settings.mode === "ab");
  assert.equal(prepared.result.complete && prepared.result.exportable, true);
  assert.deepEqual(prepared.result.tanks.map(tank => tank.id), ["A", "B"]);
  await page.locator("#copyStocks:not([disabled])").waitFor();
  assert.match(await copy(page, "#copyStocks"), /KH₂PO₄/);
  await page.locator("#stockInjectionPanel").evaluate(details => { details.open = true; });
  await page.locator("#stockInjectionBasis").selectOption("final");
  await page.locator("#stockInjectionFlow").fill("۱۰۰۰");
  const inspection = await submit(page, planPath, "#stockInjectionCalculate", payload => payload.injection != null);
  const draft = inspection.result.injection_plan.controller_draft;
  assert.equal(draft.hardware_command, false);
  assert.equal(draft.authorization, "not_authorized");
  const { recipe, settings, assess_chemistry } = inspection.payload;
  fs.writeFileSync(proofFile, JSON.stringify({ recipe, settings, assess_chemistry, fingerprint: draft.preparation_fingerprint }));
}

(async () => {
  assert.ok(executablePath);
  const { water, profile } = JSON.parse(process.env.HORTICALC_TEST_LAB);
  const browser = await chromium.launch({ headless: true, executablePath });
  try {
    const page = await browser.newPage({ viewport: { width: 1280, height: 900 } });
    const errors = [];
    page.on("pageerror", error => errors.push(error.message));
    await page.goto(process.env.HORTICALC_TEST_URL);
    await page.locator('#apiStatus[data-state="ready"]').waitFor();
    await page.context().grantPermissions(["clipboard-read", "clipboard-write"]);
    await page.locator(".rail-settings").evaluate(details => { details.open = true; });
    await page.locator("#configLiters").fill("۱۰۰۰");
    await page.locator('[data-shell-view="water"]').click();
    await page.locator("#osmosisPercent").fill("۰");
    for (const [field, value] of Object.entries(water)) {
      await page.locator(`[data-water-key="${field}"]`).fill(typeof value === "number" ? localizedNumber(value) : value);
    }
    await page.locator("#waterProfileName").fill("Step 07 Lab 21666");
    const saved = await submit(page, "/water-profiles", "#saveWaterProfile");
    assert.deepEqual(saved.payload.mg_per_l, water);
    await page.locator("#waterProfileSelect").selectOption(saved.result.filename);
    const loadWater = page.waitForResponse(item => new URL(item.url()).pathname.endsWith("/" + saved.result.filename));
    await page.locator("#loadWaterProfile").click();
    assert.equal((await loadWater).status(), 200);
    await page.locator('[data-shell-view="solver"]').click();
    for (const [field, option] of Object.entries({ cultivation: "soil", substrates: "soil", crop: "pepper", stage: "base" })) {
      const filter = page.locator("#cropFilter-" + field);
      await filter.focus();
      await filter.selectOption(option);
      assert.equal(await filter.evaluate(select => select === document.activeElement), true, field + " lost focus");
    }
    await page.locator("#profileSelect").selectOption(profile + ".yml");
    await page.locator("#loadProfile").click();
    await page.waitForFunction(() => Number(document.querySelector('[data-target-key="K"]').value) === 156);
    await page.locator("#solverAllowedClear").click();
    await page.locator(`#solverAllowedFertilizers input[value="${material}"]`).check();
    const solved = await submit(page, "/solve", "#solveBtn");
    assert.deepEqual(solved.payload.water_profile.mg_per_l, water);
    assert.equal(solved.payload.targets.K, 156);
    const rows = solved.result.nutrient_diagnostics.elements;
    assert.ok(Math.abs(rows.S.water_excess_mg_per_l - 9.72409) < 0.001);
    assert.ok(Math.abs(rows.B.water_excess_mg_per_l - 0.492) < 0.001);
    assert.equal(rows.N_NH4.water_mg_per_l, null);
    assert.equal(rows.Mn.water_mg_per_l, null);
    assert.equal(await page.locator("#makeSolverStocks").isDisabled(), true);
    assert.equal(await page.locator("#applySolverToCalculatorInline").isDisabled(), true);
    const diagnostic = await copy(page, "#copySolverResults");
    assert.match(diagnostic, /Draft only:/);
    assert.match(diagnostic, /^S\s+32\s+41\.72\s+9\.72/m);
    assert.match(diagnostic, /^B: water alone exceeds the target by at least 0\.49 mg\/L/m);
    console.log("Lab 21666 → Yara P53 → diagnostics preserved sulfur and boron excess, Trace and LOD; industrial handoff blocked.");

    // A separate, explicitly entered fixed test dose exercises preparation
    // and industrial draft without promoting the failed target prescription.
    await page.locator('[data-shell-view="fertilizers"]').click();
    const chooser = page.locator("#fertilizerSelectTable .searchable-combobox-input").first();
    await chooser.fill(material);
    await chooser.press("Enter");
    await page.locator("#calculatorTable tbody input").first().fill("۱۰");
    const calculated = await submit(page, "/calculate", "#calculateBtn",
      payload => payload.fertilizers.some(entry => entry.grams === 10));
    assert.deepEqual(calculated.payload.water_mg_l, water);
    assert.equal(calculated.payload.liters, 1000);
    await page.locator('[data-shell-view="stocks"]').click();
    await page.locator("#stockDeliveryMode").selectOption("multi");
    await page.locator("#stockTankCount").selectOption("2");
    await page.locator(`#stockIngredients select[data-material="${material}"]`).selectOption("A");
    await page.locator('[data-acid-water-field="measured_ph"]').fill("۶");
    const unknownTemperature = await submit(page, planPath, "#updateStocks");
    const noTemperature = unknownTemperature.result.precipitation_chemistry.recipe_linked;
    assert.equal(noTemperature.physical_approval, false);
    assert.equal(noTemperature.complete_mix.source_water_estimate, undefined);

    // The test explicitly supplies a temperature to exercise conditional
    // calculation. The recorded laboratory sheet has no temperature evidence.
    await page.locator('[data-liquid-scope="carrier_temperature"][data-liquid-field="temperature_c"]').fill("۲۵");
    const planned = await submit(page, planPath, "#updateStocks");
    const plan = planned.result;
    const chemistry = plan.precipitation_chemistry.recipe_linked;
    const balance = chemistry.carrier.source_water_balance;
    assert.equal(balance.status, "not_screened");
    assert.equal(balance.reason, "unsupported_inventory");
    assert.match(balance.details, /Fe/);
    assert.equal(chemistry.complete_mix.source_water_estimate, undefined);
    assert.match(await page.locator("#stockChemistrySummary").innerText(), /Unresolved water species: Fe/);
    assert.equal(chemistry.physical_approval, false);
    assert.equal(plan.complete, true);
    await page.locator("#stockManualEC > summary").click();
    // Independent test observation of final EC, not the lab's inlet EC.
    await page.locator("#stockManualEC-final").fill("۰٫۵");
    const observed = await submit(page, planPath, "#stockManualECSave",
      payload => payload.settings.manual_ec_measurements?.values_mS_cm_at_25.final === 0.5);
    assert.equal(observed.result.delivery.manual_ec.values_mS_cm_at_25.final, 0.5);
    assert.deepEqual(observed.result.final_solution, plan.final_solution);
    const sheet = await copy(page, "#copyStocks");
    assert.match(sheet, /Stock solutions/);
    assert.match(sheet, /Unresolved water species: Fe/);
    await page.evaluate(() => { globalThis.print = () => {}; });
    await page.locator("#printStocks").click();
    assert.equal(await page.locator("#stockPrintableSheet").textContent(), sheet);
    await page.emulateMedia({ media: "print" });
    assert.equal((await page.pdf()).subarray(0, 5).toString(), "%PDF-");
    await page.emulateMedia({ media: "screen" });
    await page.evaluate(() => globalThis.dispatchEvent(new globalThis.Event("afterprint")));
    console.log("Fixed-dose test → stock preparation → chemistry explains unmodeled source iron → manual clipboard and PDF.");

    await page.locator("#stockInjectionPanel > summary").click();
    await page.locator("#stockInjectionBasis").selectOption("final");
    await page.locator("#stockInjectionFlow").fill("۱۰۰۰");
    const injection = await submit(page, planPath, "#stockInjectionCalculate", payload => payload.injection != null);
    const expected = injection.result.injection_plan.controller_draft;
    assert.deepEqual(JSON.parse(await copy(page, "#stockInjectionCopyJson")), expected);
    assert.equal(expected.hardware_command, false);
    assert.equal(expected.authorization, "not_authorized");
    await page.locator("#stockInjectionSave").click();
    await page.locator("#stockInjectionArchiveStatus", { hasText: "Saved locally" }).waitFor();
    await page.reload();
    await page.locator('#apiStatus[data-state="ready"]').waitFor();
    await page.locator('[data-shell-view="stocks"]').click();
    await page.locator("#stockInjectionPanel > summary").click();
    const restored = await submit(page, planPath, "#stockInjectionRestore", payload => payload.injection != null);
    assert.deepEqual(restored.result.injection_plan.controller_draft, expected);
    await acceptManualLayouts(page, plan.final_solution.fertilizer_elements_mg_per_l.K);
    await prepareVirtualWiredRecipe(page, water, process.env.HORTICALC_TEST_WIRED_RECIPE);
    assert.deepEqual(errors, []);
    console.log("Industrial draft → copy → save → reload → revalidate; hardware command false.");
  } finally {
    await browser.close();
  }
})().catch(error => { console.error(error); process.exitCode = 1; });
