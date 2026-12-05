const assert = require("node:assert/strict");
const { assertAcidFeedbackReview } = require("./acid_feedback_smoke.cjs");
const fs = require("node:fs");
const { chromium } = require("playwright");

const candidates = process.platform === "win32"
  ? ["C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe", "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe"]
  : ["/usr/bin/google-chrome", "/usr/bin/chromium", "/usr/bin/chromium-browser"];
const executablePath = process.env.HORTICALC_BROWSER_PATH || candidates.find(candidate => fs.existsSync(candidate));

(async () => {
  assert.ok(executablePath);
  const browser = await chromium.launch({ headless: true, executablePath });
  try {
    const page = await browser.newPage({ viewport: { width: 1280, height: 900 } });
    const errors = [];
    page.on("pageerror", error => errors.push(error.message));
    await page.goto(process.env.HORTICALC_TEST_URL);
    await page.locator('#apiStatus[data-state="ready"]').waitFor();
    await page.locator('[data-shell-view="solver"]').click();
    await page.locator('#solverTargetsTable input[data-target-key="K"]').fill("100");
    await page.locator('[data-shell-view="water"]').click();
    await page.locator('[data-water-key="K"]').fill("30");
    await page.locator('[data-shell-view="solver"]').click();
    const recommended = page.waitForResponse(response => response.url().endsWith("/solve/recommend"));
    await page.locator("#solverRecommend").click();
    const response = await recommended;
    assert.equal(response.status(), 200);
    assert.equal((await response.json()).delivery_checks.can_apply, true);
    await page.locator("#applySolverToCalculatorInline:not([disabled])").click();
    await page.locator("#copyCalculatorResults:not([disabled])").waitFor();
    await page.locator('[data-shell-view="stocks"]').click();
    await page.locator("#stockDeliveryMode").selectOption("direct");
    await page.locator('[data-acid-water-field="measured_ph"]').fill("7.5");
    await page.locator('[data-acid-water-field="alkalinity_mg_l_as_caco3"]').fill("120");
    await page.locator('fieldset:has([data-acid-field="target_ph"]) > select').first().selectOption("HNO3");
    await page.locator('[data-acid-field="target_ph"]').fill("5.8");
    await page.locator('[data-acid-field="concentration_wt_percent"]').fill("38");
    await page.locator('[data-acid-field="density_g_ml"]').fill("1.2335");
    const acidChoice = page.locator('fieldset:has([data-acid-field="target_ph"]) > select').first();
    await acidChoice.selectOption("H2SO4");
    assert.equal(await page.locator('[data-acid-field="concentration_wt_percent"]').inputValue(), "");
    assert.equal(await page.locator('[data-acid-field="density_g_ml"]').inputValue(), "");
    assert.equal(await page.locator('[data-acid-field="target_ph"]').inputValue(), "5.8");
    await acidChoice.selectOption("HNO3");
    await page.locator('[data-acid-field="concentration_wt_percent"]').fill("38");
    await page.locator('[data-acid-field="density_g_ml"]').fill("1.2335");
    const planned = page.waitForResponse(r => r.url().endsWith("/stock-solutions/plan")
      && r.request().postDataJSON().settings.irrigation_acid?.target_ph === 5.8);
    await page.locator("#updateStocks").click();
    const planResponse = await planned;
    assert.equal(planResponse.status(), 200);
    const plan = await planResponse.json();
    assert.equal(plan.delivery.irrigation_acid.status, "estimated");
    assert.ok(plan.delivery.irrigation_acid.delivered_product_ml > 0);
    assert.ok(Math.abs(plan.delivery.irrigation_acid.water_alkalinity_mg_l_as_caco3 - 120) < 1e-6);
    await page.locator("#stockPreparationSummary", { hasText: "Estimated product per m³ of treated water" }).waitFor();
    await page.locator("#stockConfirmManualAcidDoses").waitFor();
    await page.context().grantPermissions(["clipboard-read", "clipboard-write"]);
    await page.locator("#copyStocks").click();
    await page.waitForFunction(async () => (await globalThis.navigator.clipboard.readText()).includes("HNO3"));
    const sheet = await page.evaluate(() => globalThis.navigator.clipboard.readText());
    assert.match(sheet, /Remaining need/);
    assert.match(sheet, /Initial water alkalinity used: 120 mg\/L as CaCO3/);
    assert.match(sheet, /Estimated product per m³ of treated water/);
    assert.match(sheet, /Do not add the estimated dose twice/);
    const solved = page.waitForResponse(r => r.url().endsWith("/solve") && r.request().postDataJSON().ph_adjuster_names?.length);
    await page.locator("#stockConfirmManualAcidDoses").click();
    const solvedResponse = await solved;
    assert.equal(solvedResponse.status(), 200);
    const result = await solvedResponse.json();
    assert.equal(result.delivery_plan.settings.irrigation_acid.chemical, "HNO3");
    assert.equal(result.delivery_plan.delivery.acid_accounting.requires_review, false);
    await assertAcidFeedbackReview(page, result.delivery_plan.delivery.acid_receipt.product_name);
    const { exerciseAcidSessionSafety } = await import("./p0_stock_parity.mjs");
    const runtimeApi = Object.fromEntries(["registerAcidProducts", "planStocks", "validateEquipmentProfile",
      "saveRecipeData", "fetchRecipeData"].map(method => [method, payload => page.evaluate(async ({ method, payload }) =>
        (await import("/app/api.js"))[method](payload), { method, payload })]));
    assert.equal((await exerciseAcidSessionSafety(runtimeApi, "C16_HTTP")).restored_receipt, true);
    console.log("C16.7 HTTP runtime acceptance passed.");
    assert.deepEqual(errors, []);
  } finally {
    await browser.close();
  }
})().catch(error => { console.error(error); process.exitCode = 1; });
