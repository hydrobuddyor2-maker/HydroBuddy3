const assert = require("node:assert/strict");

async function assertAuthenticatedGateway(page) {
  const key = await page.evaluate(async () => {
    const pair = await globalThis.crypto.subtle.generateKey({ name: "ECDSA", namedCurve: "P-256" }, true, ["sign", "verify"]);
    globalThis.c10TestKey = pair;
    const raw = await globalThis.crypto.subtle.exportKey("raw", pair.publicKey);
    return Array.from(new Uint8Array(raw), (byte) => byte.toString(16).padStart(2, "0")).join("");
  });
  const binding = {
    device_id: "browser-gateway", service_uuid: "12345678-1234-1234-1234-123456789abc",
    characteristic_uuid: "87654321-4321-4321-4321-cba987654321", max_sample_age_s: 60,
    public_key_hex: key, frame_characteristic_uuids: ["11111111-1234-1234-1234-123456789abc"],
  };
  const profile = { profile_id: "signed-gateway", name: "Signed gateway", revision: 1, transport: "ble_gateway",
    ble_binding: binding, flowmeters: { main: { raw_unit: "register", raw_low: 0, raw_high: 100,
      flow_low_m3_h: 0, flow_high_m3_h: 10 } } };
  const validation = page.waitForResponse((response) =>
    response.url().endsWith("/equipment-profile/validate") && response.request().postDataJSON().profile_id === profile.profile_id);
  await page.locator("#stockEquipmentProfileJson").fill(JSON.stringify(profile));
  await page.locator("#stockEquipmentProfileSave").click();
  const response = await validation;
  assert.equal(response.status(), 200);
  const descriptor = await response.json();
  await page.locator("#stockEquipmentProfileStatus", { hasText: "validated and saved" }).waitFor();
  await page.evaluate(async ({ binding, fingerprint }) => {
    const encode = (value) => new globalThis.TextEncoder().encode(JSON.stringify(value));
    const payload = encode({ schema_version: 1, device_id: binding.device_id, boot_id: "browser-boot", sequence: 1,
      profile_fingerprint: fingerprint, samples: { main: { sampled_at_s: Date.now() / 1000,
        quality: "good", raw_unit: "register", raw: 42 } } });
    const signature = await globalThis.crypto.subtle.sign({ name: "ECDSA", hash: "SHA-256" },
      globalThis.c10TestKey.privateKey, payload);
    const manifest = encode({ schema_version: 2, length: payload.length, chunk_count: 1,
      signature: Array.from(new Uint8Array(signature), (byte) => byte.toString(16).padStart(2, "0")).join("") });
    const gatt = {
      connected: false,
      async connect() { this.connected = true; return this; },
      async getPrimaryService(uuid) {
        if (uuid !== binding.service_uuid) throw new Error("Unexpected BLE service");
        return { async getCharacteristic(id) {
          const bytes = id === binding.characteristic_uuid ? manifest : payload;
          return { properties: { read: true }, async readValue() { return new DataView(bytes.buffer); },
            async writeValue() { throw new Error("Unexpected BLE write"); } };
        } };
      },
      disconnect() { this.connected = false; },
    };
    globalThis.c10TestBluetoothDescriptor = Object.getOwnPropertyDescriptor(globalThis.navigator, "bluetooth");
    Object.defineProperty(globalThis.navigator, "bluetooth", { configurable: true, value: {
      async requestDevice() { return { gatt }; },
    } });
  }, { binding, fingerprint: descriptor.fingerprint });
  try {
    const reviewed = page.waitForResponse((item) => item.url().endsWith("/gateway/accept"));
    await page.locator("#stockGatewayRead").click();
    const result = await reviewed;
    assert.equal(result.status(), 200);
    const review = await result.json();
    assert.equal(review.accepted, true);
    assert.equal(review.history_persisted, true);
    assert.equal(review.boot_recovered, false);
    assert.equal(review.device_authentication_verified, true, "Core independently verifies the signed bytes");
    assert.equal(review.hardware_command, false);
    await page.locator("#stockGatewayStatus", { hasText: "signature verified locally" }).waitFor();
    await page.locator("#stockSessionPreview > summary").click();
    await page.locator("#stockSessionInput").fill(JSON.stringify({
      session_id: "ble-diagnostic", max_sample_age_s: 60, minimum_main_flow_m3_h: 0.01,
      tolerance_percent: 5, communication_ok: false, previous_stop_latched: false, main_flow_basis: "carrier",
    }));
    await page.locator("#stockSessionUseGateway").click();
    const planned = page.waitForResponse((value) => value.url().endsWith("/stock-solutions/plan")
      && value.request().postDataJSON().session_preview?.gateway_frame != null);
    await page.locator("#stockSessionCalculate").click();
    const planResponse = await planned;
    assert.equal(planResponse.status(), 200);
    const report = (await planResponse.json()).session_preview;
    assert.equal(report.source, "supplied_gateway_frame");
    assert.equal(report.gateway_review.accepted, true);
    assert.equal(report.gateway_review.device_authentication_verified, true);
    assert.ok(Math.abs(report.meters.main.flow_m3_h - 4.2) < 1e-8);
    assert.equal(report.hardware_command, false);
    assert.equal(report.stop_required, true);
    assert.ok(report.stop_reasons.includes("communication_lost"));
    await page.locator("#stockSessionPreview > summary").click();
    await page.locator("#stockGatewayRead").click();
    await page.locator("#stockGatewayStatus", { hasText: "gateway_sequence_not_increasing" }).waitFor();
    // Clearing the client checkpoint must not clear the core's signed continuity.
    await page.evaluate((fingerprint) => globalThis.localStorage.removeItem("horticalc.gateway_checkpoint.v1::" + fingerprint),
      descriptor.fingerprint);
    await page.locator("#stockGatewayRead").click();
    await page.locator("#stockGatewayStatus", { hasText: "gateway_sequence_not_increasing" }).waitFor();
    await page.locator("#stockEquipmentProfile").selectOption("greenhouse-a");
    assert.equal(await page.locator("#stockGatewayStatus").innerText(), "");
    assert.equal(await page.locator("#stockSessionUseGateway").isDisabled(), true);
  } finally {
    await page.evaluate(() => {
      const original = globalThis.c10TestBluetoothDescriptor;
      if (original) Object.defineProperty(globalThis.navigator, "bluetooth", original);
      else delete globalThis.navigator.bluetooth;
      delete globalThis.c10TestBluetoothDescriptor;
      delete globalThis.c10TestKey;
    });
  }
}

module.exports = { assertAuthenticatedGateway };
