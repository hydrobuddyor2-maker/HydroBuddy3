import assert from "node:assert/strict";
import test from "node:test";
import { webcrypto } from "node:crypto";
import { Buffer } from "node:buffer";

import { createGatewayMonitorReader, exchangeGatewayReceiptProbe, readGatewayFrame, reviewGatewayCheckpoint, receiptTransportKind, selectWebGatewayDevice } from "../../frontend/app/ble_gateway.js";

const binding = { service_uuid: "12345678-1234-1234-1234-123456789abc",
  characteristic_uuid: "87654321-4321-4321-4321-cba987654321" };

function simulatedBluetooth({ content = '{"schema_version":1}', readable = true, disconnectDuringRead = false } = {}) {
  const calls = [];
  const gatt = {
    connected: false,
    async connect() {
      calls.push("connect");
      this.connected = true;
      return this;
    },
    async getPrimaryService(uuid) {
      calls.push(["service", uuid]);
      return {
        async getCharacteristic(id) {
          calls.push(["characteristic", id]);
          return {
            properties: { read: readable },
            async readValue() {
              calls.push("read");
              if (disconnectDuringRead) gatt.connected = false;
              const bytes = new globalThis.TextEncoder().encode(content);
              return new DataView(bytes.buffer);
            },
            async writeValue() { throw new Error("Unexpected write"); },
          };
        },
      };
    },
    disconnect() { calls.push("disconnect"); this.connected = false; },
  };
  return {
    calls, gatt,
    bluetooth: { async requestDevice(options) { calls.push(["select", options]); return { gatt }; } },
  };
}

test("BLE adapter selects declared service and reads once without a write", async () => {
  const simulated = simulatedBluetooth();
  assert.deepEqual(await readGatewayFrame(binding, simulated.bluetooth), { schema_version: 1 });
  assert.deepEqual(simulated.calls, [
    ["select", { filters: [{ services: [binding.service_uuid] }] }],
    "connect", ["service", binding.service_uuid], ["characteristic", binding.characteristic_uuid], "read", "disconnect",
  ]);
  assert.equal(simulated.gatt.connected, false);
});

test("BLE adapter fails closed on unsupported runtime, unreadable characteristic or bad frame", async () => {
  await assert.rejects(readGatewayFrame(binding, {}), /unavailable/);
  const unreadable = simulatedBluetooth({ readable: false });
  await assert.rejects(readGatewayFrame(binding, unreadable.bluetooth), /not readable/);
  assert.equal(unreadable.gatt.connected, false);
  assert.equal(unreadable.calls.includes("read"), false);
  for (const content of ["not json", "[]", "", "x".repeat(16385)]) {
    const simulated = simulatedBluetooth({ content });
    await assert.rejects(readGatewayFrame(binding, simulated.bluetooth));
    assert.equal(simulated.gatt.connected, false);
    assert.equal(simulated.calls.filter((value) => value === "connect").length, 1);
  }
});

test("BLE disconnect during read rejects the frame and does not reconnect automatically", async () => {
  const simulated = simulatedBluetooth({ disconnectDuringRead: true });
  await assert.rejects(readGatewayFrame(binding, simulated.bluetooth), /disconnected/);
  assert.equal(simulated.calls.filter((value) => value === "connect").length, 1);
  assert.equal(simulated.gatt.connected, false);
});

const chunkIds = [
  "11111111-1234-1234-1234-123456789abc",
  "22222222-1234-1234-1234-123456789abc",
];

async function signedFixture(extra = {}) {
  const keyPair = await webcrypto.subtle.generateKey({ name: "ECDSA", namedCurve: "P-256" }, true, ["sign", "verify"]);
  const key = await webcrypto.subtle.exportKey("raw", keyPair.publicKey);
  const hex = (bytes) => Array.from(new Uint8Array(bytes), (byte) => byte.toString(16).padStart(2, "0")).join("");
  const frame = { schema_version: 1, sequence: 3, device_id: "gateway", samples: { main: { raw: 7 } }, ...extra };
  const payload = new globalThis.TextEncoder().encode(JSON.stringify(frame));
  const signature = await webcrypto.subtle.sign({ name: "ECDSA", hash: "SHA-256" }, keyPair.privateKey, payload);
  const manifest = { schema_version: 2, length: payload.length, chunk_count: 2, signature: hex(signature) };
  const signedBinding = { ...binding, public_key_hex: hex(key), frame_characteristic_uuids: chunkIds };
  return { signedBinding, frame, manifest, parts: [payload.slice(0, 40), payload.slice(40)] };
}

function signedBluetooth(fixture) {
  const calls = [];
  const gatt = {
    connected: false,
    async connect() { this.connected = true; calls.push("connect"); return this; },
    async getPrimaryService() {
      return {
        async getCharacteristic(uuid) {
          calls.push(uuid);
          return {
            properties: { read: true },
            async readValue() {
              const bytes = uuid === binding.characteristic_uuid
                ? new globalThis.TextEncoder().encode(JSON.stringify(fixture.manifest))
                : fixture.parts[chunkIds.indexOf(uuid)];
              return new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
            },
            async writeValue() { throw new Error("Unexpected write"); },
          };
        },
      };
    },
    disconnect() { this.connected = false; calls.push("disconnect"); },
  };
  return { calls, gatt, bluetooth: { async requestDevice() { return { gatt }; } } };
}

test("signed BLE payload is verified using real Web Crypto, with no writes or reconnect", async () => {
  const fixture = await signedFixture();
  const simulated = signedBluetooth(fixture);
  assert.deepEqual(await readGatewayFrame(fixture.signedBinding, simulated.bluetooth, webcrypto), fixture.frame);
  assert.deepEqual(simulated.calls, ["connect", binding.characteristic_uuid, ...chunkIds, "disconnect"]);
  assert.equal(simulated.gatt.connected, false);
});

test("signed BLE rejects tampering, wrong key, truncation, duplicate UUIDs and downgrade", async () => {
  for (const fault of ["tamper", "key", "truncated", "duplicate", "unsigned", "length"]) {
    const fixture = await signedFixture();
    if (fault === "tamper") fixture.parts[1][0] ^= 1;
    if (fault === "key") fixture.signedBinding.public_key_hex = (await signedFixture()).signedBinding.public_key_hex;
    if (fault === "truncated") fixture.parts[1] = fixture.parts[1].slice(0, -1);
    if (fault === "duplicate") fixture.signedBinding.frame_characteristic_uuids = [chunkIds[0], chunkIds[0]];
    if (fault === "unsigned") fixture.manifest.signature = "";
    if (fault === "length") fixture.manifest.length = 16385;
    const simulated = signedBluetooth(fixture);
    await assert.rejects(readGatewayFrame(fixture.signedBinding, simulated.bluetooth, webcrypto));
    assert.equal(simulated.gatt.connected, false);
  }
});

test("BLE timeout closes a late connection without automatic reconnect", async () => {
  let complete;
  let connections = 0;
  const gatt = {
    connected: false,
    connect() {
      connections += 1;
      return new Promise((resolve) => {
        complete = () => { this.connected = true; resolve(this); };
      });
    },
    disconnect() { this.connected = false; },
  };
  const bluetooth = { async requestDevice() { return { gatt }; } };
  await assert.rejects(readGatewayFrame(binding, bluetooth, webcrypto, 10), /timed out/);
  complete();
  await Promise.resolve();
  await Promise.resolve();
  assert.equal(gatt.connected, false);
  assert.equal(connections, 1);
});

function checkpointFixture() {
  const fingerprint = "a".repeat(64);
  const frame = { profile_fingerprint: fingerprint, boot_id: "boot", sequence: 2,
    samples: { main: { sampled_at_s: 100 } } };
  const checkpoint = { profile_fingerprint: fingerprint, boot_id: "boot", sequence: 2, sample_times: { main: 100 } };
  const key = "horticalc.gateway_checkpoint.v1::" + fingerprint;
  const values = new Map();
  let tail = Promise.resolve();
  const storage = {
    getItem: (id) => values.get(id) ?? null,
    setItem: (id, value) => values.set(id, value),
  };
  const locks = {
    request(_id, _options, callback) {
      const next = tail.then(callback);
      tail = next.catch(() => {});
      return next;
    },
  };
  const accepted = { accepted: true, checkpoint, hardware_command: false,
    live_measurement: false, device_authentication_verified: false, automatic_restart_allowed: false };
  const options = { fingerprint, frame, storage, locks, isCurrent: () => true,
    reviewFrame: async (previous) => previous ? { accepted: false, reasons: ["replay"] } : accepted };
  return { key, values, options, accepted };
}

test("BLE checkpoint serializes competing reviews and rejects duplicate frames", async () => {
  const { key, values, options } = checkpointFixture();
  const results = await Promise.all([reviewGatewayCheckpoint(options), reviewGatewayCheckpoint(options)]);
  assert.deepEqual(results.map((result) => result.accepted), [true, false]);
  assert.deepEqual(JSON.parse(values.get(key)), {
    profile_fingerprint: options.frame.profile_fingerprint, boot_id: options.frame.boot_id,
    sequence: options.frame.sequence, sample_times: { main: 100 },
  });
});

test("BLE checkpoint never treats damaged storage as a new gateway", async () => {
  for (const raw of ["{broken", "null", '{"boot_id":"boot","sequence":1}']) {
    const { key, values, options } = checkpointFixture();
    values.set(key, raw);
    let reviewed = false;
    options.reviewFrame = async () => { reviewed = true; };
    await assert.rejects(reviewGatewayCheckpoint(options));
    assert.equal(reviewed, false);
    assert.equal(values.get(key), raw);
  }
});

test("BLE checkpoint fails closed when storage, lock, response or selection is invalid", async () => {
  const { options, values, accepted } = checkpointFixture();
  await assert.rejects(reviewGatewayCheckpoint({ ...options, locks: {} }), /unavailable/);
  await assert.rejects(reviewGatewayCheckpoint({ ...options,
    storage: { getItem: () => null, setItem: () => {} } }), /could not be saved/);
  await assert.rejects(reviewGatewayCheckpoint({ ...options,
    reviewFrame: async () => ({ ...accepted, checkpoint: { ...accepted.checkpoint, sequence: 3 } }) }), /Invalid BLE review/);
  assert.equal(await reviewGatewayCheckpoint({ ...options, isCurrent: () => false }), null);
  let current = true;
  const result = await reviewGatewayCheckpoint({ ...options, isCurrent: () => current,
    reviewFrame: async () => { current = false; return accepted; } });
  assert.equal(result, null);
  assert.equal(values.size, 0);
});


test("BLE checkpoint rejects time mismatch and repeated sample times", async () => {
  const { key, values, options, accepted } = checkpointFixture();
  await assert.rejects(reviewGatewayCheckpoint({ ...options,
    reviewFrame: async () => ({ ...accepted, checkpoint: { ...accepted.checkpoint, sample_times: { main: 99 } } }),
  }), /Invalid BLE review/);
  values.set(key, JSON.stringify({ ...accepted.checkpoint, sequence: 1 }));
  await assert.rejects(reviewGatewayCheckpoint({ ...options, reviewFrame: async () => accepted }), /Invalid BLE review/);
  assert.equal(JSON.parse(values.get(key)).sequence, 1);
});

test("BLE review bounds lock wait and API response without accepting a late checkpoint", async () => {
  const { options, values, accepted } = checkpointFixture();
  let lateLock;
  const blocked = { request(_id, _options, callback) {
    return new Promise((resolve) => { lateLock = () => resolve(callback()); });
  } };
  await assert.rejects(reviewGatewayCheckpoint({ ...options, locks: blocked, timeoutMs: 10 }), /timed out/);
  lateLock();
  await Promise.resolve();
  let complete;
  await assert.rejects(reviewGatewayCheckpoint({ ...options, timeoutMs: 10,
    reviewFrame: () => new Promise((resolve) => { complete = () => resolve(accepted); }),
  }), /timed out/);
  complete();
  await Promise.resolve();
  assert.equal(values.size, 0);
});


// The native adapter uses a compare-and-set storage transaction instead of Web Locks.
test("native checkpoint transaction rejects competing writes without Web Locks", async () => {
  const { options, values, key, accepted } = checkpointFixture();
  let first = true;
  let release;
  const ready = new Promise((resolve) => { release = resolve; });
  const storage = {
    async getItem(id) { return values.get(id) ?? null; },
    async compareAndSet(id, expected, next) {
      if ((values.get(id) ?? null) !== expected) return false;
      values.set(id, next);
      return true;
    },
  };
  const reviewFrame = async () => {
    if (first) { first = false; await ready; }
    else release();
    return accepted;
  };
  const results = await Promise.allSettled([
    reviewGatewayCheckpoint({ ...options, storage, locks: null, reviewFrame }),
    reviewGatewayCheckpoint({ ...options, storage, locks: null, reviewFrame }),
  ]);
  assert.equal(results.filter((result) => result.status === "fulfilled" && result.value.accepted).length, 1);
  assert.equal(results.filter((result) => result.status === "rejected").length, 1);
  assert.deepEqual(JSON.parse(values.get(key)), accepted.checkpoint);
});


test("native shell uses the configured service and common signed payload verification", async () => {
  const fixture = await signedFixture();
  const hex = (bytes) => Array.from(new Uint8Array(bytes), (byte) => byte.toString(16).padStart(2, "0")).join("");
  const manifest = new globalThis.TextEncoder().encode(JSON.stringify(fixture.manifest));
  const readCalls = [];
  const bridge = {
    async readFrame(options) {
      readCalls.push(options);
      return { values: { [binding.characteristic_uuid]: hex(manifest),
        [chunkIds[0]]: hex(fixture.parts[0]), [chunkIds[1]]: hex(fixture.parts[1]) } };
    },
    async verifySignature({ public_key, signature, payload }) {
      const decode = (value) => Uint8Array.from(value.match(/../g), (pair) => Number.parseInt(pair, 16));
      const key = await webcrypto.subtle.importKey("raw", decode(public_key),
        { name: "ECDSA", namedCurve: "P-256" }, false, ["verify"]);
      return { verified: await webcrypto.subtle.verify({ name: "ECDSA", hash: "SHA-256" },
        key, decode(signature), decode(payload)) };
    },
  };
  const descriptor = Object.getOwnPropertyDescriptor(globalThis, "window");
  Object.defineProperty(globalThis, "window", { configurable: true, value: {
    Capacitor: { isNativePlatform: () => true, Plugins: { AgrinestBle: bridge } },
  } });
  try {
    assert.deepEqual(await readGatewayFrame(fixture.signedBinding, {}, {}), fixture.frame);
    assert.deepEqual(readCalls, [{ service: binding.service_uuid, manifest: binding.characteristic_uuid, chunks: chunkIds }]);
    fixture.parts[0][0] ^= 1;
    await assert.rejects(readGatewayFrame(fixture.signedBinding, {}, {}), /signature verification failed/);
    await assert.rejects(readGatewayFrame(binding, {}, {}), /Authenticated BLE binding/);
  } finally {
    if (descriptor) Object.defineProperty(globalThis, "window", descriptor);
    else delete globalThis.window;
  }
});


test("durable core can reconcile a retired client boot but cannot accept an unproved boot change", async () => {
  const { options, key, values, accepted } = checkpointFixture();
  const old = { ...accepted.checkpoint, boot_id: "retired", sequence: 9, sample_times: { main: 90 } };
  const core = { ...accepted.checkpoint, sequence: 1, sample_times: { main: 95 } };
  values.set(key, JSON.stringify(old));
  const report = { ...accepted, device_authentication_verified: true, history_persisted: true,
    boot_recovered: false, client_checkpoint_retired: true, previous_checkpoint: core };
  const config = { ...options, requireAuthentication: true, requirePersistedHistory: true };
  await assert.rejects(reviewGatewayCheckpoint({ ...config,
    reviewFrame: async () => ({ ...report, client_checkpoint_retired: false }) }), /Invalid BLE review/);
  await assert.rejects(reviewGatewayCheckpoint({ ...config,
    reviewFrame: async () => ({ ...report, previous_checkpoint: { ...core, boot_id: "wrong" } }) }), /Invalid durable BLE review/);
  assert.deepEqual(JSON.parse(values.get(key)), old);
  const result = await reviewGatewayCheckpoint({ ...config, reviewFrame: async () => report });
  assert.equal(result.accepted, true);
  assert.deepEqual(result.previous_checkpoint, core);
  assert.deepEqual(JSON.parse(values.get(key)), accepted.checkpoint);
});


test("C11 periodic BLE reads reuse one selection, stop on tamper, never retry", async () => {
  const fixture = await signedFixture();
  const simulated = signedBluetooth(fixture);
  let selections = 0;
  const bluetooth = { async requestDevice() { selections += 1; return { gatt: simulated.gatt }; } };
  const reader = createGatewayMonitorReader(fixture.signedBinding, bluetooth, webcrypto);
  assert.deepEqual((await reader.read()).frame, fixture.frame);
  assert.deepEqual((await reader.read()).frame, fixture.frame);
  assert.equal(selections, 1);
  assert.equal(simulated.calls.filter((call) => call === "connect").length, 2);
  fixture.parts[1][0] ^= 1;
  await assert.rejects(reader.read(), /signature/);
  await assert.rejects(reader.read(), /stopped/);
  assert.equal(simulated.calls.filter((call) => call === "connect").length, 3);
  assert.equal(simulated.gatt.connected, false);
});


test("C11 stop during a pending Web GATT connection rejects promptly and closes a late connection", async () => {
  const fixture = await signedFixture();
  let finishConnect;
  let entered;
  const started = new Promise(resolve => { entered = resolve; });
  let reads = 0;
  let connections = 0;
  const gatt = {
    connected: false,
    connect() {
      connections += 1;
      return new Promise(resolve => {
        finishConnect = () => { this.connected = true; resolve(this); };
        entered();
      });
    },
    async getPrimaryService() { reads += 1; throw new Error("Unexpected late GATT read"); },
    disconnect() { this.connected = false; },
  };
  const reader = createGatewayMonitorReader(fixture.signedBinding,
    { async requestDevice() { return { gatt }; } }, webcrypto, 1000);
  const pending = reader.read();
  await started;
  const rejected = assert.rejects(pending, /stopped/);
  await reader.stop();
  await rejected;
  finishConnect();
  await Promise.resolve();
  await Promise.resolve();
  assert.equal(gatt.connected, false);
  assert.equal(reads, 0);
  assert.equal(connections, 1);
  await assert.rejects(reader.read(), /stopped/);
});


test("BLE checkpoint persists independent inlet/outlet EC, pH and temperature times", async () => {
  const { key, values, options, accepted } = checkpointFixture();
  const process = Object.fromEntries(["ec", "ec_inlet", "ph", "ph_inlet", "temperature", "temperature_inlet"]
    .map(name => [name, { sampled_at_s: 100 }]));
  options.frame.process = process;
  accepted.checkpoint.process_times = Object.fromEntries(Object.keys(process).map(name => [name, 100]));
  assert.equal((await reviewGatewayCheckpoint(options)).accepted, true);
  assert.deepEqual(JSON.parse(values.get(key)).process_times, accepted.checkpoint.process_times);
});


test("BLE GATT carries a signed PLC receipt unchanged and rejects modified receipt bytes", async () => {
  const panel_receipt = { request_id: "req-1", request_fingerprint: "a".repeat(64), session_id: "session-1",
    plc_id: "plc-shared", revision: 1, received_at_s: 101, status: "received" };
  const fixture = await signedFixture({ plc_id: "plc-shared", panel_receipt });
  const peer = signedBluetooth(fixture);
  const frame = await readGatewayFrame(fixture.signedBinding, peer.bluetooth, webcrypto);
  assert.deepEqual(frame.panel_receipt, panel_receipt);
  assert.equal(peer.gatt.connected, false);
  fixture.parts[1][fixture.parts[1].length - 4] ^= 1;
  await assert.rejects(readGatewayFrame(fixture.signedBinding, peer.bluetooth, webcrypto));
  assert.equal(peer.gatt.connected, false);
});


test("BLE receipt probe exchanges metadata on one authenticated GATT connection, never actuator data", async () => {
  const now = Date.now() / 1000;
  const request = { route: "ble", purpose: "diagnostic_request", hardware_command: false,
    request_id: "r1", plc_id: "plc", session_id: "s1", fingerprint: "a".repeat(64),
    profile_fingerprint: "b".repeat(64), issued_at_s: now - 1, expires_at_s: now + 30,
    action: "apply_recipe", setpoint_estimates: { A: { value: 5, unit: "Hz" } } };
  const key = await webcrypto.subtle.generateKey({ name: "ECDSA", namedCurve: "P-256" }, true, ["sign", "verify"]);
  const hex = bytes => Array.from(new Uint8Array(bytes), x => x.toString(16).padStart(2, "0")).join("");
  const publicKey = hex(await webcrypto.subtle.exportKey("raw", key.publicKey));
  const probe = "33333333-1234-1234-1234-123456789abc";
  const config = { ...binding, device_id: "gateway", public_key_hex: publicKey, max_sample_age_s: 30,
    frame_characteristic_uuids: chunkIds, receipt_probe_uuid: probe };
  const frame = { device_id: "gateway", plc_id: "plc", profile_fingerprint: request.profile_fingerprint,
    boot_id: "boot", sequence: 3 };
  async function signed(value) {
    const payload = new globalThis.TextEncoder().encode(JSON.stringify(value));
    const signature = hex(await webcrypto.subtle.sign({ name: "ECDSA", hash: "SHA-256" }, key.privateKey, payload));
    return { manifest: new globalThis.TextEncoder().encode(JSON.stringify({ schema_version: 2, length: payload.length,
      chunk_count: 2, signature })), parts: [payload.slice(0, 40), payload.slice(40)] };
  }
  const before = await signed(frame);
  const receipt = { request_id: request.request_id, request_fingerprint: request.fingerprint,
    plc_id: "plc", session_id: "s1", received_at_s: now, status: "received" };
  const after = await signed({ ...frame, sequence: 4, panel_receipt: receipt });
  let current = before;
  let onProbeLookup = () => {};
  let confirmedWriteAvailable = true;
  const writes = [];
  const gatt = { connected: false,
    async connect() { this.connected = true; return this; },
    async getPrimaryService() { return { async getCharacteristic(id) {
      if (id === probe) {
        onProbeLookup();
        return { properties: { write: confirmedWriteAvailable }, async writeValueWithResponse(bytes) {
          writes.push(JSON.parse(new globalThis.TextDecoder().decode(bytes)));
          current = after;
        } };
      }
      return { properties: { read: true }, async readValue() {
        const bytes = id === binding.characteristic_uuid ? current.manifest : current.parts[chunkIds.indexOf(id)];
        return new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
      } };
    } }; },
    disconnect() { this.connected = false; } };
  const bluetooth = { async requestDevice() { return { gatt }; } };
  const result = await exchangeGatewayReceiptProbe(config, request, bluetooth, webcrypto);
  assert.deepEqual(result.frame.panel_receipt, receipt);
  assert.equal(result.execution_authorized, false);
  assert.equal(writes.length, 1);
  assert.deepEqual(writes[0], { schema_version: 1, purpose: "receipt_probe", hardware_command: false,
    request_id: "r1", request_fingerprint: request.fingerprint, plc_id: "plc", session_id: "s1" });
  assert.equal(gatt.connected, false);
  current = before;
  await assert.rejects(exchangeGatewayReceiptProbe(config, { ...request, plc_id: "wrong" }, bluetooth, webcrypto),
    /identity mismatch/);
  assert.equal(writes.length, 1);
  await assert.rejects(exchangeGatewayReceiptProbe(config, { ...request, hardware_command: true }, bluetooth, webcrypto));
  assert.equal(writes.length, 1);
  await assert.rejects(exchangeGatewayReceiptProbe(config, request, bluetooth, webcrypto, 1000, () => false),
    /expired or replaced/);
  assert.equal(writes.length, 1);
  assert.equal(gatt.connected, false);

  let valid = true;
  onProbeLookup = () => { valid = false; };
  await assert.rejects(exchangeGatewayReceiptProbe(config, request, bluetooth, webcrypto, 1000, () => valid),
    /expired or replaced/);
  assert.equal(writes.length, 1);
  assert.equal(gatt.connected, false);

  onProbeLookup = () => {};
  confirmedWriteAvailable = false;
  await assert.rejects(exchangeGatewayReceiptProbe(config, request, bluetooth, webcrypto),
    /does not support confirmed writes/);
  assert.equal(writes.length, 1);
  assert.equal(gatt.connected, false);

  confirmedWriteAvailable = true;
  current = after;
  await assert.rejects(exchangeGatewayReceiptProbe(config, request, bluetooth, webcrypto),
    /already reported/);
  assert.equal(writes.length, 1);
  assert.equal(gatt.connected, false);
});


for (const platform of ["android", "ios"]) {
  test("native " + platform + " adapter uses one probe exchange and independently verifies both signed frames", async () => {
    const now = Date.now() / 1000;
    const request = { route: "ble", purpose: "diagnostic_request", hardware_command: false,
      request_id: "r1", plc_id: "plc", session_id: "s1", fingerprint: "a".repeat(64),
      profile_fingerprint: "b".repeat(64), issued_at_s: now - 1, expires_at_s: now + 30,
      action: "apply_recipe", setpoint_estimates: { A: { value: 5, unit: "Hz" } } };
    const key = await webcrypto.subtle.generateKey({ name: "ECDSA", namedCurve: "P-256" }, true, ["sign", "verify"]);
    const hex = bytes => Buffer.from(bytes).toString("hex");
    const config = { ...binding, device_id: "gateway", public_key_hex: hex(await webcrypto.subtle.exportKey("raw", key.publicKey)),
      frame_characteristic_uuids: chunkIds, receipt_probe_uuid: "33333333-1234-1234-1234-123456789abc", max_sample_age_s: 30,
      simulation_request_uuid: "44444444-1234-1234-1234-123456789abc" };
    const frame = { schema_version: 1, device_id: "gateway", plc_id: "plc", profile_fingerprint: request.profile_fingerprint,
      samples: { main: { sampled_at_s: now - 1 } }, boot_id: "boot", sequence: 3, simulation_request_capability: {
        protocol: "agrinest-simulation-request-v1", characteristic_uuid: config.simulation_request_uuid,
      } };
    const receipt = { request_id: request.request_id, request_fingerprint: request.fingerprint,
      plc_id: request.plc_id, session_id: request.session_id, received_at_s: now, status: "received" };
    async function values(value) {
      const payload = new globalThis.TextEncoder().encode(JSON.stringify(value));
      const signature = hex(await webcrypto.subtle.sign({ name: "ECDSA", hash: "SHA-256" }, key.privateKey, payload));
      const manifest = new globalThis.TextEncoder().encode(JSON.stringify({ schema_version: 2, length: payload.length,
        chunk_count: 2, signature }));
      return { [binding.characteristic_uuid]: hex(manifest), [chunkIds[0]]: hex(payload.slice(0, 256)),
        [chunkIds[1]]: hex(payload.slice(256)) };
    }
    const before = await values(frame);
    const after = await values({ ...frame, sequence: 4, panel_receipt: receipt, samples: { main: { sampled_at_s: now } } });
    const calls = [];
    let bad = false;
    const bridge = {
      async exchangeReceiptProbe(options) {
        calls.push(options);
        return { before_values: before, values: bad ? { ...after, [chunkIds[0]]: "00" + after[chunkIds[0]].slice(2) } : after };
      },
      async verifySignature({ public_key, payload, signature }) {
        const pub = await webcrypto.subtle.importKey("raw", Buffer.from(public_key, "hex"),
          { name: "ECDSA", namedCurve: "P-256" }, false, ["verify"]);
        return { verified: await webcrypto.subtle.verify({ name: "ECDSA", hash: "SHA-256" },
          pub, Buffer.from(signature, "hex"), Buffer.from(payload, "hex")) };
      },
    };
    const descriptor = Object.getOwnPropertyDescriptor(globalThis, "window");
    Object.defineProperty(globalThis, "window", { configurable: true, value: {
      Capacitor: { isNativePlatform: () => true, getPlatform: () => platform, Plugins: { AgrinestBle: bridge } },
    } });
    try {
      const result = await exchangeGatewayReceiptProbe(config, request, {}, {});
      assert.deepEqual(result.frame.panel_receipt, receipt);
      assert.equal(result.execution_authorized, false);
      assert.equal(calls.length, 1);
      assert.equal(calls[0].probe_uuid, config.receipt_probe_uuid);
      assert.equal(calls[0].request_fingerprint, request.fingerprint);
      assert.equal("action" in calls[0] || "setpoint_estimates" in calls[0], false);
      bad = true;
      await assert.rejects(exchangeGatewayReceiptProbe(config, request, {}, {}), /signature verification failed/);
      assert.equal(calls.length, 2);
      await assert.rejects(exchangeGatewayReceiptProbe(config, { ...request, hardware_command: true }, {}, {}));
      assert.equal(calls.length, 2);
      bad = false;
      const envelope = { protocol: "agrinest-simulation-request-v1", hardware_command: false,
        execution_authorized: false, request };
      const transfer = { characteristic_uuid: config.simulation_request_uuid,
        envelope_hex: Buffer.from(JSON.stringify(envelope)).toString("hex"),
        hardware_command: false, execution_authorized: false };
      const full = await exchangeGatewayReceiptProbe(config, request, {}, {}, 1000, () => true, transfer);
      assert.deepEqual(full.frame.panel_receipt, receipt);
      assert.equal(calls.length, 3);
      assert.equal(calls[2].probe_uuid, config.simulation_request_uuid);
      assert.equal(calls[2].max_sample_age_s, config.max_sample_age_s);
      assert.deepEqual(JSON.parse(Buffer.from(calls[2].simulation_envelope_hex, "hex").toString("utf8")), envelope);
      assert.equal(full.execution_authorized, false);
    } finally {
      if (descriptor) Object.defineProperty(globalThis, "window", descriptor);
      else delete globalThis.window;
    }
  });
}


test("Web GATT sends the entire simulation request in ordered confirmed packets, never on a diagnostic characteristic", async () => {
  const now = Date.now() / 1000;
  const request = { route: "ble", purpose: "diagnostic_request", hardware_command: false,
    request_id: "r1", plc_id: "plc", session_id: "s1", fingerprint: "a".repeat(64),
    profile_fingerprint: "b".repeat(64), issued_at_s: now - 1, expires_at_s: now + 30,
    action: "apply_recipe", expected_revision: 1, operator_id: "owner", draft_fingerprint: "c".repeat(64),
    setpoint_estimates: Object.fromEntries(Array.from({ length: 12 }, (_, i) =>
      [String.fromCharCode(65 + i), { value: i + 1, unit: "Hz" }])) };
  const key = await webcrypto.subtle.generateKey({ name: "ECDSA", namedCurve: "P-256" }, true, ["sign", "verify"]);
  const probe = "33333333-1234-1234-1234-123456789abc";
  const mailbox = "44444444-1234-1234-1234-123456789abc";
  const config = { ...binding, device_id: "gateway", public_key_hex: Buffer.from(await webcrypto.subtle.exportKey("raw", key.publicKey)).toString("hex"),
    max_sample_age_s: 30, frame_characteristic_uuids: chunkIds, receipt_probe_uuid: probe, simulation_request_uuid: mailbox };
  const envelope = { protocol: "agrinest-simulation-request-v1", hardware_command: false, execution_authorized: false, request };
  const transfer = { characteristic_uuid: mailbox, envelope_hex: Buffer.from(JSON.stringify(envelope)).toString("hex"),
    hardware_command: false, execution_authorized: false };
  const capability = { protocol: envelope.protocol, characteristic_uuid: mailbox };
  const frame = { schema_version: 1, device_id: "gateway", plc_id: request.plc_id, profile_fingerprint: request.profile_fingerprint,
    samples: { main: { sampled_at_s: now - 1 } }, boot_id: "boot", sequence: 3, simulation_request_capability: capability };
  const receipt = { request_id: request.request_id, request_fingerprint: request.fingerprint,
    plc_id: request.plc_id, session_id: request.session_id, received_at_s: now, status: "received" };
  async function signed(value) {
    const payload = new globalThis.TextEncoder().encode(JSON.stringify(value));
    const signature = Buffer.from(await webcrypto.subtle.sign({ name: "ECDSA", hash: "SHA-256" }, key.privateKey, payload)).toString("hex");
    const midpoint = Math.ceil(payload.length / 2);
    return { manifest: new globalThis.TextEncoder().encode(JSON.stringify({ schema_version: 2, length: payload.length,
      chunk_count: 2, signature })), parts: [payload.slice(0, midpoint), payload.slice(midpoint)] };
  }
  const before = await signed(frame);
  const after = await signed({ ...frame, sequence: 4, panel_receipt: receipt, samples: { main: { sampled_at_s: now } } });
  const unapproved = await signed({ ...frame, simulation_request_capability: null });
  const stale = await signed({ ...frame, samples: { main: { sampled_at_s: now - 31 } } });
  const repeated = await Promise.all([
    receipt,
    { ...receipt, request_id: "conflicting-id" },
    { ...receipt, session_id: "conflicting-session" },
    { ...receipt, plc_id: "conflicting-plc" },
  ].map(panel_receipt => signed({ ...frame, panel_receipt })));
  let current = before;
  let active = true;
  let failAt = -1;
  let complete = false;
  const writes = [];
  const gatt = { connected: false,
    async connect() { this.connected = true; return this; },
    async getPrimaryService() { return { async getCharacteristic(id) {
      if (id === probe) throw new Error("Simulation request must not use diagnostic characteristic");
      if (id === mailbox) return { properties: { write: true }, async writeValueWithResponse(bytes) {
        const part = Buffer.from(bytes);
        assert.equal(part[0], 1);
        assert.equal(part.subarray(1, 17).toString("hex"), request.fingerprint.slice(0, 32));
        assert.equal(part.readUInt16BE(17), writes.length);
        const count = part.readUInt16BE(19);
        assert.ok(part.length >= 22 && part.length <= 160);
        if (writes.length === failAt) throw new Error("GATT failure");
        writes.push(part.subarray(21));
        if (writes.length === count) {
          assert.deepEqual(JSON.parse(Buffer.concat(writes).toString("utf8")), envelope);
          complete = true;
          current = after;
        }
      } };
      return { properties: { read: true }, async readValue() {
        const bytes = id === binding.characteristic_uuid ? current.manifest : current.parts[chunkIds.indexOf(id)];
        return new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
      } };
    } }; },
    disconnect() { this.connected = false; } };
  let selections = 0;
  const bluetooth = { async requestDevice() { selections++; return { gatt }; } };
  const send = (device = null, selectedTransfer = transfer) =>
    exchangeGatewayReceiptProbe(config, request, bluetooth, webcrypto, 1000, () => active, selectedTransfer, device);
  const device = await selectWebGatewayDevice(config, bluetooth);
  const result = await send(device);
  assert.equal(selections, 1);
  assert.ok(writes.length > 1 && complete);
  assert.deepEqual(result.frame.panel_receipt, receipt);
  assert.equal(result.execution_authorized, false);
  assert.equal(gatt.connected, false);
  writes.length = 0;
  complete = false;
  current = unapproved;
  await assert.rejects(send(), /simulation-only PLC mailbox/);
  assert.equal(writes.length, 0);
  current = stale;
  await assert.rejects(send(), /Stale or repeated simulation gateway evidence/);
  assert.equal(writes.length, 0);
  for (const prior of repeated) {
    current = prior;
    await assert.rejects(send(), /already reported this request/);
    assert.equal(writes.length, 0);
    assert.equal(gatt.connected, false);
  }
  current = before;
  const changed = { ...envelope, request: { ...request, setpoint_estimates: { A: { value: 49, unit: "Hz" } } } };
  await assert.rejects(send(null, { ...transfer, envelope_hex: Buffer.from(JSON.stringify(changed)).toString("hex") }),
    /reference mismatch/);
  assert.equal(writes.length, 0);
  failAt = 1;
  await assert.rejects(send(), /GATT failure/);
  assert.equal(writes.length, 1);
  assert.equal(complete, false);
  assert.equal(gatt.connected, false);
  writes.length = 0;
  active = false;
  await assert.rejects(send(), /expired or replaced/);
  assert.equal(writes.length, 0);
});


test("BLE platform dispatch distinguishes Windows desktop, browser and native mobile", () => {
  assert.equal(receiptTransportKind(false, "Win32", "127.0.0.1", false), "windows");
  assert.equal(receiptTransportKind(false, "Win32", "example.com", false), "web");
  assert.equal(receiptTransportKind(true, "Win32", "127.0.0.1", false), "web");
  assert.equal(receiptTransportKind(true, "Linux arm", "localhost", true), "native");
  assert.equal(receiptTransportKind(true, "iPhone", "localhost", true), "native");
});
