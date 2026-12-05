// GATT observation and non-executing receipt probes; no actuator commands.
const maxChunkBytes = 512;
const maxFrameBytes = 16384;
const defaultTimeoutMs = 15000;

function decodeJson(bytes) {
  const frame = JSON.parse(new globalThis.TextDecoder("utf-8", { fatal: true }).decode(bytes));
  if (!frame || typeof frame !== "object" || Array.isArray(frame)) throw new Error("Invalid gateway frame");
  return frame;
}

function hexBytes(value, pattern) {
  if (typeof value !== "string" || !pattern.test(value)) throw new Error("Invalid gateway signature or public key");
  return Uint8Array.from(value.match(/../g), (pair) => Number.parseInt(pair, 16));
}

export function hasAuthenticatedBinding(binding) {
  return typeof binding?.public_key_hex === "string" && /^04[0-9a-f]{128}$/.test(binding.public_key_hex)
    && Array.isArray(binding.frame_characteristic_uuids) && binding.frame_characteristic_uuids.length > 0;
}

function declaredChunks(binding) {
  const chunks = binding.frame_characteristic_uuids;
  const uuid = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;
  if (chunks.length > 32 || chunks.some((id) => !uuid.test(id))
      || new Set([binding.characteristic_uuid, ...chunks]).size !== chunks.length + 1) {
    throw new Error("Invalid gateway chunk identifiers");
  }
  return chunks;
}

export function receiptTransportKind(localRuntime, platform = globalThis.navigator?.platform,
  hostname = globalThis.location?.hostname, native = globalThis.window?.Capacitor?.isNativePlatform?.() === true) {
  if (native) return "native";
  if (!localRuntime && /^Win/.test(platform ?? "") && ["127.0.0.1", "localhost", "[::1]"].includes(hostname)) return "windows";
  return "web";
}

// Must be called directly from the click handler, before any asynchronous API
// request can consume/expire the browser's transient user activation.
export function selectWebGatewayDevice(binding, bluetooth = globalThis.navigator?.bluetooth) {
  if (!binding?.service_uuid || !binding.characteristic_uuid) throw new Error("BLE binding is required");
  if (typeof bluetooth?.requestDevice !== "function") throw new Error("Web Bluetooth is unavailable on this runtime");
  return bluetooth.requestDevice({ filters: [{ services: [binding.service_uuid] }] });
}

async function readGatt(binding, bluetooth, read, timeoutMs, selectedDevice = null, signal = null) {
  const device = selectedDevice ?? await selectWebGatewayDevice(binding, bluetooth);
  if (!device?.gatt) throw new Error("Selected device has no GATT server");
  let closed = false;
  let timer;
  let cancel;
  function active() {
    if (signal?.aborted) throw new Error("BLE monitoring stopped");
    if (closed || !device.gatt.connected) throw new Error("Gateway disconnected during read");
  }
  async function transaction() {
    const server = await device.gatt.connect();
    if (closed) {
      if (device.gatt.connected) device.gatt.disconnect();
      throw new Error(signal?.aborted ? "BLE monitoring stopped" : "Gateway read timed out");
    }
    active();
    const service = await server.getPrimaryService(binding.service_uuid);
    active();
    const readCharacteristic = async (uuid, limit) => {
      active();
      const characteristic = await service.getCharacteristic(uuid);
      active();
      if (!characteristic.properties?.read) throw new Error("Configured characteristic is not readable");
      const bytes = await characteristic.readValue();
      active();
      if (!bytes || bytes.byteLength === 0 || bytes.byteLength > limit) throw new Error("Invalid gateway frame size");
      return new Uint8Array(bytes.buffer, bytes.byteOffset, bytes.byteLength).slice();
    };
    // Transport primitive: confirmed GATT writes on the explicitly bound characteristic.
    // Only the caller's validated, non-executing receipt envelope is currently exposed.
    const writeConfirmed = async (uuid, bytes, canWrite) => {
      active();
      if (![binding.receipt_probe_uuid, binding.simulation_request_uuid].includes(uuid) || !(bytes instanceof Uint8Array)
          || bytes.length < 1 || bytes.length > maxChunkBytes) throw new Error("Invalid confirmed BLE write");
      const characteristic = await service.getCharacteristic(uuid);
      active();
      if (!characteristic.properties?.write || typeof characteristic.writeValueWithResponse !== "function") {
        throw new Error("Configured receipt probe does not support confirmed writes");
      }
      if (!canWrite()) throw new Error("Prepared receipt probe expired or replaced");
      await characteristic.writeValueWithResponse(bytes);
      active();
    };
    return read(readCharacteristic, writeConfirmed);
  }
  const deadline = new Promise((_, reject) => {
    timer = setTimeout(() => reject(new Error("Gateway read timed out")), timeoutMs);
  });
  const cancellation = new Promise((_, reject) => {
    cancel = () => {
      closed = true;
      if (device.gatt.connected) device.gatt.disconnect();
      reject(new Error("BLE monitoring stopped"));
    };
    signal?.addEventListener("abort", cancel, { once: true });
    if (signal?.aborted) cancel();
  });
  try {
    if (signal?.aborted) return await cancellation;
    return await Promise.race([transaction(), deadline, cancellation]);
  } finally {
    closed = true;
    clearTimeout(timer);
    signal?.removeEventListener("abort", cancel);
    if (device.gatt.connected) device.gatt.disconnect();
  }
}

async function verifyWebSignature(crypto, publicKey, signature, payload) {
  const key = await crypto.subtle.importKey("raw", publicKey,
    { name: "ECDSA", namedCurve: "P-256" }, false, ["verify"]);
  return crypto.subtle.verify({ name: "ECDSA", hash: "SHA-256" }, key, signature, payload);
}

function bytesHex(bytes) {
  return Array.from(bytes, (byte) => byte.toString(16).padStart(2, "0")).join("");
}

function nativeGatewayBridge() {
  const capacitor = globalThis.window?.Capacitor;
  if (capacitor?.isNativePlatform?.() !== true) return null;
  const bridge = capacitor.Plugins?.AgrinestBle;
  if (!bridge) throw new Error("Native BLE bridge is unavailable on this runtime");
  return bridge;
}

async function readNativeGateway(binding, bridge, selection = null) {
  const chunks = declaredChunks(binding);
  const result = await bridge.readFrame({ service: binding.service_uuid,
    manifest: binding.characteristic_uuid, chunks, ...(selection?.token ? { selection_token: selection.token } : {}),
    ...(selection?.id ? { monitor_id: selection.id } : {}) });
  if (selection) {
    if (typeof result.selection_token !== "string" || !result.selection_token
        || (selection.token && selection.token !== result.selection_token)) throw new Error("Native BLE selection changed");
    selection.token = result.selection_token;
  }
  return decodeNativeGatewayEvidence(binding, bridge, result.values);
}

async function decodeNativeGatewayEvidence(binding, bridge, values) {
  return readSignedPayload(binding, async (id, limit) => {
    const value = values?.[id];
    const bytes = hexBytes(value, /^(?:[0-9a-f]{2}){1,512}$/);
    if (bytes.length > limit) throw new Error("Invalid gateway frame size");
    return bytes;
  }, async (key, signature, payload) => {
    const response = await bridge.verifySignature({ public_key: bytesHex(key),
      signature: bytesHex(signature), payload: bytesHex(payload) });
    return response.verified === true;
  });
}

async function readSignedPayload(binding, read, verify) {
  const chunks = declaredChunks(binding);
  const manifest = decodeJson(await read(binding.characteristic_uuid, maxChunkBytes));
  if (manifest.schema_version !== 2 || !Number.isInteger(manifest.length)
      || manifest.length < 1 || manifest.length > maxFrameBytes
      || !Number.isInteger(manifest.chunk_count) || manifest.chunk_count < 1
      || manifest.chunk_count > chunks.length || manifest.length > manifest.chunk_count * maxChunkBytes) {
    throw new Error("Invalid signed gateway manifest");
  }
  const signature = hexBytes(manifest.signature, /^[0-9a-f]{128}$/);
  const key = hexBytes(binding.public_key_hex, /^04[0-9a-f]{128}$/);
  const payload = new Uint8Array(manifest.length);
  let offset = 0;
  for (const uuid of chunks.slice(0, manifest.chunk_count)) {
    const part = await read(uuid, maxChunkBytes);
    if (offset + part.length > payload.length) throw new Error("Gateway payload length mismatch");
    payload.set(part, offset);
    offset += part.length;
  }
  if (offset !== payload.length) throw new Error("Gateway payload length mismatch");
  const verified = await verify(key, signature, payload);
  if (!verified) throw new Error("Gateway signature verification failed");
  return { frame: decodeJson(payload), proof: { payload_hex: bytesHex(payload), signature_hex: bytesHex(signature) } };
}

function receiptProbePayload(binding, request) {
  const uuid = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;
  if (!hasAuthenticatedBinding(binding) || !uuid.test(binding.receipt_probe_uuid ?? "")
      || [binding.characteristic_uuid, ...declaredChunks(binding)].includes(binding.receipt_probe_uuid)) {
    throw new Error("Explicit signed BLE receipt probe binding required");
  }
  if (request?.purpose !== "diagnostic_request" || request.hardware_command !== false || request.route !== "ble"
      || !/^[0-9a-f]{64}$/.test(request.fingerprint ?? "")
      || !/^[0-9a-f]{64}$/.test(request.profile_fingerprint ?? "")) throw new Error("Prepared diagnostic request required");
  for (const field of ["request_id", "plc_id", "session_id"]) {
    if (typeof request[field] !== "string" || !request[field] || request[field].length > 120) {
      throw new Error("Invalid receipt probe identity");
    }
  }
  // Never send the action, setpoints, lease or recipe to a real device in a diagnostic probe.
  const bytes = new globalThis.TextEncoder().encode(JSON.stringify({
    schema_version: 1, purpose: "receipt_probe", hardware_command: false,
    request_id: request.request_id, request_fingerprint: request.fingerprint,
    plc_id: request.plc_id, session_id: request.session_id,
  }));
  if (bytes.length > maxChunkBytes) throw new Error("Receipt probe exceeds declared frame size");
  return bytes;
}

function checkReceiptProbeIdentity(frame, binding, request) {
  if (frame.device_id !== binding.device_id || frame.plc_id !== request.plc_id
      || frame.profile_fingerprint !== request.profile_fingerprint) throw new Error("Receipt probe PLC identity mismatch");
}

function receiptProbeCurrent(request, isCurrent) {
  const now = Date.now() / 1000;
  return isCurrent() && now >= request.issued_at_s && now < request.expires_at_s;
}

function checkNewReceiptProbe(before, request) {
  const receipt = before.panel_receipt;
  // A signed receipt for these exact request bytes is enough to prevent
  // retransmission, even if the peer reports contradictory identity metadata.
  // Match the native Windows boundary; never repair or resend such a request.
  if (receipt?.request_fingerprint === request.fingerprint) {
    throw new Error("PLC already reported this request; no repeated write");
  }
}

function checkReceiptProbeResponse(before, after, request, binding) {
  const receipt = after.panel_receipt;
  if (before.boot_id !== after.boot_id || !Number.isSafeInteger(before.sequence)
      || !Number.isSafeInteger(after.sequence) || after.sequence <= before.sequence
      || !receipt || receipt.request_id !== request.request_id || receipt.request_fingerprint !== request.fingerprint
      || receipt.session_id !== request.session_id || receipt.plc_id !== request.plc_id
      || !["received", "rejected"].includes(receipt.status)) throw new Error("Receipt probe response mismatch");
  const now = Date.now() / 1000;
  if (!Number.isFinite(receipt.received_at_s) || receipt.received_at_s < request.issued_at_s
      || receipt.received_at_s >= request.expires_at_s || now >= request.expires_at_s
      || !Number.isFinite(binding.max_sample_age_s) || binding.max_sample_age_s <= 0
      || receipt.received_at_s > now || now - receipt.received_at_s > binding.max_sample_age_s) {
    throw new Error("Receipt probe response expired");
  }
}

function sameJson(left, right) {
  if (left === right) return true;
  if (!left || !right || typeof left !== "object" || typeof right !== "object"
      || Array.isArray(left) !== Array.isArray(right)) return false;
  const keys = Object.keys(left);
  return keys.length === Object.keys(right).length
    && keys.every(key => Object.prototype.hasOwnProperty.call(right, key) && sameJson(left[key], right[key]));
}

function simulationRequestPayload(binding, request, transfer) {
  const uuid = binding?.simulation_request_uuid;
  if (!hasAuthenticatedBinding(binding) || !/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/.test(uuid ?? "")
      || request?.purpose !== "diagnostic_request" || request.hardware_command !== false || request.route !== "ble"
      || transfer?.characteristic_uuid !== uuid
      || transfer.hardware_command !== false || transfer.execution_authorized !== false
      || [binding.characteristic_uuid, binding.receipt_probe_uuid, ...declaredChunks(binding)].includes(uuid)) {
    throw new Error("Explicit signed simulation request binding required");
  }
  const bytes = hexBytes(transfer.envelope_hex, /^(?:[0-9a-f]{2}){1,16384}$/);
  const envelope = decodeJson(bytes);
  const inner = envelope.request;
  if (envelope.protocol !== "agrinest-simulation-request-v1" || envelope.hardware_command !== false
      || envelope.execution_authorized !== false || inner?.purpose !== "diagnostic_request"
      || inner.hardware_command !== false || inner.route !== "ble") throw new Error("Invalid simulation request envelope");
  if (!/^[0-9a-f]{64}$/.test(request.fingerprint ?? "") || !/^[0-9a-f]{64}$/.test(request.profile_fingerprint ?? "")) {
    throw new Error("Invalid simulation request fingerprint");
  }
  if (!sameJson(inner, request)) throw new Error("Simulation request reference mismatch");
  return bytes;
}

function checkSimulationCapability(frame, binding) {
  const capability = frame.simulation_request_capability;
  if (capability?.protocol !== "agrinest-simulation-request-v1"
      || capability.characteristic_uuid !== binding.simulation_request_uuid) {
    throw new Error("Signed simulation-only PLC mailbox not confirmed");
  }
}

function checkSimulationEvidenceFreshness(frame, binding, previous = null) {
  const now = Date.now() / 1000;
  if (frame.schema_version !== 1 || typeof frame.boot_id !== "string" || !frame.boot_id
      || !Number.isSafeInteger(frame.sequence) || frame.sequence < 0
      || !Number.isFinite(binding.max_sample_age_s) || binding.max_sample_age_s <= 0
      || !frame.samples?.main) throw new Error("Invalid simulation gateway evidence");
  for (const [name, limit] of [["samples", 14], ["process", 8]]) {
    const readings = frame[name] ?? {};
    const keys = Object.keys(readings);
    if (typeof readings !== "object" || Array.isArray(readings) || keys.length > limit
        || (previous && !sameJson(keys.sort(), Object.keys(previous[name] ?? {}).sort()))) {
      throw new Error("Simulation gateway observation mapping changed");
    }
    for (const key of keys) {
      const time = readings[key]?.sampled_at_s;
      if (!Number.isFinite(time) || time > now || now - time > binding.max_sample_age_s
          || (previous && !(time > previous[name]?.[key]?.sampled_at_s))) {
        throw new Error("Stale or repeated simulation gateway evidence");
      }
    }
  }
}

function simulationRequestPackets(bytes, fingerprint) {
  const tag = hexBytes(fingerprint, /^[0-9a-f]{64}$/).slice(0, 16);
  const capacity = 139;
  const count = Math.ceil(bytes.length / capacity);
  return Array.from({ length: count }, (_, index) => {
    const part = bytes.slice(index * capacity, (index + 1) * capacity);
    const packet = new Uint8Array(21 + part.length);
    packet[0] = 1;
    packet.set(tag, 1);
    const header = new DataView(packet.buffer);
    header.setUint16(17, index);
    header.setUint16(19, count);
    packet.set(part, 21);
    return packet;
  });
}

async function exchangeNativeGatewayReceiptProbe(binding, request, bridge, isCurrent, transfer) {
  if (typeof bridge.exchangeReceiptProbe !== "function") throw new Error("Native BLE receipt transport unavailable");
  if (!receiptProbeCurrent(request, isCurrent)) throw new Error("Prepared receipt probe expired or replaced");
  const result = await bridge.exchangeReceiptProbe({
    service: binding.service_uuid, manifest: binding.characteristic_uuid, chunks: declaredChunks(binding),
    probe_uuid: transfer ? binding.simulation_request_uuid : binding.receipt_probe_uuid,
    ...(transfer ? { simulation_envelope_hex: transfer.envelope_hex, max_sample_age_s: binding.max_sample_age_s } : {}),
    public_key: binding.public_key_hex, device_id: binding.device_id,
    profile_fingerprint: request.profile_fingerprint, request_id: request.request_id,
    request_fingerprint: request.fingerprint, plc_id: request.plc_id, session_id: request.session_id,
    issued_at_s: request.issued_at_s, expires_at_s: request.expires_at_s,
  });
  const before = await decodeNativeGatewayEvidence(binding, bridge, result.before_values);
  const after = await decodeNativeGatewayEvidence(binding, bridge, result.values);
  checkReceiptProbeIdentity(before.frame, binding, request);
  checkNewReceiptProbe(before.frame, request);
  if (transfer) {
    checkSimulationCapability(before.frame, binding);
    checkSimulationCapability(after.frame, binding);
    checkSimulationEvidenceFreshness(before.frame, binding);
    checkSimulationEvidenceFreshness(after.frame, binding, before.frame);
  }
  checkReceiptProbeIdentity(after.frame, binding, request);
  checkReceiptProbeResponse(before.frame, after.frame, request, binding);
  if (!receiptProbeCurrent(request, isCurrent)) throw new Error("Prepared receipt probe expired or replaced");
  return { ...after, previous_evidence: before, hardware_command: false, execution_authorized: false };
}

export async function exchangeGatewayReceiptProbe(binding, request, bluetooth = globalThis.navigator?.bluetooth,
  crypto = globalThis.crypto, timeoutMs = defaultTimeoutMs, isCurrent = () => true, transfer = null, selectedDevice = null) {
  const bytes = transfer ? simulationRequestPayload(binding, request, transfer) : receiptProbePayload(binding, request);
  if (!Number.isFinite(request.issued_at_s) || !Number.isFinite(request.expires_at_s)
      || request.expires_at_s <= request.issued_at_s) throw new Error("Invalid receipt probe expiry");
  const native = nativeGatewayBridge();
  if (native) {
    if (selectedDevice) throw new Error("Native BLE must select its own device");
    return exchangeNativeGatewayReceiptProbe(binding, request, native, isCurrent, transfer);
  }
  if (typeof crypto?.subtle?.verify !== "function") throw new Error("Web Crypto unavailable");
  const verify = (key, signature, payload) => verifyWebSignature(crypto, key, signature, payload);
  return readGatt(binding, bluetooth, async (read, writeConfirmed) => {
    const before = await readSignedPayload(binding, read, verify);
    checkReceiptProbeIdentity(before.frame, binding, request);
    checkNewReceiptProbe(before.frame, request);
    const canWrite = () => receiptProbeCurrent(request, isCurrent);
    if (!canWrite()) throw new Error("Prepared receipt probe expired or replaced");
    if (transfer) {
      checkSimulationCapability(before.frame, binding);
      checkSimulationEvidenceFreshness(before.frame, binding);
      for (const packet of simulationRequestPackets(bytes, request.fingerprint)) {
        await writeConfirmed(binding.simulation_request_uuid, packet, canWrite);
      }
    } else {
      await writeConfirmed(binding.receipt_probe_uuid, bytes, canWrite);
    }
    const after = await readSignedPayload(binding, read, verify);
    if (transfer) {
      checkSimulationCapability(after.frame, binding);
      checkSimulationEvidenceFreshness(after.frame, binding, before.frame);
    }
    checkReceiptProbeIdentity(after.frame, binding, request);
    checkReceiptProbeResponse(before.frame, after.frame, request, binding);
    if (!isCurrent()) throw new Error("Prepared receipt probe replaced");
    return { ...after, previous_evidence: before, hardware_command: false, execution_authorized: false };
  }, timeoutMs, selectedDevice);
}

// Legacy unsigned frames remain available for diagnostics, never authenticated reads.
export async function readGatewayEvidence(binding, bluetooth = globalThis.navigator?.bluetooth,
  crypto = globalThis.crypto, timeoutMs = defaultTimeoutMs) {
  const native = nativeGatewayBridge();
  if (native) {
    if (!hasAuthenticatedBinding(binding)) throw new Error("Authenticated BLE binding is required");
    return readNativeGateway(binding, native);
  }
  if (binding?.public_key_hex != null || binding?.frame_characteristic_uuids != null) {
    if (!hasAuthenticatedBinding(binding)) throw new Error("Authenticated BLE binding is required");
    if (typeof crypto?.subtle?.verify !== "function") throw new Error("Web Crypto is unavailable on this runtime");
    return readGatt(binding, bluetooth, (read) => readSignedPayload(binding, read,
      (key, signature, payload) => verifyWebSignature(crypto, key, signature, payload)), timeoutMs);
  }
  return readGatt(binding, bluetooth,
    async (read) => ({ frame: decodeJson(await read(binding.characteristic_uuid, maxFrameBytes)), proof: null }), timeoutMs);
}

// A monitoring reader reuses exactly one operator-selected device. It never
// retries a failed cycle or scans for a replacement. Each bounded read closes GATT.
export function createGatewayMonitorReader(binding, bluetooth = globalThis.navigator?.bluetooth,
  crypto = globalThis.crypto, timeoutMs = defaultTimeoutMs) {
  if (!hasAuthenticatedBinding(binding)) throw new Error("Authenticated BLE binding is required");
  const native = nativeGatewayBridge();
  let device = null;
  const selection = native ? { id: bytesHex(crypto.getRandomValues(new Uint8Array(16))) } : {};
  const controller = new AbortController();
  let stopped = false;
  let busy = false;
  return {
    async stop() {
      stopped = true;
      controller.abort();
      if (device?.gatt?.connected) device.gatt.disconnect();
      if (native) await native.cancelMonitor({ monitor_id: selection.id });
    },
    async read() {
      if (stopped || busy) throw new Error("BLE monitoring stopped or busy");
      busy = true;
      try {
        if (native) {
          const result = await readNativeGateway(binding, native, selection);
          if (stopped) throw new Error("BLE monitoring stopped");
          return result;
        }
        if (typeof bluetooth?.requestDevice !== "function" || typeof crypto?.subtle?.verify !== "function") {
          throw new Error("Authenticated Web Bluetooth unavailable");
        }
        device ??= await bluetooth.requestDevice({ filters: [{ services: [binding.service_uuid] }] });
        if (stopped) throw new Error("BLE monitoring stopped");
        const result = await readGatt(binding, bluetooth, (read) => readSignedPayload(binding, read,
          (key, signature, payload) => verifyWebSignature(crypto, key, signature, payload)), timeoutMs, device, controller.signal);
        if (stopped) throw new Error("BLE monitoring stopped");
        return result;
      } catch (error) {
        stopped = true;
        if (native) await native.cancelMonitor({ monitor_id: selection.id });
        throw error;
      } finally { busy = false; }
    },
  };
}

export async function readGatewayFrame(...args) {
  return (await readGatewayEvidence(...args)).frame;
}

function validSampleTimes(value) {
  return value !== null && typeof value === "object" && !Array.isArray(value)
    && Object.keys(value).length <= 14
    && Object.entries(value).every(([channel, time]) =>
      /^(main|[A-L]|direct)$/.test(channel) && Number.isFinite(time) && time >= 0);
}

function validProcessTimes(value) {
  return value !== null && typeof value === "object" && !Array.isArray(value)
    && Object.keys(value).length <= 8
    && Object.entries(value).every(([name, time]) =>
      /^(pressure|level|ec|ec_inlet|ph|ph_inlet|temperature|temperature_inlet)$/.test(name) && Number.isFinite(time) && time >= 0);
}

function validCheckpoint(value, fingerprint) {
  return value !== null && typeof value === "object" && !Array.isArray(value)
    && value.profile_fingerprint === fingerprint
    && typeof value.boot_id === "string" && value.boot_id.length > 0 && value.boot_id.length <= 120
    && Number.isSafeInteger(value.sequence) && value.sequence >= 0
    && (value.sample_times === undefined || validSampleTimes(value.sample_times))
    && (value.process_times === undefined || validProcessTimes(value.process_times));
}

function processCheckpointMatches(checkpoint, frame, previous) {
  const times = checkpoint.process_times ?? {};
  const samples = Object.entries(frame.process ?? {});
  return validProcessTimes(times) && Object.keys(times).length === samples.length
    && samples.every(([name, sample]) => times[name] === sample.sampled_at_s
      && (previous?.process_times?.[name] === undefined || times[name] > previous.process_times[name]));
}

function checkpointMatchesFrame(checkpoint, frame, previous) {
  const times = checkpoint.sample_times;
  if (!validSampleTimes(times) || !frame.samples || typeof frame.samples !== "object") return false;
  const samples = Object.entries(frame.samples);
  if (!samples.length || Object.keys(times).length !== samples.length) return false;
  return samples.every(([channel, sample]) => times[channel] === sample.sampled_at_s
    && (previous?.sample_times?.[channel] === undefined || times[channel] > previous.sample_times[channel]));
}

// The native shell stores checkpoints outside the WebView, with atomic compare-and-set.
// Browser installations keep the existing same-origin Web Locks and localStorage path.
export function gatewayCheckpointBackend() {
  const native = nativeGatewayBridge();
  if (!native) {
    if (typeof globalThis.navigator?.locks?.request !== "function") {
      throw new Error("Safe BLE checkpoint storage is unavailable on this runtime");
    }
    return {};
  }
  const nativeKey = (key) => key.split("::")[1];
  return { storage: {
    async getItem(key) {
      return (await native.getCheckpoint({ key: nativeKey(key) })).value;
    },
    async compareAndSet(key, expected, next) {
      return (await native.compareCheckpoint({ key: nativeKey(key), expected, next })).saved === true;
    },
  } };
}

async function commitCheckpoint(storage, key, raw, serialized) {
  if (typeof storage.compareAndSet === "function") {
    if (!await storage.compareAndSet(key, raw, serialized)) throw new Error("BLE checkpoint changed or could not be saved");
  } else {
    storage.setItem(key, serialized);
  }
  if (await storage.getItem(key) !== serialized) throw new Error("BLE checkpoint could not be saved");
}

function durableRecovery(review, previous, requirePersistedHistory, requireAuthentication, recoverFromBootId) {
  const recovery = requirePersistedHistory && requireAuthentication && review.boot_recovered === true
    && typeof recoverFromBootId === "string" && (previous === null || previous.boot_id === recoverFromBootId);
  const reconcile = requirePersistedHistory && requireAuthentication && review.client_checkpoint_retired === true
    && previous !== null && review.previous_checkpoint?.profile_fingerprint === previous.profile_fingerprint
    && review.previous_checkpoint?.boot_id === review.checkpoint?.boot_id
    && previous.boot_id !== review.checkpoint?.boot_id;
  if ((requirePersistedHistory && review.history_persisted !== true)
      || (review.boot_recovered === true && !recovery)
      || (review.client_checkpoint_retired === true && !reconcile)) throw new Error("Invalid durable BLE review");
  return recovery || reconcile;
}

// Serialize checkpoint read, review and durable update across browser windows.
export async function reviewGatewayCheckpoint({ fingerprint, frame, reviewFrame, isCurrent,
  storage = globalThis.localStorage, locks = globalThis.navigator?.locks, timeoutMs = defaultTimeoutMs,
  requireAuthentication = false, requirePersistedHistory = false, recoverFromBootId = null }) {
  const atomic = typeof storage?.compareAndSet === "function";
  if (!storage || (!atomic && typeof locks?.request !== "function")) {
    throw new Error("Safe BLE checkpoint storage is unavailable on this runtime");
  }
  const key = "horticalc.gateway_checkpoint.v1::" + fingerprint;
  const controller = new AbortController();
  let expired = false;
  let timer;
  const current = () => !expired && isCurrent();
  const deadline = new Promise((_, reject) => {
    timer = setTimeout(() => {
      expired = true;
      reject(new Error("Gateway review timed out"));
      controller.abort();
    }, timeoutMs);
  });
  const transaction = async () => {
    if (!current()) return null;
    const raw = await storage.getItem(key);
    if (!current()) return null;
    const previous = raw === null ? null : JSON.parse(raw);
    if (raw !== null && !validCheckpoint(previous, fingerprint)) {
      throw new Error("Invalid saved BLE checkpoint; review the equipment binding");
    }
    const review = await Promise.race([reviewFrame(previous), deadline]);
    if (!current()) return null;
    if (review.accepted !== true) return review;
    const checkpoint = review.checkpoint;
    const recovery = durableRecovery(review, previous, requirePersistedHistory, requireAuthentication, recoverFromBootId);
    if (!validCheckpoint(checkpoint, fingerprint) || frame.profile_fingerprint !== fingerprint
        || checkpoint.boot_id !== frame.boot_id || checkpoint.sequence !== frame.sequence
        || !checkpointMatchesFrame(checkpoint, frame, previous)
        || !processCheckpointMatches(checkpoint, frame, previous)
        || (previous !== null && (previous.boot_id === checkpoint.boot_id
          ? previous.sequence >= checkpoint.sequence : !recovery))
        || review.hardware_command !== false || review.live_measurement !== false
        || review.device_authentication_verified !== requireAuthentication || review.automatic_restart_allowed !== false) {
      throw new Error("Invalid BLE review response");
    }
    const serialized = JSON.stringify(checkpoint);
    await commitCheckpoint(storage, key, raw, serialized);
    const diagnosticPrevious = recovery
      ? (review.client_checkpoint_retired === true ? review.previous_checkpoint : null)
      : (requirePersistedHistory ? review.previous_checkpoint ?? previous : previous);
    return current() ? { ...review, previous_checkpoint: diagnosticPrevious } : null;
  };
  const operation = Promise.resolve().then(() => atomic
    ? transaction() : locks.request(key, { signal: controller.signal }, transaction));
  try {
    return await Promise.race([operation, deadline]);
  } finally {
    clearTimeout(timer);
  }
}
