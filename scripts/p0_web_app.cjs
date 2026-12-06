const assert = require("node:assert/strict");
const fs = require("node:fs");
const { chromium } = require("playwright");

const fixture = JSON.parse(fs.readFileSync("p0-platform/fixture.json", "utf8"));
const origin = "http://127.0.0.1:8765";
const results = "p0-platform/results";

async function ready(page) {
  const health = await page.evaluate(async () => {
    const api = await import("/app/api.js");
    return Promise.race([
      api.getJson("/health", "Local API health failed"),
      new Promise((_, reject) => setTimeout(() => reject(new Error("Local API health timeout")), 120000)),
    ]);
  });
  assert.equal(health.status, "ok");
  await page.waitForFunction(() => document.querySelectorAll("#profileSelect option").length > 2, null, { timeout: 180000 });
}

async function exercise(page, mode, previous) {
  return page.evaluate(async ({ fixture, mode, previous }) => {
    const api = await import("/app/api.js");
    const equal = (condition, label) => { if (!condition) throw new Error(label); };
    const sameDoses = (left, right) => left.length === right.length && left.every((row, i) =>
      row.name === right[i].name && row.grams === right[i].grams);
    const water = fixture.water_raw;
    const targets = fixture.profile.targets_mg_per_l;
    const names = fixture.products.map((item) => item.name);
    const config = { balanced_nutrients: true };
    const name = "P0_" + mode;
    const saved = await api.saveWaterProfileData({ name, mg_per_l: water, osmosis_percent: 0 });
    const fetched = await api.fetchWaterProfileData(saved.filename);
    equal(fetched.mg_per_l.NH4 === "Trace" && fetched.mg_per_l.Mn === "<0.01", "Unknown evidence lost");
    const solved = await api.solve({
      liters: 1000, targets, water_profile: { mg_per_l: water, osmosis_percent: 0 },
      fertilizers_allowed: names, solver_config: config,
    });
    const actual = solved.achieved_elements_mg_per_l;
    equal(Math.abs(actual.N_total - 117.51197864468155) < 1e-6, "N mismatch");
    equal(Math.abs(actual.K - 156) < 1e-6, "K mismatch");
    equal(solved.nutrient_diagnostics.feasibility.application_status === "draft_only", "Feasibility lost");
    const recipe = { name, liters: 1000, fertilizers: solved.fertilizers, water_profile: saved.filename };
    const file = await api.saveRecipeData(recipe);
    const reopened = await api.fetchRecipeData(file.filename);
    equal(sameDoses(reopened.fertilizers, recipe.fertilizers), "Recipe mismatch: " + JSON.stringify({ saved: reopened.fertilizers, expected: recipe.fertilizers }));
    if (previous) {
      const earlier = await api.fetchRecipeData(previous.filename);
      equal(sameDoses(earlier.fertilizers, reopened.fertilizers), "Cold restart changed doses");
      for (const [key, value] of Object.entries(previous.elements)) {
        equal(Math.abs(actual[key] - value) < 1e-6, "Parity " + key);
      }
    }
    const calculated = await api.calculate({ liters: 1000, fertilizers: reopened.fertilizers, water_mg_l: fetched.mg_per_l });
    for (const key of Object.keys(targets)) {
      const computed = calculated.elements_mg_per_l[key];
      const reported = actual[key];
      if (computed === undefined && reported === undefined && targets[key] === 0) continue;
      equal(Number.isFinite(computed) && Number.isFinite(reported) && Math.abs(computed - reported) < 1e-7,
        "Saved recipe reconstruction: " + key);
    }
    const history = await api.fetchSolverHistory();
    equal(history.entries.length > 0, "Missing saved history");
    return { filename: file.filename, elements: actual, fertilizers: solved.fertilizers, mode, history: history.entries.length };
  }, { fixture, mode, previous });
}

function observe(page, errors) {
  page.on("pageerror", (error) => { errors.push(String(error)); console.error("PAGE_ERROR", String(error)); });
  page.on("console", (message) => console.log("BROWSER", message.type(), message.text()));
  page.on("requestfailed", (request) => console.log("REQUEST_FAILED", request.url(), request.failure()?.errorText));
  page.on("worker", (worker) => console.log("WORKER", worker.url()));
  page.on("dialog", async (dialog) => {
    console.log("DIALOG", dialog.message());
    errors.push(dialog.message());
    await dialog.dismiss();
  });
}

async function verifyCoreGateway(page) {
  const payload = JSON.parse(fs.readFileSync("scripts/c10_signed_fixture.json", "utf8"));
  return page.evaluate(async (data) => {
    const api = await import("/app/api.js");
    const report = await api.reviewGatewayFrame(data);
    if (!report.accepted || !report.device_authentication_verified || report.hardware_command || report.live_measurement) {
      throw new Error("Core BLE signature failed: " + JSON.stringify(report));
    }
    data.frame.samples.main.raw = 43;
    const rejected = await api.reviewGatewayFrame(data);
    if (rejected.accepted || !rejected.reasons.includes("gateway_signature_invalid")) {
      throw new Error("Core BLE tamper rejection failed");
    }
    return { core_signature_verified: true, tamper_rejected: true };
  }, payload);
}

async function exerciseScientificForms(page, label) {
  const q = selector => page.locator(selector);
  await q("#openSoilTest").click();
  const phosphorus = q('#soilMeasurements input[aria-label="P"]');
  await phosphorus.waitFor();
  await q("#soilCrop").fill("pepper");
  await q("#soilStage").fill("fruiting");
  await q("#soilDepthStart").fill("۰");
  await q("#soilDepthEnd").fill("۳۰");
  await phosphorus.fill("۵");
  await q("#soilMeasurements tr").filter({ has: phosphorus }).locator("select").selectOption("olsen");
  await q("#soilCalculate").click();
  await q("#soilReportDownload:not([disabled])").waitFor({ timeout: 180000 });
  assert.equal(await q("#soilReportPrint").isEnabled(), true);
  assert.equal(await q("#soilExport").isEnabled(), true);
  assert.equal(await q("#soilResult tr[data-rating='low']").count(), 1);
  await q("#soilReset").click();
  assert.equal(await phosphorus.inputValue(), "");
  await q("#openPlantTissue").click();
  await q("#tissueCalculate:not([disabled])").waitFor({ timeout: 180000 });
  await q("#tissueMode").selectOption("diagnosis");
  await q("#tissueDiagnosisReference").selectOption("pepper_veg");
  await q("#tissueSampleMatch").check();
  await q("#tissueCultivar").fill("P0");
  const nitrogen = q('[data-tissue-element="N"]');
  await nitrogen.fill("۲");
  await q("#tissueCalculate").click();
  await q("#tissueDiagnosisSave:not([disabled])").waitFor({ timeout: 180000 });
  await q("#tissueDiagnosisName").fill(label + "_leaf");
  await q("#tissueDiagnosisSave").click();
  const savedId = await q("#tissueSavedDiagnosis").inputValue();
  assert.notEqual(savedId, "");
  await q("#tissueReset").click();
  assert.equal(await nitrogen.inputValue(), "");
  await q("#tissueSavedDiagnosis").selectOption(savedId);
  await q("#tissueDiagnosisLoad").click();
  await q("#tissueReportDownload:not([disabled])").waitFor({ timeout: 180000 });
  assert.equal(await nitrogen.inputValue(), "2");
  assert.equal(await q("#tissueCultivar").inputValue(), "P0");
  assert.equal(await q("#tissueSampleMatch").isChecked(), true);
  assert.equal(await q("#tissueReportPrint").isEnabled(), true);
  assert.equal(await q("#tissueExport").isEnabled(), true);
  await q("#tissueReset").click();
  return { soil: true, leaf: true, save_restore: true, report_controls: true };
}

async function main() {
  const browser = await chromium.launch({ executablePath: process.env.HORTICALC_BROWSER_PATH || "/usr/bin/google-chrome", headless: true });
  const errors = [];
  try {
    const context = await browser.newContext({ viewport: { width: 390, height: 844 } });
    let page = await context.newPage();
    observe(page, errors);
    await page.goto(origin, { waitUntil: "load" });
    try { await ready(page); } catch (error) {
      await page.screenshot({ path: results + "/web-startup-failed.png" });
      console.log("PAGE_TEXT", (await page.locator("body").innerText()).slice(0, 4000));
      throw error;
    }
    const { exerciseStockControls, exerciseStockParity, exerciseSessionSafety, exerciseAcidSessionSafety } = await import("./p0_stock_parity.mjs");
    const stockApi = () => ({
      registerAcidProducts: payload => page.evaluate(async data => (await import("/app/api.js")).registerAcidProducts(data), payload),
      planStocks: payload => page.evaluate(async data => (await import("/app/api.js")).planStocks(data), payload),
      validateEquipmentProfile: payload => page.evaluate(async data => (await import("/app/api.js")).validateEquipmentProfile(data), payload),
      saveRecipeData: payload => page.evaluate(async data => (await import("/app/api.js")).saveRecipeData(data), payload),
      fetchRecipeData: filename => page.evaluate(async name => (await import("/app/api.js")).fetchRecipeData(name), filename),
    });
    const connected = await exercise(page, "connected", null);
    connected.ble = await verifyCoreGateway(page);
    connected.stock = await exerciseStockParity(stockApi(), fixture, connected.fertilizers, "C8_web_connected");
    connected.stockControls = await page.evaluate(exerciseStockControls);
    connected.sessionSafety = await exerciseSessionSafety(stockApi());
    connected.acidSessionSafety = await exerciseAcidSessionSafety(stockApi(), "C16_web_connected");
    connected.science = await exerciseScientificForms(page, "web_connected");
    await page.screenshot({ path: results + "/web-connected.png" });
    await context.setOffline(true);
    // Cold reload remains offline: app, runtime and all wheels must come from cache.
    await page.close();
    page = await context.newPage();
    observe(page, errors);
    await page.goto(origin, { waitUntil: "load", timeout: 180000 });
    await ready(page);
    const offline = await exercise(page, "offline", connected);
    offline.ble = await verifyCoreGateway(page);
    assert.deepEqual(offline.ble, connected.ble, "C10 connected/offline core signature parity");
    offline.stock = await exerciseStockParity(stockApi(), fixture, offline.fertilizers, "C8_web_offline");
    assert.deepEqual(offline.stock, connected.stock, "C8 cold offline stock parity");
    offline.stockControls = await page.evaluate(exerciseStockControls);
    offline.sessionSafety = await exerciseSessionSafety(stockApi());
    assert.deepEqual(offline.sessionSafety, connected.sessionSafety, "C15 cold offline safety parity");
    offline.acidSessionSafety = await exerciseAcidSessionSafety(stockApi(), "C16_web_offline");
    assert.deepEqual(offline.acidSessionSafety, connected.acidSessionSafety, "C16.7 cold offline safety parity");
    offline.science = await exerciseScientificForms(page, "web_offline");
    assert.deepEqual(offline.science, connected.science, "Scientific form connected/offline parity");
    await page.locator("[data-shell-view='solver']").click();
    await page.locator("#solverMode:not(.is-hidden)").waitFor();
    await page.locator("#clearCropFilters").click();
    await page.locator("#cropFilter-cultivation").selectOption("hydro");
    await page.locator("#cropFilter-substrates").locator("option[value='coir']").waitFor({ state: "attached" });
    assert.equal(await page.locator("#profileSelect option[value='AGR001_Yara2026_p53_Base.yml']").count(), 0);
    for (const [key, value] of Object.entries({ cultivation: "soil", substrates: "soil", crop: "pepper", stage: "base" })) {
      const filter = page.locator("#cropFilter-" + key);
      await filter.focus();
      await filter.selectOption(value);
      assert.equal(await filter.evaluate(select => select === document.activeElement), true, key + " lost focus");
    }
    await page.locator("#profileSelect").selectOption("AGR001_Yara2026_p53_Base.yml");
    await page.locator("#loadProfile").click();
    await page.locator("#solverAllowedAll").click();
    await page.locator("#solveBtn").click();
    await page.locator("#solverTargetsResultsTable:not(.is-hidden)").waitFor({ timeout: 180000 });
    assert.ok(await page.locator("#solverFertilizersTable tbody tr").count() > 0);
    await page.screenshot({ path: results + "/web-offline.png" });
    // Exercise a saved ordinary recipe through the real UI, not just API replay.
    const inline = await stockApi().saveRecipeData({
      name: "C8_inline_ui", liters: 1000, fertilizers: connected.fertilizers,
      water_mg_l: { Ca: 37, NH4: "Trace", Mn: "<0.01" }, osmosis_percent: 0,
    });
    await page.reload({ waitUntil: "load", timeout: 180000 });
    await ready(page);
    await page.locator("[data-shell-view='fertilizers']").click();
    await page.locator("#profileSelect").selectOption(inline.filename);
    await page.locator("#loadProfile").click();
    await page.locator("[data-shell-view='water']").click();
    await page.waitForFunction(() =>
      Number(document.querySelector('input[data-water-key="Ca"]').value) === 37
      && document.querySelector('input[data-water-key="NH4"]').value === "Trace"
      && document.querySelector('input[data-water-key="Mn"]').value === "<0.01",
      null, { timeout: 30000 });
    // Save via the product's actual calculator form, then read the persisted recipe.
    await page.locator('input[data-water-key="Ca"]').fill("39");
    await page.locator("[data-shell-view='fertilizers']").click();
    await page.locator("#profileName").fill("C8_saved_ui");
    await page.locator("#saveProfile").click();
    await page.waitForFunction(() => [...document.querySelector("#profileSelect").options]
      .some((option) => option.value === "C8_saved_ui.yml"), null, { timeout: 30000 });
    const uiSaved = await stockApi().fetchRecipeData("C8_saved_ui.yml");
    assert.equal(uiSaved.water_mg_l.Ca, 39);
    assert.equal(uiSaved.water_mg_l.NH4, "Trace");
    assert.equal(uiSaved.water_mg_l.Mn, "<0.01");
    assert.deepEqual(errors, []);
    fs.writeFileSync(results + "/web.json", JSON.stringify({ connected, offline, parity: true, ui: true }, null, 2));
    console.log("P0_WEB_COMPLETE", JSON.stringify({ connected, offline, parity: true, ui: true }));
  } finally {
    await browser.close();
  }
}

main().catch((error) => { console.error(error); process.exitCode = 1; });
