const assert = require("node:assert/strict");

async function assertExplicitMixingControls(page) {
  const details = page.locator("#stockExplicitPoints");
  await details.locator(":scope > summary").click();
  await details.locator('[data-point-action="pointForm.addPoint"]').click();
  const point = page.locator('[data-chemistry-point="P1"]');
  const stream = point.locator('[data-chemistry-stream="0"]');
  await point.locator('[data-point-field="temperature_c"]').fill("25");
  await point.locator('[data-point-field="measured_ph"]').fill("7");
  await stream.locator('[data-point-field="solvent_kg"]').fill("1");
  await stream.locator('[data-point-field="residual_charge_eq_per_kg_water"]').fill("0");
  await stream.locator('[data-point-field="CO3-2"]').fill("0");
  const ph = point.locator('[data-point-field="measured_ph"]');
  await ph.fill("6..7");
  let unexpectedRequests = 0;
  const onRequest = request => { if (request.url().endsWith("/stock-solutions/plan")) unexpectedRequests++; };
  page.on("request", onRequest);
  try {
    await page.locator("#updateStocks").click();
    await page.locator("#stockStatus", { hasText: "Enter a valid temperature" }).waitFor();
    assert.equal(unexpectedRequests, 0);
    assert.equal(await ph.inputValue(), "6..7");
    assert.equal(await page.locator("#copyStocks").isDisabled(), true);
  } finally { page.off("request", onRequest); }
  await ph.fill("۷");
  const received = page.waitForResponse(r => r.url().endsWith("/stock-solutions/plan") && r.request().postDataJSON().settings.chemistry_points?.P1);
  await page.locator("#updateStocks").click();
  const response = await received;
  assert.equal(response.status(), 200, await response.text());
  assert.equal(response.request().postDataJSON().settings.chemistry_points.P1.measured_ph, 7);
  const body = await response.json();
  assert.ok(body.precipitation_chemistry.points.P1);
  assert.equal(body.precipitation_chemistry.basis, "explicit_local_streams_not_verified_against_recipe");
  await page.locator("#stockChemistrySummary").getByText("P1", { exact: false }).first().waitFor();
  await point.locator('[data-point-action="pointForm.removePoint"]').click();
  await page.locator("#updateStocks").click();
  await page.locator("#copyStocks:not([disabled])").waitFor();
}
module.exports = { assertExplicitMixingControls };
