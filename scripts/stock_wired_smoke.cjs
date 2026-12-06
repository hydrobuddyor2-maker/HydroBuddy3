const assert = require("node:assert/strict");
const { copyResultText } = require("./stock_copy_smoke.cjs");
const net = require("node:net");
const { Buffer } = require("node:buffer");
const { assertVirtualWiredRoundtrip, assertLateEquipmentValidation } = require("./virtual_wired_smoke.cjs");

async function assertWiredConnection(page) {
  const requests = [];
  let monitorSequence = 0;
  const server = net.createServer((socket) => {
    let frame = Buffer.alloc(0);
    socket.on("data", (chunk) => {
      frame = Buffer.concat([frame, chunk]);
      if (frame.length < 12) return;
      requests.push(frame.toString("hex"));
      const address = frame.readUInt16BE(8);
      const quantity = frame.readUInt16BE(10);
      if (address === 10 && quantity === 7) {
        monitorSequence += 1;
        const sample = Buffer.alloc(14);
        sample.writeUInt16BE(1, 0);
        sample.writeUInt16BE(monitorSequence, 2);
        sample.writeBigUInt64BE(BigInt(Date.now() - 10), 4);
        sample.writeUInt16BE(42, 12);
        socket.end(Buffer.concat([frame.subarray(0, 4), Buffer.from([0, 17, 7, 3, 14]), sample]));
      } else {
        socket.end(Buffer.concat([frame.subarray(0, 4), Buffer.from("0005070302002a", "hex")]));
      }
    });
  });
  await new Promise((resolve, reject) => {
    server.once("error", reject);
    server.listen(0, "127.0.0.1", resolve);
  });
  try {
    const profile = { profile_id: "wired-browser", name: "Wired browser", revision: 1, transport: "modbus_tcp",
      flowmeters: { main: { raw_unit: "register", raw_low: 0, raw_high: 100, flow_low_m3_h: 0, flow_high_m3_h: 10 } },
      modbus_read: { unit_id: 7, meters: { main: { address: 5, function: 3, encoding: "uint16", scale: 1 } } } };
    await page.locator("#stockEquipmentProfileJson").fill(JSON.stringify(profile));
    await page.locator("#stockEquipmentProfileSave").click();
    await page.locator("#stockEquipmentProfileStatus", { hasText: "validated and saved" }).waitFor();
    await assertVirtualWiredRoundtrip(page, profile);
    assert.equal(requests.length, 0, "Virtual tests must not access the wired server");
    await page.locator("#stockWired-host").fill("127.0.0.1");
    await page.locator("#stockWired-port").fill(String(server.address().port));
    await page.locator("#stockWired-timeout_s").fill("1");
    await page.locator("#stockWired-scan_timeout_s").fill("۷");
    await page.locator(".rail-settings").evaluate((element) => { element.open = true; });
    for (const locale of ["fa", "en"]) {
      await page.locator("#languageSelect").selectOption(locale);
      assert.equal(await page.locator("#stockWired-host").inputValue(), "127.0.0.1");
      assert.equal(await page.locator("#stockWired-port").inputValue(), String(server.address().port));
      assert.equal(await page.locator("#stockWired-scan_timeout_s").inputValue(), "۷");
      assert.equal(requests.length, 0, "Changing language must not send a wired probe");
    }
    assert.equal(await page.locator("#stockWired-unit_id").inputValue(), "7");
    await page.locator("#stockInjectionCalculate").click();
    assert.equal(await page.locator("#stockInjectionCopyJson").count(), 0);
    const received = page.waitForResponse((response) => response.url().endsWith("/modbus/connection-probe"));
    await page.locator("#stockWiredProbe").click();
    const response = await received;
    assert.equal(response.status(), 200);
    const result = await response.json();
    assert.equal(result.hardware_command, false);
    assert.equal(result.sensor_quality_verified, false);
    assert.equal(result.meters.main.quality, "unknown");
    assert.equal(result.meters.main.raw, 42);
    assert.equal(response.request().postDataJSON().scan_timeout_s, 7);
    assert.equal(result.bound_equipment.profile.revision, 2);
    assert.notEqual(result.bound_equipment.fingerprint, result.profile_fingerprint);
    assert.ok(Math.abs(result.meters.main.flow_m3_h - 4.2) < 1e-8);
    await page.locator("#stockWiredStatus", { hasText: "sensor quality not verified" }).waitFor();
    assert.equal(requests.length, 1);
    assert.equal(requests[0].slice(8), "0006070300050001");
    await page.locator("#stockEquipmentProfile").selectOption("greenhouse-a");
    await page.locator("#stockEquipmentProfile").selectOption("wired-browser");
    assert.equal(await page.locator("#stockWired-port").inputValue(), String(server.address().port));
    const transferred = JSON.parse(await page.locator("#stockEquipmentProfileJson").inputValue());
    assert.equal(transferred.wired_endpoint.port, server.address().port);
    assert.equal(transferred.revision, 2);
    const exported = JSON.parse(await copyResultText(page, "#stockEquipmentExport"));
    assert.deepEqual(exported, transferred);
    const copied = { ...exported, profile_id: "wired-copy", name: "Wired copied", revision: 1 };
    await page.locator("#stockEquipmentImport").setInputFiles({
      name: "profile.json", mimeType: "application/json", buffer: Buffer.from(JSON.stringify(copied)),
    });
    await page.locator("#stockEquipmentProfileStatus", { hasText: "Import JSON" }).waitFor();
    await page.locator("#stockEquipmentProfileSave").click();
    await page.locator("#stockEquipmentProfileStatus", { hasText: "validated and saved" }).waitFor();
    assert.equal(await page.locator("#stockEquipmentProfile").inputValue(), copied.profile_id);
    assert.equal(await page.locator("#stockWired-port").inputValue(), String(server.address().port));
    assert.equal(requests.length, 1, "Import does not connect or write");
    await assertLateEquipmentValidation(page, copied);
    await assertIndependentSensorMonitor(page, transferred);
    await page.locator("#stockEquipmentProfile").selectOption("greenhouse-a");
    assert.equal(await page.locator("#stockWiredProbe").isDisabled(), true);
  } finally {
    await new Promise((resolve) => server.close(resolve));
  }
}


async function assertIndependentSensorMonitor(page, profile) {
  const monitor = { ...profile, profile_id: "c11-monitor", name: "C11 monitor", revision: 1,
    modbus_read: { ...profile.modbus_read, meters: { main: { ...profile.modbus_read.meters.main, address: 16 } } },
    live_instrumentation: { flow_headers: { main: 10 }, process_headers: {}, process: {}, timestamped: true } };
  await page.locator("#stockEquipmentProfileJson").fill(JSON.stringify(monitor));
  await page.locator("#stockEquipmentProfileSave").click();
  await page.locator("#stockEquipmentProfileStatus", { hasText: "validated and saved" }).waitFor();
  await page.locator("#stockSensorMonitor > summary").click();
  await page.locator("#stockMonitorProfile").selectOption({ label: "C11 monitor · r1" });
  await page.locator("#stockMonitorInterval").fill("1");
  await page.locator("#stockMonitorMaxAge").fill("5");
  const first = page.waitForResponse((response) => response.url().endsWith("/modbus/monitor"));
  await page.locator("#stockMonitorStart").click();
  const response = await first;
  assert.equal(response.status(), 200);
  const result = await response.json();
  assert.equal(result.hardware_command, false);
  assert.equal(result.meters.main.sample_time_source, "plc");
  assert.ok(Math.abs(result.meters.main.flow_m3_h - 4.2) < 1e-8);
  await page.locator("#stockMonitorOutput", { hasText: "4.2 m³/h" }).waitFor();
  const second = await page.waitForResponse((response) => response.url().endsWith("/modbus/monitor"));
  assert.equal(second.status(), 200);
  await page.locator("#stockMonitorMaxAge").fill("invalid");
  assert.equal(await page.locator("#stockMonitorOutput").innerText(), "");
  assert.equal(await page.locator("#stockMonitorStop").isDisabled(), true);
  await page.locator("#stockMonitorMaxAge").fill("۵");
  await page.locator("#stockMonitorStart:not([disabled])").waitFor();
  const restarted = page.waitForResponse((response) => response.url().endsWith("/modbus/monitor"));
  await page.locator("#stockMonitorStart").click();
  const next = await restarted;
  assert.equal(next.status(), 200);
  assert.equal(next.request().postDataJSON().max_sample_age_s, 5);
  await page.locator("#stockMonitorOutput", { hasText: "4.2 m³/h" }).waitFor();
  // Save a new revision in the same document while the old reading is visible.
  await page.locator("#stockEquipmentProfileJson").fill(JSON.stringify({ ...monitor, revision: 2 }));
  await page.locator("#stockEquipmentProfileSave").click();
  await page.locator("#stockEquipmentProfileStatus", { hasText: "validated and saved" }).waitFor();
  assert.equal(await page.locator("#stockMonitorOutput").innerText(), "");
  assert.equal(await page.locator("#stockMonitorStop").isDisabled(), true);
  assert.equal(await page.locator('#stockMonitorProfile option', { hasText: "C11 monitor · r1" }).count(), 0);
  await page.locator("#stockMonitorProfile").selectOption({ label: "C11 monitor · r2" });
  await page.locator("#stockMonitorStart:not([disabled])").waitFor();
  const revised = page.waitForResponse(response => response.url().endsWith("/modbus/monitor"));
  await page.locator("#stockMonitorStart").click();
  const newResponse = await revised;
  assert.equal(newResponse.status(), 200);
  assert.equal(newResponse.request().postDataJSON().profile.revision, 2);
  await page.locator("#stockMonitorOutput", { hasText: "4.2 m³/h" }).waitFor();
  await page.locator("#stockMonitorStop").click();
  assert.equal(await page.locator("#stockMonitorOutput").innerText(), "");
  assert.equal(await page.locator("#stockMonitorStop").isDisabled(), true);
  await page.locator("#stockSensorMonitor > summary").click();
}

module.exports = { assertWiredConnection };
