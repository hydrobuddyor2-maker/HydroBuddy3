const assert = require("node:assert/strict");
const { copyResultText } = require("./stock_copy_smoke.cjs");
const fs = require("node:fs");
const { URL } = require("node:url");
const { chromium } = require("playwright");

const candidates = process.platform === "win32"
  ? ["C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe", "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe"]
  : ["/usr/bin/google-chrome", "/usr/bin/chromium", "/usr/bin/chromium-browser"];
const executablePath = process.env.HORTICALC_BROWSER_PATH || candidates.find(candidate => fs.existsSync(candidate));
const baseUrl = process.env.HORTICALC_TEST_URL || "http://127.0.0.1:8765";

async function downloadText(page, selector) {
  const pending = page.waitForEvent("download");
  await page.locator(selector).click();
  const file = await pending;
  return fs.readFileSync(await file.path(), "utf8");
}

async function targets(page) {
  return page.locator("#solverTargetsTable tbody input").evaluateAll(inputs => inputs.map(input => input.value));
}

async function verifyWaterLab(page) {
  await page.locator("[data-shell-view='water']").click();
  const nutritionCalcium = page.locator("#waterValuesTable [data-water-key='Ca']");
  const originalCalcium = await nutritionCalcium.inputValue();
  await page.locator("#openWaterTest").click();
  const calcium = page.locator("#waterLabMeasure-Ca");
  await calcium.fill("۸۰");
  await page.locator("#waterLabName").fill("Irrigation sample");
  await page.locator("#waterLabUse").selectOption("surface");
  await page.locator("#waterLabMeasure-ECw").fill("1.2");
  await page.locator("#waterLabMeasure-Cd").fill("0.02");
  await page.locator("#waterLabMeasure-B").fill("<0.1");
  await page.locator("#waterLabInterpret").click();
  await page.locator("#waterLabReportDownload:not([disabled])").waitFor();
  const report = await downloadText(page, "#waterLabReportDownload");
  assert.match(report, /Irrigation sample/);
  assert.match(report, /1\.2 dS\/m/);
  assert.match(report, /0\.02 mg\/L/);
  assert.match(report, /0\.01 mg\/L/);
  assert.match(report, /<0\.1/);
  assert.match(report, /fao\.org/);
  await page.evaluate(() => {
    globalThis.print = () => {
      document.body.dataset.waterPrint = document.querySelector("#sciencePrintableSheet").textContent;
      globalThis.dispatchEvent(new globalThis.Event("afterprint"));
    };
  });
  await page.locator("#waterLabReportPrint").click();
  assert.match(await page.locator("body").getAttribute("data-water-print"), /Irrigation sample/);
  await page.locator("#waterLabSave").click();
  await page.locator("#waterLabReset").click();
  assert.equal(await calcium.inputValue(), "");
  assert.equal(await page.locator("#waterLabReportDownload").isDisabled(), true);
  await page.locator("#waterLabSamples").selectOption("0");
  await page.locator("#waterLabLoad").click();
  await page.locator("#waterLabReportDownload:not([disabled])").waitFor();
  assert.equal(await calcium.inputValue(), "80");
  await page.locator("#waterLabDelete").click();
  assert.equal(await page.locator("#waterLabSamples option").count(), 1);
  await page.locator("[data-shell-view='water']").click();
  assert.equal(await nutritionCalcium.inputValue(), originalCalcium);
}

async function verifySoil(page) {
  await page.locator("#openSoilTest").click();
  const field = page.locator('#soilMeasurements input[aria-label="P"]');
  await field.waitFor();
  assert.equal(await page.locator("#soilNutritionEnabled").isChecked(), false);
  assert.equal(await page.locator("#soilReference").inputValue(), "iran_lab_general");
  assert.equal(await page.locator("#soilReference").isVisible(), false);
  await page.locator("#soilCrop").fill("pepper");
  await page.locator("#soilStage").fill("fruiting");
  await page.locator("#soilDepthStart").fill("0");
  await page.locator("#soilDepthEnd").fill("30");
  await field.fill("5");
  await page.locator('#soilMeasurements tr:has(input[aria-label="P"]) select').selectOption("olsen");
  await page.locator("#soilCalculate").click();
  await page.locator("#soilReportDownload:not([disabled])").waitFor();
  assert.match(await downloadText(page, "#soilReportDownload"), /5 mg\/kg_dry_soil/);
  assert.equal(await page.locator("#soilReportPrint").isEnabled(), true);
  await page.locator("#soilSampleName").fill("Soil acceptance sample");
  await page.locator("#soilSampleSave").click();
  await page.locator("#soilReset").click();
  assert.equal(await field.inputValue(), "");
  await page.locator("#soilSavedSample").selectOption("0");
  await page.locator("#soilSampleLoad").click();
  await page.locator("#soilReportDownload:not([disabled])").waitFor();
  assert.equal(await field.inputValue(), "5");
  assert.equal(await page.locator("#soilCrop").inputValue(), "pepper");
  assert.equal(await page.locator("#soilDepthEnd").inputValue(), "30");
  assert.equal(await page.locator('#soilMeasurements tr:has(input[aria-label="P"]) select').inputValue(), "olsen");
  page.once("dialog", dialog => dialog.accept());
  await page.locator("#soilSampleDelete").click();
  assert.equal(await page.locator("#soilSavedSample option").count(), 1);
  await page.locator("#soilNutritionEnabled").check();
  await page.locator("[data-shell-view='solver']").click();
  await page.locator("#solverSoilContext").waitFor();
  assert.match(await page.locator("#solverSoilContextRows").innerText(), /5 mg\/kg_dry_soil/);
  await page.locator("#openSoilTest").click();
  await page.locator("#soilNutritionEnabled").uncheck();
  await page.locator("[data-shell-view='solver']").click();
  assert.equal(await page.locator("#solverSoilContext").isVisible(), false);
  await page.locator("#openSoilTest").click();
  assert.equal(await page.locator("#soilReportDownload").isEnabled(), true);
  await page.locator("#soilNutritionEnabled").check();
  await field.fill("6");
  assert.equal(await page.locator("#soilReportDownload").isDisabled(), true);
  await page.locator("[data-shell-view='solver']").click();
  assert.equal(await page.locator("#solverSoilContext").isVisible(), false);
  await page.locator("#openSoilTest").click();
  await page.locator("#soilReset").click();
  assert.equal(await field.inputValue(), "");
}

async function verifyTissue(page) {
  await page.locator("#openPlantTissue").click();
  await page.locator('#tissueProfile option[value^="f:"]').first().waitFor({ state: "attached" });
  assert.equal(await page.locator("#tissueNutritionEnabled").isChecked(), false);
  await page.locator("#tissueMode").selectOption("diagnosis");
  await page.locator("#tissueDiagnosisReference").selectOption("pepper_veg");
  await page.locator("#tissueSampleMatch").check();
  const field = page.locator('[data-tissue-element="N"]');
  await field.fill("2");
  await page.locator("#tissueCalculate").click();
  await page.locator("#tissueReportDownload:not([disabled])").waitFor();
  assert.match(await downloadText(page, "#tissueReportDownload"), /DRIS/);
  await page.locator("#tissueDiagnosisName").fill("Acceptance sample");
  await page.locator("#tissueDiagnosisSave").click();
  await page.locator("#tissueNutritionEnabled").check();
  await page.locator("#tissueReset").click();
  assert.equal(await page.locator("#tissueNutritionEnabled").isChecked(), false);
  assert.equal(await field.inputValue(), "");
  await page.locator("#tissueSavedDiagnosis").selectOption("0");
  await page.locator("#tissueNutritionEnabled").check();
  await page.locator("#tissueDiagnosisLoad").click();
  assert.equal(await page.locator("#tissueNutritionEnabled").isChecked(), false);
  await page.locator("#tissueReportDownload:not([disabled])").waitFor();
  assert.equal(await field.inputValue(), "2");
  assert.equal(await page.locator("#tissueSampleMatch").isChecked(), true);
  assert.equal(await page.locator("#tissueDiagnosisName").inputValue(), "Acceptance sample");
  page.once("dialog", dialog => dialog.accept());
  await page.locator("#tissueDiagnosisDelete").click();
  assert.equal(await page.locator("#tissueSavedDiagnosis option").count(), 1);
  assert.equal(await page.locator("#tissueReportPrint").isEnabled(), true);
  await page.locator("#tissueNutritionEnabled").check();
  await page.locator("[data-shell-view='solver']").click();
  await page.locator("#solverTissueContext").waitFor();
  assert.match(await page.locator("#solverTissueContextRows").innerText(), /pepper_veg/);
  await page.locator("#openPlantTissue").click();
  await page.locator("#tissueNutritionEnabled").uncheck();
  await page.locator("[data-shell-view='solver']").click();
  assert.equal(await page.locator("#solverTissueContext").isVisible(), false);
  await page.locator("#openPlantTissue").click();
  assert.equal(await page.locator("#tissueReportDownload").isEnabled(), true);
  await page.locator("#tissueNutritionEnabled").check();
  await field.fill("3");
  assert.equal(await page.locator("#tissueReportDownload").isDisabled(), true);
  await page.locator("[data-shell-view='solver']").click();
  assert.equal(await page.locator("#solverTissueContext").isVisible(), false);
  await page.locator("#openPlantTissue").click();
  await page.locator("#tissueMode").selectOption("tissue");
  await page.locator("#tissueProfile").selectOption("f:0");
  assert.ok(await page.locator('[data-tissue-element="N"]').inputValue());
  await page.locator("#tissueWue").fill("3");
  const baselineTargets = await targets(page);
  await page.locator('[data-tissue-element="N"]').fill("4");
  await page.locator('[data-tissue-element="K"]').fill("2");
  await page.locator('[data-tissue-element="Fe"]').fill("");
  await page.locator("#tissueNutritionEnabled").check();
  await page.locator("#tissueCalculate").click();
  await page.locator("#tissueReportDownload:not([disabled])").waitFor();
  assert.match(await downloadText(page, "#tissueReportDownload"), /WUE/);
  await page.locator("[data-shell-view='solver']").click();
  assert.equal(await page.locator('[data-target-key="N_total"]').inputValue(), "120");
  assert.equal(await page.locator('[data-target-key="K"]').inputValue(), "60");
  assert.equal(await page.locator('[data-target-key="Fe"]').inputValue(), "");
  assert.equal(await page.locator('[data-target-key="N_NO3"]').inputValue(), "");
  assert.equal(await page.locator('[data-target-key="K"]').isDisabled(), true);
  await page.locator("#solverAllowedClear").click();
  await page.locator('#solverAllowedFertilizers input[value="KNO₃"]').check();
  const wueResponse = page.waitForResponse(response => new URL(response.url()).pathname === "/solve" && response.request().method() === "POST");
  await page.locator("#solveBtn").click();
  const solved = await wueResponse;
  assert.equal(solved.status(), 200, await solved.text());
  assert.equal(solved.request().postDataJSON().tissue_wue.wue_g_dry_per_l, 3);
  assert.equal(solved.request().postDataJSON().targets.N_total, 120);
  assert.equal(solved.request().postDataJSON().targets.K, 60);
  assert.equal((await solved.json()).nutrient_diagnostics.tissue_wue_draft.field_use_approved, false);
  await page.locator("#copySolverResults:not([disabled])").waitFor();
  assert.equal(await page.locator("#applySolverToCalculatorInline").isDisabled(), true);
  assert.equal(await page.locator("#makeSolverStocks").isDisabled(), true);
  await page.locator("#openPlantTissue").click();
  await page.locator("#tissueNutritionEnabled").uncheck();
  assert.equal(await page.locator("#tissueReportDownload").isEnabled(), true);
  await page.locator("[data-shell-view='solver']").click();
  assert.deepEqual(await targets(page), baselineTargets);
  assert.equal(await page.locator("#copySolverResults").isDisabled(), true);
  await page.locator("#openPlantTissue").click();
  await page.locator("#tissueReset").click();
  assert.equal(await page.locator("#tissueReportDownload").isDisabled(), true);
}

async function copyNutritionReport(page) {
  const confirmation = page.locator("#copySolverResultsStatus", { hasText: "Copied" });
  return copyResultText(page, "#copySolverResults", { confirmation, normalize: false });
}

async function solveLinkedReport(page) {
  const pending = page.waitForResponse(response => new URL(response.url()).pathname === "/solve" && response.request().method() === "POST");
  await page.locator("#solveBtn").click();
  const response = await pending;
  assert.equal(response.status(), 200, await response.text());
  await page.locator("#copySolverResults:not([disabled])").waitFor();
  return response;
}

async function verifyCombinedNutritionReport(page) {
  await page.context().grantPermissions(["clipboard-read", "clipboard-write"]);
  await page.locator("#openSoilTest").click();
  const phosphorus = page.locator('#soilMeasurements input[aria-label="P"]');
  await phosphorus.waitFor();
  await page.locator("#soilCrop").fill("pepper");
  await page.locator("#soilStage").fill("fruiting");
  await page.locator("#soilDepthStart").fill("0");
  await page.locator("#soilDepthEnd").fill("30");
  await phosphorus.fill("5");
  await page.locator('#soilMeasurements tr:has(input[aria-label="P"]) select').selectOption("olsen");
  await page.locator("#soilNutritionEnabled").check();
  await page.locator("#soilCalculate").click();
  await page.locator("#soilReportDownload:not([disabled])").waitFor();
  await page.locator("#openPlantTissue").click();
  await page.locator("#tissueMode").selectOption("diagnosis");
  await page.locator("#tissueDiagnosisReference").selectOption("pepper_veg");
  await page.locator("#tissueSampleMatch").check();
  await page.locator('[data-tissue-element="N"]').fill("2");
  await page.locator("#tissueNutritionEnabled").check();
  await page.locator("#tissueCalculate").click();
  await page.locator("#tissueReportDownload:not([disabled])").waitFor();
  await page.locator("[data-shell-view='solver']").click();
  await page.locator("#solverSoilContext").waitFor();
  await page.locator("#solverTissueContext").waitFor();
  const advanced = page.locator("details.solver-advanced-config");
  if ((await advanced.getAttribute("open")) === null) {
    await advanced.locator("summary").click();
  }
  await page.locator("#solverAutoApply").uncheck();
  await page.locator("#solverAutoRecommend").uncheck();
  await page.locator('[data-target-key="K"]').fill("50");
  await page.locator('[data-target-key="N_total"]').fill("100");
  await page.locator('[data-target-key="P"]').fill("20");
  await page.locator("#solverAllowedClear").click();
  await page.locator('#solverAllowedFertilizers input[value="KNO₃"]').check();
  const response = await solveLinkedReport(page);
  assert.ok(response.request().postDataJSON().lab_context.soil);
  assert.ok(response.request().postDataJSON().lab_context.tissue);
  const review = (await response.json()).nutrient_diagnostics.lab_priority_review;
  assert.equal(review.soil_linked, true);
  assert.equal(review.tissue_linked, true);
  assert.equal(review.field_use_approved, false);
  let report = await copyNutritionReport(page);
  assert.match(report, /5 mg\/kg_dry_soil/);
  assert.match(report, /pepper_veg/);
  await page.locator("#openSoilTest").click();
  await page.locator("#soilNutritionEnabled").uncheck();
  assert.equal(await page.locator("#soilReportDownload").isEnabled(), true);
  await page.locator("[data-shell-view='solver']").click();
  const tissueOnly = await solveLinkedReport(page);
  assert.equal(tissueOnly.request().postDataJSON().lab_context.soil, undefined);
  assert.equal((await tissueOnly.json()).nutrient_diagnostics.lab_priority_review.tissue_linked, true);
  report = await copyNutritionReport(page);
  assert.doesNotMatch(report, /5 mg\/kg_dry_soil/);
  assert.match(report, /pepper_veg/);
  await page.locator("#openPlantTissue").click();
  await page.locator("#tissueNutritionEnabled").uncheck();
  assert.equal(await page.locator("#tissueReportDownload").isEnabled(), true);
  await page.locator("[data-shell-view='solver']").click();
  const disconnected = await solveLinkedReport(page);
  assert.equal(disconnected.request().postDataJSON().lab_context, undefined);
  assert.equal((await disconnected.json()).nutrient_diagnostics.lab_priority_review, undefined);
  report = await copyNutritionReport(page);
  assert.doesNotMatch(report, /pepper_veg|5 mg\/kg_dry_soil/);
  await page.locator("#openSoilTest").click();
  await page.locator("#soilReset").click();
  await page.locator("#openPlantTissue").click();
  await page.locator("#tissueReset").click();
}

async function verifyClimateClipboard(page) {
  await page.locator("#languageSelect").selectOption("en");
  await page.locator("#openClimate").click();
  await page.locator('#climateFields input[aria-label="air_temp_c"]').fill("25");
  await page.locator('#climateFields input[aria-label="rh_percent"]').fill("70");
  await page.locator('#climateFields input[aria-label="leaf_temp_c"]').fill("23");
  await page.locator("#climateCalculate").click();
  await page.locator("#climateCopy:not([disabled])").waitFor();
  const nativeText = await copyResultText(page, "#climateCopy", { contains: "Agrinest NutriLab" });
  assert.match(nativeText, /0\.592/);
  const textareaCount = await page.locator("#climateDialog textarea").count();
  const clipboard = await page.evaluateHandle(() => globalThis.navigator.clipboard);
  await clipboard.evaluate(device => device.writeText(""));
  try {
    // Exercise the real browser's fallback selection and copy in a modal,
    // without replacing execCommand or generating a fake clipboard result.
    await page.evaluate(() => Object.defineProperty(globalThis.navigator, "clipboard", { configurable: true, value: undefined }));
    await page.locator("#climateCopy").click();
    const copied = await clipboard.evaluate(device => device.readText());
    assert.equal(copied.replace(/\r\n?/g, "\n"), nativeText);
    assert.equal(await page.locator("#climateDialog textarea").count(), textareaCount);
  } finally {
    await page.evaluate(() => { delete globalThis.navigator.clipboard; });
    await clipboard.dispose();
  }
  await page.keyboard.press("Escape");
}

(async () => {
  if (!executablePath) throw new Error("Chrome or Chromium is required");
  const browser = await chromium.launch({ headless: true, executablePath });
  const page = await browser.newPage({ viewport: { width: 1280, height: 900 }, acceptDownloads: true });
  const errors = [];
  page.on("pageerror", error => errors.push(String(error)));
  try {
    await page.goto(baseUrl, { waitUntil: "networkidle" });
    await page.locator("[data-shell-view='solver']").click();
    const before = await targets(page);
    await verifyWaterLab(page);
    await verifySoil(page);
    await verifyTissue(page);
    await page.locator("[data-shell-view='solver']").click();
    assert.deepEqual(await targets(page), before);
    await verifyCombinedNutritionReport(page);
    for (const width of [390, 1440]) {
      await page.setViewportSize({ width, height: 900 });
      await page.locator("#openWaterTest").click();
      assert.equal(await page.locator("#waterLab").isVisible(), true);
      assert.equal(await page.locator("#soilTestDialog").isVisible(), false);
      await page.locator("#openSoilTest").click();
      assert.equal(await page.locator("#waterLab").isVisible(), false);
      assert.equal(await page.locator("#soilTestDialog").isVisible(), true);
      assert.equal(await page.locator("#plantTissueDialog").isVisible(), false);
      await page.locator("#openPlantTissue").click();
      assert.equal(await page.locator("#plantTissueDialog").isVisible(), true);
      assert.equal(await page.locator("#soilTestDialog").isVisible(), false);
    }
    await page.locator(".rail-settings").evaluate(element => { element.open = true; });
    const translated = new Set();
    for (const locale of ["en", "fa", "de", "es", "nl", "zh"]) {
      await page.locator("#languageSelect").selectOption(locale);
      await page.waitForFunction(value => document.documentElement.lang === value, locale);
      const label = await page.locator("#tissueReportDownload").innerText();
      assert.ok(label && label !== "tissue.reportDownload");
      translated.add(label);
      const ref = page.locator('#tissueDiagnosisReference option[value="uaf_potato_early"]');
      assert.ok(await ref.textContent());
      if (locale === "de") assert.match(await ref.textContent(), /30,48 cm/);
      assert.equal(await page.locator("html").getAttribute("dir"), locale === "fa" ? "rtl" : "ltr");
    }
    assert.equal(translated.size, 6);
    await page.locator("#languageSelect").selectOption("de");
    await page.locator("#openSoilTest").click();
    const phosphorus = page.locator('#soilMeasurements input[aria-label="P"]');
    await phosphorus.fill("5");
    await page.locator('#soilMeasurements tr:has(input[aria-label="P"]) select').selectOption("olsen");
    await page.locator("#soilCalculate").click();
    await page.locator("#soilReportDownload:not([disabled])").waitFor();
    assert.match(await downloadText(page, "#soilReportDownload"), /Phosphordüngung nach Pflanzenbedarf planen/);
    await verifyClimateClipboard(page);
    assert.deepEqual(errors, []);
  } finally { await browser.close(); }
})().catch(error => { console.error(error); process.exitCode = 1; });
