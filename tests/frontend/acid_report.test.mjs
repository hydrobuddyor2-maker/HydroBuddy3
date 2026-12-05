import assert from "node:assert/strict";
import { test } from "node:test";
import { acidReportCsv, readAcidHistory, readAcidReport, saveAcidReport } from "../../frontend/app/acid_report_view.js";

test("C16.6 archive and CSV preserve unknowns, signed difference and simulation scope", () => {
  const data = new Map();
  const storage = { getItem: key => data.get(key), setItem: (key, value) => data.set(key, value) };
  const names = [
    "observation_source", "acid_channel", "carrier_volume_liters", "carrier_flow_m3_h", "acid_flow_l_per_h",
    "planned_flow_l_per_h", "carrier_sampled_at_s", "acid_sampled_at_s", "carrier_counter_status",
    "acid_counter_status", "carrier_counter_sampled_at_s", "acid_counter_sampled_at_s",
    "sensor_evidence_status", "feedback_status", "protection_status", "acknowledgement",
    "ph_inlet", "ph_inlet_sampled_at_s", "ph_inlet_status", "ph_inlet_quality", "ph", "ph_sampled_at_s",
    "ph_status", "ph_quality", "temperature_inlet", "temperature_inlet_sampled_at_s", "temperature_inlet_status",
    "temperature_inlet_quality", "temperature", "temperature_sampled_at_s", "temperature_status", "temperature_quality",
  ];
  const row = { ...Object.fromEntries(names.map(name => [name, null])), index: 0, evaluated_at_s: 101,
    planned_liters: 2, observed_liters: 0, difference_liters: -2, stop_required: false, warnings: ["bad, sample", "=unsafe"] };
  const report = { schema: "agrinest.acid-simulation-report", schema_version: 1,
    source: "bounded_software_simulation", session_id: "=unsafe", fingerprint: "a".repeat(64),
    hardware_command: false, execution_authorized: false, live_measurement: false,
    equipment_profile_fingerprint: "b".repeat(64), receipt_fingerprint: "c".repeat(64), target_ph: 6,
    reserved_simulation_liters: 0.1, stop_latched: false, rows: [row],
    upstream_review: { recipe_changed: false, automatic_recalculation: false, status: "review_required",
      observation_scope: "supplied_simulation_evidence_only", planned_liters: 2, observed_liters: 0, difference_liters: -2 } };
  assert.equal(saveAcidReport(report, storage), true);
  assert.deepEqual(readAcidReport(storage), report);
  const older = { ...report, session_id: "previous", fingerprint: "d".repeat(64) };
  const archiveKey = [...data.keys()][0];
  data.set(archiveKey, JSON.stringify(older));
  assert.deepEqual(readAcidHistory(storage), [older]);
  assert.equal(saveAcidReport(report, storage), true);
  assert.equal(saveAcidReport(report, storage), true);
  assert.deepEqual(readAcidHistory(storage), [report, older]);
  assert.equal(saveAcidReport({ ...report, session_id: "conflict" }, storage), false);
  assert.deepEqual(readAcidHistory(storage), [report, older]);
  const csv = acidReportCsv(readAcidReport(storage));
  const header = csv.split("\r\n")[0].split(",").map(cell => cell.replace(/^"|"$/g, ""));
  const plannedColumn = header.indexOf("planned_liters");
  assert.ok(plannedColumn >= 0);
  assert.deepEqual(header.slice(plannedColumn, plannedColumn + 3),
    ["planned_liters", "observed_liters", "difference_liters"]);
  assert.ok(csv.includes(",2,0,-2,"));
  assert.ok(csv.includes("'=unsafe"));
  assert.ok(csv.includes('"bad, sample; =unsafe"'));
  assert.equal(saveAcidReport({ ...report, hardware_command: true }, storage), false);
  assert.equal(saveAcidReport(report, null), false);
  assert.equal(saveAcidReport({ ...report, rows: [{ ...row, ph: "unknown" }] }, storage), false);
  assert.equal(saveAcidReport({ ...report, upstream_review: { ...report.upstream_review, difference_liters: 1 } }, storage), false);
  const altered = { ...report, rows: [{ ...row, difference_liters: 1 }],
    upstream_review: { ...report.upstream_review, difference_liters: 1 } };
  assert.equal(saveAcidReport(altered, storage), false);
  // The upstream review must distinguish missing measurements from measured zero.
  assert.equal(saveAcidReport({ ...report, upstream_review: { ...report.upstream_review,
    status: "insufficient_evidence" } }, storage), false);
  const unknownRow = { ...row, observed_liters: null, difference_liters: null };
  const unknown = { ...report, fingerprint: "e".repeat(64), rows: [unknownRow],
    upstream_review: { ...report.upstream_review, observed_liters: null, difference_liters: null } };
  assert.equal(saveAcidReport(unknown, storage), false);
  assert.equal(saveAcidReport({ ...unknown, upstream_review: { ...unknown.upstream_review,
    status: "insufficient_evidence" } }, storage), true);
  // One receipt means one planned dose throughout the trace, never a silent new recipe.
  const changedPlan = { ...row, index: 1, evaluated_at_s: 102, planned_liters: 3, difference_liters: -3 };
  assert.equal(saveAcidReport({ ...report, rows: [row, changedPlan], upstream_review: {
    ...report.upstream_review, planned_liters: 3, difference_liters: -3 } }, storage), false);
  const inaccessible = { getItem() { throw new Error("blocked"); }, setItem() { throw new Error("blocked"); } };
  assert.equal(saveAcidReport(report, inaccessible), false);
  assert.equal(readAcidReport(inaccessible), null);
});
