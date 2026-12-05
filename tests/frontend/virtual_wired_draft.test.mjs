import assert from "node:assert/strict";
import test from "node:test";
import { virtualWiredControls } from "../../frontend/app/virtual_wired_view.js";

class Element extends globalThis.EventTarget {
  constructor(tag = "") { super(); this.tag = tag; this.children = []; this.value = ""; this.textContent = ""; this.dataset = {}; this.isConnected = true; }
  setAttribute() {}
  append(...children) { this.children.push(...children); }
  replaceChildren(...children) { this.children = children; if (this.tag === "select") this.value = children[0]?.value || ""; }
  find(id) { return this.id === id ? this : this.children.map(child => child.find?.(id)).find(Boolean); }
}
test("PLC virtual draft survives presentation redraw, never restores results or bypasses pending profile", async () => {
  const priorDocument = Object.getOwnPropertyDescriptor(globalThis, "document");
  const priorWindow = Object.getOwnPropertyDescriptor(globalThis, "window");
  Object.defineProperty(globalThis, "document", { configurable: true, value: { createElement: tag => new Element(tag) } });
  Object.defineProperty(globalThis, "window", { configurable: true, value: { Option: class { constructor(text, value) { this.text = text; this.value = value; } } } });
  try {
    const panel = new Element();
    const profile = { transport: "modbus_tcp", modbus_read: { meters: { A: {}, B: {} } } };
    let resolveRead;
    let calls = 0;
    const args = { panel, request: { equipment_profile: profile }, equipmentProfileCurrent: value => value === profile,
      api: { previewModbusRead: () => { calls++; return new Promise(resolve => { resolveRead = resolve; }); } },
      t: value => value, textElement: (tag, text) => Object.assign(new Element(tag), { textContent: text }) };
    const first = virtualWiredControls(args);
    first.refresh();
    first.section.open = true;
    first.section.find("stockVirtualWiredChannel").value = "B";
    first.section.find("stockVirtualWiredWords").value = "۱۲ ۳۴";
    first.section.find("stockVirtualWiredRun").dispatchEvent(new Event("click"));
    assert.equal(calls, 1);
    const draft = first.captureDraft();
    first.section.isConnected = false;
    const second = virtualWiredControls(args);
    second.refresh(draft);
    assert.equal(second.section.open, true);
    assert.equal(second.section.find("stockVirtualWiredChannel").value, "B");
    assert.equal(second.section.find("stockVirtualWiredWords").value, "۱۲ ۳۴");
    assert.equal(second.section.find("stockVirtualWiredResult").textContent, "");
    resolveRead({ simulated: true, live_measurement: false, hardware_command: false, authorization: "not_authorized" });
    await Promise.resolve();
    assert.equal(first.section.find("stockVirtualWiredResult").textContent, "");
    panel.dataset.wiredPending = "true";
    second.refresh(draft);
    const button = second.section.find("stockVirtualWiredRun");
    assert.equal(button.disabled, true);
    assert.equal(second.section.find("stockVirtualWiredWords").value, "");
    button.dispatchEvent(new Event("click"));
    assert.equal(calls, 1);
  } finally {
    if (priorDocument) Object.defineProperty(globalThis, "document", priorDocument); else delete globalThis.document;
    if (priorWindow) Object.defineProperty(globalThis, "window", priorWindow); else delete globalThis.window;
  }
});
