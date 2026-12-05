const assert = require("node:assert/strict");

async function assertVirtualWiredRoundtrip(page, tcpProfile) {
  const run = page.locator("#stockVirtualWiredRun");
  const channel = page.locator("#stockVirtualWiredChannel");
  const words = page.locator("#stockVirtualWiredWords");
  const output = page.locator("#stockVirtualWiredResult");
  // Select the immediate disclosure rather than its ancestor equipment panel.
  await run.locator("xpath=..").locator(":scope > summary").click();
  assert.equal(await channel.inputValue(), "main");

  async function read(transport, input, expected) {
    await words.fill(input);
    const received = page.waitForResponse(response => response.url().endsWith("/modbus/read-preview"));
    await run.click();
    const response = await received;
    assert.equal(response.status(), 200, await response.text());
    const result = await response.json();
    assert.equal(result.simulated, true);
    assert.equal(result.authorization, "not_authorized");
    assert.equal(result.live_measurement, false);
    assert.equal(result.hardware_command, false);
    assert.equal(result.raw, expected);
    assert.ok(Math.abs(result.flow_m3_h - expected / 10) < 1e-8);
    if (transport === "modbus_tcp") assert.equal(result.request_hex.slice(8), "0006070300050001");
    else assert.ok(result.request_hex.startsWith("070300050001"));
    await output.filter({ hasText: '"simulated": true' }).waitFor();
    assert.deepEqual(JSON.parse(await page.locator("#stockEquipmentProfileJson").inputValue()).wired_endpoint, undefined);
  }
  await read("modbus_tcp", "۴۲", 42);
  const language = page.locator("#languageSelect");
  const originalLocale = await language.inputValue();
  const requests = [];
  const countPreview = request => {
    if (request.url().endsWith("/modbus/read-preview")) requests.push(request.method());
  };
  page.on("request", countPreview);
  await page.locator(".rail-settings").evaluate(details => { details.open = true; });
  try {
    for (const locale of ["fa", "de", "es", "nl", "zh", "en"]) {
      await language.selectOption(locale);
      assert.equal(await words.inputValue(), "۴۲", locale + " lost register draft");
      assert.equal(await channel.inputValue(), "main");
      assert.equal(await run.isVisible(), true);
      assert.equal(await run.isDisabled(), false);
      assert.equal(await output.textContent(), "");
    }
    assert.deepEqual(requests, [], "Language change must not replay virtual register reads");
  } finally {
    await language.selectOption(originalLocale);
    page.off("request", countPreview);
  }
  await read("modbus_tcp", "۴۲", 42);
  const rtu = { ...tcpProfile, profile_id: "wired-virtual-rtu", name: "Virtual RTU", transport: "modbus_rtu" };
  await page.locator("#stockEquipmentProfileJson").fill(JSON.stringify(rtu));
  assert.equal(await run.isDisabled(), true);
  assert.equal(await output.textContent(), "");
  await page.locator("#stockEquipmentProfileSave").click();
  await page.locator("#stockEquipmentProfileStatus", { hasText: "validated and saved" }).waitFor();
  assert.equal(await channel.inputValue(), "main");
  await read("modbus_rtu", "50", 50);
  await words.fill("65536");
  await run.click();
  assert.equal(await output.textContent().then(text => text.includes("Simulated only")), true);
  await page.locator("#stockEquipmentProfile").selectOption("greenhouse-a");
  assert.equal(await run.isDisabled(), true);
  assert.equal(await output.textContent(), "");
  await page.locator("#stockEquipmentProfile").selectOption(tcpProfile.profile_id);
  assert.equal(await channel.inputValue(), "main");
  await run.locator("xpath=..").locator(":scope > summary").click();
}

async function assertLateEquipmentValidation(page, profile) {
  let release;
  let received;
  let completed;
  const blocked = new Promise((resolve) => { release = resolve; });
  const ready = new Promise((resolve) => { received = resolve; });
  const finished = new Promise((resolve) => { completed = resolve; });
  const url = "**/stock-solutions/equipment-profile/validate";
  const delayed = async (route) => {
    const response = await route.fetch();
    received();
    try { await blocked; await route.fulfill({ response }); }
    finally { completed(); }
  };
  await page.route(url, delayed);
  try {
    await page.locator("#stockEquipmentProfileJson").fill(JSON.stringify({ ...profile, revision: 2 }));
    await page.locator("#stockEquipmentProfileSave").click();
    await ready;
    await page.locator("#stockEquipmentProfile").selectOption("greenhouse-a");
    release();
    await finished;
    await page.locator("#stockEquipmentProfileSave:not([disabled])").waitFor();
    assert.equal(await page.locator("#stockEquipmentProfile").inputValue(), "greenhouse-a");
    const editor = JSON.parse(await page.locator("#stockEquipmentProfileJson").inputValue());
    assert.equal(editor.profile_id, "greenhouse-a");
  } finally {
    release();
    await page.unroute(url, delayed);
  }
}


module.exports = { assertVirtualWiredRoundtrip, assertLateEquipmentValidation };
