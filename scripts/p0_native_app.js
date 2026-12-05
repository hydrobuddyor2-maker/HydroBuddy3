// CI-only native WebView integration smoke. Never shipped in clean packages.
import * as api from "./app/api.js";
import { check, sameDoses, until, exerciseOriginalUI } from "./p0-ui-scenario.js";

const platform = window.Capacitor.getPlatform();
const files = window.Capacitor.Plugins.Filesystem;
const modeKey = "horticalc-p0-native-stage";
async function emit(name, report) {
  await files.writeFile({ path: name + ".json", directory: "DATA", encoding: "utf8", data: JSON.stringify(report) });
  console.log("P0_NATIVE_" + name, JSON.stringify(report));
}

function assertParity(actual, expected) {
  check(Object.keys(actual).length === Object.keys(expected).length, "Different element count");
  for (const [key, value] of Object.entries(expected)) {
    check(Number.isFinite(actual[key]) && Math.abs(actual[key] - value) < 1e-6, "Parity: " + key);
  }
}

async function solveAndSave(fixture, name) {
  const water = fixture.water_raw;
  const saved = await api.saveWaterProfileData({ name, mg_per_l: water, osmosis_percent: 0 });
  const measured = await api.fetchWaterProfileData(saved.filename);
  check(measured.mg_per_l.NH4 === "Trace" && measured.mg_per_l.Mn === "<0.01", "Unknown evidence lost");
  const result = await api.solve({
    liters: 1000,
    targets: fixture.profile.targets_mg_per_l,
    water_profile: { mg_per_l: water, osmosis_percent: 0 },
    fertilizers_allowed: fixture.products.map((item) => item.name),
    solver_config: { balanced_nutrients: true },
  });
  const achieved = result.achieved_elements_mg_per_l;
  check(result.nutrient_diagnostics.feasibility.application_status === "draft_only", "Scientific status lost");
  check(Math.abs(achieved.N_total - 117.51197864468155) < 1e-6 && achieved.K === 156, "Desktop parity failed");
  const savedRecipe = await api.saveRecipeData({
    name, liters: 1000, fertilizers: result.fertilizers, water_profile: saved.filename,
  });
  const reopened = await api.fetchRecipeData(savedRecipe.filename);
  check(sameDoses(reopened.fertilizers, result.fertilizers), "Saved dose mismatch");
  const calc = await api.calculate({ liters: 1000, fertilizers: reopened.fertilizers, water_mg_l: measured.mg_per_l });
  assertParity(calc.elements_mg_per_l, achieved);
  const history = await api.fetchSolverHistory();
  check(history.entries.length > 0, "Missing local solver history");
  return { waterFilename: saved.filename, filename: savedRecipe.filename, elements: achieved, fertilizers: result.fertilizers };
}

// RFC 6979 A.2.5 P-256/SHA-256 "sample" vector: public key and signature only.
// The installed app invokes its real JCA/CryptoKit provider, not an injected BLE fake.
async function exerciseNativeBle(mode) {
  const bridge = window.Capacitor.Plugins.AgrinestBle;
  check(bridge != null, "Native BLE bridge missing");
  const status = await bridge.status();
  check(status.platform === platform && status.read_only === false && status.receipt_probe_only === false && status.simulation_request_transfer === true
    && status.execution_authorized === false, "Wrong native BLE bridge or execution boundary");
  const vector = {
    public_key: "0460fed4ba255a9d31c961eb74c6356d68c049b8923b61fa6ce669622e60f29fb67903fe1008b8bc99a41ae9e95628bc64f2f1b20c2d7e9f5177a3c294d4462299",
    payload: "73616d706c65",
    signature: "efd48b2aacb6a8fd1140dd9cd45e81d69d2c877b56aaf991c34d0ea84eaf3716f7cb1c942d657c41d436c7a1b6e29f65f3e900dbb9aff4064dc4ab2f843acda8",
  };
  check((await bridge.verifySignature(vector)).verified === true, "Native ECDSA did not verify standard vector");
  check((await bridge.verifySignature({ ...vector, payload: "73616d706c64" })).verified === false, "Native ECDSA accepted modified bytes");
  let rejected = false;
  try { await bridge.readFrame({ service: "not-a-uuid", manifest: "invalid", chunks: [] }); }
  catch (error) { rejected = /invalid/i.test(String(error)); }
  check(rejected, "Native BLE accepted malformed binding");
  let probeRejected = false;
  try {
    await bridge.exchangeReceiptProbe({ service: "12345678-1234-1234-1234-123456789abc",
      manifest: "87654321-4321-4321-4321-cba987654321", chunks: ["11111111-1234-1234-1234-123456789abc"],
      probe_uuid: "87654321-4321-4321-4321-cba987654321" });
  } catch (error) { probeRejected = /invalid/i.test(String(error)); }
  check(probeRejected, "Native BLE accepted a probe UUID overlapping a read characteristic");
  const now = Date.now() / 1000;
  let simulationRejected = false;
  try {
    await bridge.exchangeReceiptProbe({
      service: "12345678-1234-1234-1234-123456789abc", manifest: "87654321-4321-4321-4321-cba987654321",
      chunks: ["11111111-1234-1234-1234-123456789abc"], probe_uuid: "44444444-1234-1234-1234-123456789abc",
      public_key: vector.public_key, device_id: "gateway", profile_fingerprint: "a".repeat(64),
      request_id: "r1", request_fingerprint: "b".repeat(64), plc_id: "plc", session_id: "session",
      issued_at_s: now - 1, expires_at_s: now + 20, simulation_envelope_hex: "7b7d",
    });
  } catch (error) { simulationRejected = /invalid/i.test(String(error)); }
  check(simulationRejected, "Native BLE accepted a malformed simulation envelope");
  const key = "f".repeat(64);
  const old = JSON.stringify({ profile_fingerprint: key, boot_id: "native-test", sequence: 1, sample_times: { main: 10 } });
  const next = JSON.stringify({ profile_fingerprint: key, boot_id: "native-test", sequence: 2, sample_times: { main: 11 } });
  const expected = mode === "connected" ? null : old;
  const target = mode === "connected" ? old : next;
  check((await bridge.getCheckpoint({ key })).value === expected, "Native BLE checkpoint lost across app lifecycle");
  check((await bridge.compareCheckpoint({ key, expected: "wrong", next: target })).saved === false, "Native BLE accepted stale checkpoint update");
  check((await bridge.compareCheckpoint({ key, expected, next: target })).saved === true, "Native BLE checkpoint save failed");
  check((await bridge.getCheckpoint({ key })).value === target, "Native BLE checkpoint readback failed");
  const webKey = "horticalc.gateway_checkpoint.v1::" + key;
  localStorage.setItem(webKey, "webview-only");
  localStorage.removeItem(webKey);
  check((await bridge.getCheckpoint({ key })).value === target, "WebView data removal changed native checkpoint");
  return { bridge: true, signature: true, tamper_rejected: true, invalid_binding_rejected: true,
    receipt_probe_invalid_binding_rejected: true, execution_authorized: false,
    checkpoint: true, checkpoint_reopened: mode === "relaunch", physical_gatt_verified: false };
}

async function verifyCoreGateway() {
  const payload = await fetch("./c10-signed-fixture.json").then((response) => response.json());
  const report = await api.reviewGatewayFrame(payload);
  check(report.accepted && report.device_authentication_verified && !report.hardware_command && !report.live_measurement,
    "Local Python BLE signature failed: " + JSON.stringify(report));
  payload.frame.samples.main.raw = 43;
  const rejected = await api.reviewGatewayFrame(payload);
  check(!rejected.accepted && rejected.reasons.includes("gateway_signature_invalid"), "Local Python accepted modified data");
  return true;
}

async function main() {
  check(window.Capacitor.isNativePlatform(), "Not a native application");
  const health = await api.getJson("/health", "Local API health failed");
  check(health.status === "ok", "Local API health");
  await until(() => document.querySelectorAll("#profileSelect option").length > 2, "Original UI boot");
  const fixture = await fetch("./p0-fixture.json").then((response) => response.json());
  const previous = localStorage.getItem(modeKey);
  const mode = previous ? "relaunch" : "connected";
  const current = await solveAndSave(fixture, "Native_" + mode);
  if (previous) {
    const saved = JSON.parse(previous);
    const earlier = await api.fetchRecipeData(saved.filename);
    const water = await api.fetchWaterProfileData(saved.waterFilename);
    check(water.mg_per_l.NH4 === "Trace", "Cold restart lost water evidence");
    check(sameDoses(earlier.fertilizers, saved.fertilizers), "Cold restart lost recipe");
    assertParity(current.elements, saved.elements);
    check(sameDoses(current.fertilizers, saved.fertilizers), "Cold restart changed doses");
  }
  const uiResult = await exerciseOriginalUI(fixture, "Native_UI_" + mode, current.fertilizers);
  await emit("c8-" + mode, { platform, mode, ui: true, reopened: Boolean(previous), uiResult });
  let ble;
  try {
    ble = await exerciseNativeBle(mode);
    ble.core_signature_verified = await verifyCoreGateway();
  } catch (error) {
    // Collect both lifecycle results; the original shell C10 assertions still fail the job.
    ble = { error: String(error), stack: error.stack };
    await emit("c10-" + mode + "-failed", { platform, mode, ...ble });
  }
  if (!previous) localStorage.setItem(modeKey, JSON.stringify(current));
  await emit(mode, {
    platform, mode, native: true, ui: true, reopened: Boolean(previous), parity: Boolean(previous),
    onlineSignal: navigator.onLine, uiResult, ble, ...current,
  });
}

main().catch(async (error) => {
  console.error("P0_NATIVE_FAILED", String(error), error.stack);
  try { await emit("failed", { error: String(error), stack: error.stack, platform }); } catch (writeError) {
    console.error("P0_NATIVE_WRITE_FAILED", String(writeError));
  }
});
