const assert = require("node:assert/strict");

async function assertWaterAlkalinity(page, dialogs, calculationReady) {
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
  assert.equal(helperResult.water_blend.alkalinity_basis, "titrated_alkalinity_as_bicarbonate_equivalent");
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
}

module.exports = { assertWaterAlkalinity };
