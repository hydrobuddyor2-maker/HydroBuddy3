const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { chromium } = require("playwright");

const manifest = JSON.parse(fs.readFileSync(path.resolve(path.dirname(require.resolve("./greenhouse_catalogue_smoke.cjs")), "../data/greenhouse_catalogue_manifest.json"), "utf8"));
const candidates = process.platform === "win32"
  ? ["C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe", "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe"]
  : ["/usr/bin/google-chrome", "/usr/bin/chromium", "/usr/bin/chromium-browser"];
const executablePath = process.env.HORTICALC_BROWSER_PATH || candidates.find((candidate) => fs.existsSync(candidate));

(async () => {
  assert.ok(executablePath, "Chrome or Chromium is required");
  const browser = await chromium.launch({ headless: true, executablePath });
  try {
    const baseURL = process.env.HORTICALC_TEST_URL || "http://127.0.0.1:8765";
    const page = await browser.newPage({ baseURL, viewport: { width: 1280, height: 900 } });
    const errors = [];
    page.on("pageerror", (error) => errors.push(error.message));
    await page.goto(baseURL);
    await page.locator('#apiStatus[data-state="ready"]').waitFor();
    const catalogue = await (await page.request.get("/fertilizers")).json();
    assert.deepEqual(catalogue.map(({ name }) => name).sort(), [...manifest.fertilizers].sort());
    await page.locator('[data-shell-view="solver"]').click();
    assert.deepEqual(await page.locator("#solverAllowedFertilizers input").evaluateAll((nodes) =>
      nodes.map((node) => node.value).sort()), [...manifest.fertilizers].sort());
    await page.locator('#solverTargetsTable input[data-target-key="K"]').fill("100");
    await page.locator('[data-shell-view="water"]').click();
    await page.locator('[data-water-key="K"]').fill("30");
    await page.locator('[data-shell-view="solver"]').click();
    const recommended = page.waitForResponse((response) => response.url().endsWith("/solve/recommend"));
    await page.locator("#solverRecommend").click();
    const recommendedResponse = await recommended;
    assert.equal(recommendedResponse.status(), 200);
    const proposal = await recommendedResponse.json();
    assert.equal(proposal.result.nutrient_diagnostics.elements.K.net_need_mg_per_l, 70);
    assert.ok(proposal.recommended_names.length);
    await page.waitForFunction(() => document.querySelector("#solverRecommendationStatus").textContent.includes("Editable proposal"));
    assert.deepEqual(await page.locator("#solverAllowedFertilizers input:checked").evaluateAll((nodes) =>
      nodes.map((node) => node.value).sort()), [...proposal.recommended_names].sort());
    // The verified direct proposal must reach the calculator and persist the
    // exact screened delivery mode, not merely display a result.
    assert.equal(proposal.delivery_checks.can_apply, true, JSON.stringify(proposal.delivery_checks));
    await page.locator("#applySolverToCalculatorInline:not([disabled])").click();
    await page.locator("#copyCalculatorResults:not([disabled])").waitFor();
    await page.locator("#calculateBtn").click();
    await page.waitForFunction(() => {
      const snapshot = JSON.parse(globalThis.localStorage.getItem("last_solution_calculated") || "null");
      return snapshot?.stock_solution?.mode === "direct" && snapshot?.fertilizers?.length > 0;
    });
    const applied = await page.evaluate(() => JSON.parse(globalThis.localStorage.getItem("last_solution_calculated")));
    const idByName = new Map(catalogue.map((row) => [row.name, row.catalogue_id || row.name]));
    assert.deepEqual(applied.fertilizers, proposal.result.fertilizers.map(({ name, grams }) => ({
      name: idByName.get(name), grams,
    })));
    assert.deepEqual(applied.stock_solution.source_water.mg_per_l, proposal.delivery_plan.settings.source_water.mg_per_l);
    await page.locator('[data-shell-view="solver"]').click();
    await page.locator("#solverAllowedClear").click();
    assert.equal(await page.locator("#solverAllowedFertilizers input:checked").count(), 0);
    const firstAuto = page.waitForResponse((response) => response.url().endsWith("/solve/recommend"));
    await page.locator("#solverAutoRecommend").check();
    assert.equal((await firstAuto).status(), 200);
    await page.locator('[data-shell-view="water"]').click();
    const changedWater = page.waitForResponse((response) => response.url().endsWith("/solve/recommend")
      && response.request().postDataJSON().water_profile.mg_per_l.K === 40);
    await page.locator('[data-water-key="K"]').fill("40");
    const changedResponse = await changedWater;
    assert.equal(changedResponse.status(), 200);
    assert.equal((await changedResponse.json()).result.nutrient_diagnostics.elements.K.net_need_mg_per_l, 60);
    await page.locator('[data-shell-view="solver"]').click();
    await page.locator("#solverAutoRecommend").uncheck();
    await page.locator('[data-shell-view="fertilizers"]').click();
    await page.locator("#profileSelect").selectOption("reference_calcinit_epso_top_1g_per_l_each.yml");
    await page.locator("#loadProfile").click();
    await page.waitForFunction(() => Array.from(document.querySelectorAll("#fertilizerSelectTable .searchable-combobox-input"))
      .map((input) => input.value).join("|") === "Yara Tera CALCINIT|K+S EPSO Top Bittersalz 16-39");
    await page.locator("#copyCalculatorResults:not([disabled])").waitFor();
    await page.locator('[data-shell-view="stocks"]').click();
    await page.locator("#stockIngredients tbody tr").first().waitFor();
    await page.locator("#stockDeliveryMode").selectOption("multi");
    await page.locator("#stockTankCount").selectOption("12");
    await page.locator('#stockIngredients select[data-material="Yara Tera CALCINIT"]').selectOption("A");
    await page.locator('#stockIngredients select[data-material="K+S EPSO Top Bittersalz 16-39"]').selectOption("L");
    const planned = page.waitForResponse((response) =>
      response.url().endsWith("/stock-solutions/plan") && Object.keys(response.request().postDataJSON().settings.tanks).length === 12);
    await page.locator("#updateStocks").click();
    const response = await planned;
    assert.equal(response.status(), 200);
    const plan = await response.json();
    assert.ok(plan.complete, JSON.stringify(plan.findings));
    assert.deepEqual(Object.keys(plan.settings.tanks), "ABCDEFGHIJKL".split(""));
    assert.deepEqual(plan.tanks.map(({ id }) => id).sort(), ["A", "L"]);
    assert.ok(Math.abs(plan.final_solution.fertilizer_elements_mg_per_l.N_total - 155) < 1e-8);
    await page.locator('[data-shell-view="editor"]').click();
    await page.locator("#fertLabelPanel summary").click();
    await page.locator("#fertLabelFamily").selectOption("potassium_nitrate");
    await page.locator("#fertLabelTemplate").selectOption("KNO₃");
    await page.locator("#fertLabelName").fill("Browser grower nitrate");
    await page.locator("#fertLabelSource").fill("Bag lot browser");
    await page.locator('#fertLabelValues label:has(select option[value="NO3"]:checked) input').fill("13.2");
    await page.locator('#fertLabelValues label:has(select option[value="K2O"]:checked) input').fill("45");
    const saveLabel = page.waitForResponse((reply) => reply.url().endsWith("/fertilizers") && reply.request().method() === "PUT");
    await page.locator("#fertLabelSave").click();
    assert.equal((await saveLabel).status(), 200);
    await page.waitForFunction(() => Array.from(document.querySelectorAll('#fertilizerEditorTable input[data-field="name"]'))
      .some((input) => input.value === "Browser grower nitrate"));
    const customCatalogue = await (await page.request.get("/fertilizers")).json();
    try {
      const custom = customCatalogue.find(({ name }) => name === "Browser grower nitrate");
      assert.ok(custom);
      assert.equal(custom.family_id, "potassium_nitrate");
      assert.equal(custom.comp.NO3, 0.132);
      assert.equal(custom.comp.K2O, 0.45);
      assert.equal(custom.chemistry_identity, null);
      assert.equal(custom.solubility_evidence.status, "not_checked");
    } finally {
      assert.equal((await page.request.put("/fertilizers", { data: catalogue })).status(), 200);
    }
    assert.deepEqual(errors, []);
  } finally {
    await browser.close();
  }
})().catch((error) => { console.error(error); process.exitCode = 1; });
