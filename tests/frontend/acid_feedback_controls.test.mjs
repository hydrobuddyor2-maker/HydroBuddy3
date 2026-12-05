import assert from "node:assert/strict";
import { test } from "node:test";
import { createAcidFeedbackView } from "../../frontend/app/acid_feedback_view.js";
import { createLatestRequestGate } from "../../frontend/request_gate.js";

// Test-only minimal DOM and deferred API responses to reproduce the race.
class Element {
  constructor(tag, text = "") { this.tag = tag; this.textContent = text; this.children = []; this.events = {}; this.dataset = {}; this.value = ""; this.checked = false; this.disabled = false; }
  append(...children) { this.children.push(...children); }
  replaceChildren(...children) { this.children = children; }
  setAttribute() {}
  addEventListener(name, callback) { this.events[name] = callback; }
  get options() { return this.children; }
  find(predicate) { if (predicate(this)) return this; for (const child of this.children) { const result = child.find(predicate); if (result) return result; } return undefined; }
}
const tick = () => new Promise(resolve => globalThis.setImmediate(resolve));
function deferred() { let resolve; const promise = new Promise(done => { resolve = done; }); return { promise, resolve }; }

test("C16.4 stale response cannot strand continuation or apply an obsolete observation", async () => {
  const previous = globalThis.document;
  globalThis.document = { createElement: tag => new Element(tag) };
  try {
    const initial = { session_id: "test", profile_fingerprint: "profile", acid_receipt_fingerprint: "receipt",
      profile: { ph_reagent_channels: { acid: "A" }, flowmeters: { main: { raw_unit: "x" }, A: { raw_unit: "x" } } },
      counter_baselines: { main: { epoch: "e" }, A: { epoch: "e" } }, mode_settings: {} };
    const profile = initial.profile;
    const gate = createLatestRequestGate();
    const simulation = { source: "bounded_software_simulation", hardware_command: false, stop_latched: false,
      history: [{ report: { mode_review: {} } }] };
    let pending = null;
    let requests = 0;
    const api = { validateEquipmentProfile: async () => ({ fingerprint: "profile" }), planStocks: async () => {
      requests += 1; return pending ? pending.promise : { session_trace: simulation };
    } };
    const view = createAcidFeedbackView({ api, t: key => key, textElement: (tag, text) => new Element(tag, text),
      getPayload: () => ({}), getInitial: () => initial, getProfile: () => profile,
      getConfirmedAcidReceipt: () => "receipt", isCurrent: () => true, requestGate: gate });
    const start = view.panel.find(e => e.id === "stockAcidFeedbackStart");
    const advance = view.panel.find(e => e.id === "stockAcidFeedbackAdvance");
    const setFields = element => { if (element.dataset.acidFeedbackField) element.value = "1"; element.children.forEach(setFields); };
    setFields(view.panel);
    await start.events.click();
    assert.equal(advance.disabled, false);
    pending = deferred();
    const first = advance.events.click();
    await tick();
    assert.equal(requests, 2);
    assert.equal(advance.disabled, true);
    const field = view.panel.find(e => e.dataset.acidFeedbackField === "main_raw");
    field.value = "2"; field.events.input();
    pending.resolve({ session_trace: { ...simulation, stop_latched: true } });
    await first;
    assert.equal(advance.disabled, false, "stale observation must not latch or strand the view");
    pending = null;
    await advance.events.click();
    assert.equal(requests, 3);
    assert.equal(advance.disabled, false);
    view.clear();
    assert.equal(advance.disabled, true);
  } finally { globalThis.document = previous; }
});

test("C16.7 a stopped simulation cannot reuse its session ID after the controls are rebuilt", async () => {
  const previous = globalThis.document;
  globalThis.document = { createElement: tag => new Element(tag) };
  try {
    const sessionStates = new Map();
    let requests = 0;
    const profile = {};
    let initial = { session_id: "stopped-session", profile_fingerprint: "profile", acid_receipt_fingerprint: "receipt" };
    const api = {
      validateEquipmentProfile: async () => ({ fingerprint: "profile" }),
      planStocks: async () => {
        requests += 1;
        return { session_trace: { source: "bounded_software_simulation", hardware_command: false, stop_latched: true,
          history: [{ report: { mode_review: {}, stop_reasons: [] } }] } };
      },
    };
    const build = () => createAcidFeedbackView({ api, t: key => key, textElement: (tag, text) => new Element(tag, text),
      getPayload: () => ({}), getInitial: () => initial, getProfile: () => profile,
      getConfirmedAcidReceipt: () => "receipt", isCurrent: () => true, requestGate: createLatestRequestGate(), sessionStates });
    const start = async view => {
      const setFields = element => {
        if (element.dataset.acidFeedbackField) element.value = "1";
        element.children.forEach(setFields);
      };
      setFields(view.panel);
      await view.panel.find(e => e.id === "stockAcidFeedbackStart").events.click();
    };
    await start(build());
    assert.equal(requests, 1);
    const rebuilt = build();
    await start(rebuilt);
    assert.equal(requests, 1, "a stopped session must be rejected before submitting a second trace");
    assert.ok(rebuilt.panel.find(e => e.textContent.includes("Stopped simulation: use a new confirmed session ID")));
    initial = { ...initial, session_id: "new-confirmed-session" };
    await start(rebuilt);
    assert.equal(requests, 2, "an explicitly confirmed new session can be simulated");
  } finally { globalThis.document = previous; }
});
