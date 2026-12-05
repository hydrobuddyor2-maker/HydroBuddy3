const assert = require("node:assert/strict");
const fs = require("node:fs");
const { chromium } = require("playwright");

const executablePath = process.env.HORTICALC_BROWSER_PATH || [
  "/usr/bin/google-chrome", "/usr/bin/chromium", "/usr/bin/chromium-browser",
  "C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe",
  "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe",
].find((candidate) => fs.existsSync(candidate));
const snapshotKey = "last_solution_calculated";
const selectionKey = "last_fertilizers_allowed::global";
const otherKey = "last_fertilizers_allowed::other.yml";
const backup = (key) => "horticalc.catalogue_v1_backup::" + key;

(async () => {
  const browser = await chromium.launch({ headless: true, executablePath });
  try {
    const page = await browser.newPage({ baseURL: process.env.HORTICALC_TEST_URL, viewport: { width: 1280, height: 900 } });
    const errors = [];
    page.on("pageerror", (error) => errors.push(error.message));
    await page.goto(process.env.HORTICALC_TEST_URL);
    await page.locator('#apiStatus[data-state="ready"]').waitFor();
    const rows = await (await page.request.get("/fertilizers")).json();
    const old = "KNO₃";
    const renamed = "Browser renamed potassium nitrate";
    const row = rows.find((item) => item.name === old);
    assert.ok(row.catalogue_id);
    const identifier = row.catalogue_id;
    const doses = [{ name: old, grams: 100 }];
    const planResponse = await page.request.post("/stock-solutions/plan", { data: {
      recipe: { liters: 1000, fertilizers: doses, water_mg_l: { K: 30 } },
      settings: { mode: "ab", tanks: { A: { liters: 10, factor: 100 }, B: { liters: 10, factor: 100 } }, assignments: { [old]: "A" } },
    } });
    assert.equal(planResponse.status(), 200);
    const plan = await planResponse.json();
    const snapshot = { liters: 1000, water_values: { K: 30 }, water_unit: "mg_l", osmosis_percent: 0,
      fertilizers: doses, ph_adjuster_names: [], stock_solution: plan.settings };
    await page.evaluate(({ snapshotKey, selectionKey, otherKey, snapshot, old }) => {
      globalThis.localStorage.setItem(snapshotKey, JSON.stringify(snapshot));
      globalThis.localStorage.setItem(selectionKey, JSON.stringify([old]));
      globalThis.localStorage.setItem(otherKey, JSON.stringify([old]));
    }, { snapshotKey, selectionKey, otherKey, snapshot, old });
    row.name = renamed;
    const saved = await page.request.put("/fertilizers", { data: rows });
    assert.equal(saved.status(), 200, await saved.text());
    await page.reload();
    await page.locator('#apiStatus[data-state="ready"]').waitFor();
    const savedValues = await page.evaluate(({ snapshotKey, selectionKey, otherKey, backupKeys }) =>
      Object.fromEntries([snapshotKey, selectionKey, otherKey, ...backupKeys].map((key) => [key, JSON.parse(globalThis.localStorage.getItem(key))])),
      { snapshotKey, selectionKey, otherKey, backupKeys: [backup(snapshotKey), backup(selectionKey), backup(otherKey)] });
    assert.deepEqual(savedValues[snapshotKey].fertilizers, [{ name: identifier, grams: 100 }]);
    assert.deepEqual(savedValues[snapshotKey].stock_solution.assignments, { [identifier]: "A" });
    assert.deepEqual(savedValues[selectionKey], [identifier]);
    assert.deepEqual(savedValues[otherKey], [identifier]);
    assert.deepEqual(savedValues[backup(snapshotKey)], snapshot);
    assert.deepEqual(savedValues[backup(selectionKey)], [old]);
    assert.deepEqual(savedValues[backup(otherKey)], [old]);
    await page.locator('[data-shell-view="fertilizers"]').click();
    assert.equal(await page.locator("#fertilizerSelectTable .searchable-combobox-input").first().inputValue(), renamed);
    await page.locator("#copyCalculatorResults:not([disabled])").waitFor();
    await page.locator('[data-shell-view="solver"]').click();
    assert.deepEqual(await page.locator("#solverAllowedFertilizers input:checked").evaluateAll((nodes) =>
      nodes.map((node) => node.value)), [renamed]);
    await page.locator('[data-shell-view="stocks"]').click();
    await page.locator("#stockIngredients tbody tr").first().waitFor();
    assert.equal(await page.locator('#stockIngredients select[data-material="' + renamed + '"]').inputValue(), "A");
    const resultPromise = page.waitForResponse((response) => response.url().endsWith("/stock-solutions/plan"));
    await page.locator("#updateStocks").click();
    const result = await (await resultPromise).json();
    assert.ok(result.complete, JSON.stringify(result.findings));
    assert.ok(!result.findings.some((finding) => finding.code === "material_changed"));
    await page.reload();
    await page.locator('#apiStatus[data-state="ready"]').waitFor();
    assert.deepEqual(await page.evaluate((key) => JSON.parse(globalThis.localStorage.getItem(key)), backup(snapshotKey)), snapshot);
    // A live catalogue refresh must preserve the fixed dose and its pH role.
    await page.locator('[data-shell-view="solver"]').click();
    await page.locator("#solverOverrides").evaluate((element) => { element.open = true; });
    const fixedRow = page.locator("#solverFixedTable tbody tr").filter({
      has: page.locator('button[data-ph-adjuster="' + renamed + '"]'),
    });
    await fixedRow.locator("input").fill("125");
    await fixedRow.locator("button").click();
    assert.equal(await fixedRow.locator("button").getAttribute("aria-pressed"), "true");
    await page.locator('[data-shell-view="editor"]').click();
    const nameInput = page.locator('input[data-field="name"]');
    const rowIndex = await nameInput.evaluateAll((inputs, name) =>
      inputs.find((input) => input.value === name)?.dataset.rowIndex, renamed);
    assert.ok(rowIndex !== undefined);
    const liveName = "Live renamed potassium nitrate";
    await page.locator('input[data-field="name"][data-row-index="' + rowIndex + '"]').fill(liveName);
    const refresh = page.waitForResponse((response) =>
      response.url().endsWith("/fertilizers") && response.request().method() === "GET");
    await page.locator("#fertEditorSave").click();
    assert.equal((await refresh).status(), 200);
    await page.locator('[data-shell-view="solver"]').click();
    const liveRow = page.locator("#solverFixedTable tbody tr").filter({
      has: page.locator('button[data-ph-adjuster="' + liveName + '"]'),
    });
    await liveRow.locator("button").waitFor();
    assert.equal(Number(await liveRow.locator("input").inputValue()), 125);
    assert.equal(await liveRow.locator("button").getAttribute("aria-pressed"), "true");
    // Real startup failure: two distinct references to the same material.
    const damaged = JSON.stringify({ ...savedValues[snapshotKey],
      fertilizers: [{ name: identifier, grams: 100 }, { name: liveName, grams: 100 }] });
    await page.evaluate(({ snapshotKey, damaged }) => globalThis.localStorage.setItem(snapshotKey, damaged),
      { snapshotKey, damaged });
    let acceptRecovery = false;
    const dialogs = [];
    page.on("dialog", async (dialog) => {
      dialogs.push(dialog.type());
      if (dialog.type() === "confirm" && acceptRecovery) await dialog.accept();
      else await dialog.dismiss();
    });
    await page.reload();
    await page.locator('#apiStatus[data-state="error"]').waitFor();
    assert.ok(dialogs.includes("confirm"));
    assert.equal(await page.evaluate((key) => globalThis.localStorage.getItem(key), snapshotKey), damaged);
    acceptRecovery = true;
    await page.reload();
    await page.locator('#apiStatus[data-state="error"]').waitFor();
    assert.equal(await page.evaluate((key) => globalThis.localStorage.getItem(key),
      "horticalc.catalogue_recovery::" + snapshotKey), damaged);
    assert.equal(await page.evaluate((key) => globalThis.localStorage.getItem(key), snapshotKey), null);
    await page.reload();
    await page.locator('#apiStatus[data-state="ready"]').waitFor();
    assert.deepEqual(errors, []);
  } finally { await browser.close(); }
})().catch((error) => { console.error(error); process.exitCode = 1; });
