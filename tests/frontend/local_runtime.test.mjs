import assert from "node:assert/strict";
import test from "node:test";

test("the active offline runtime opens while an update waits for clients to close", async (t) => {
  const active = { state: "activated" };
  const waiting = new globalThis.EventTarget();
  waiting.state = "installed";
  const registration = { active, waiting };
  const globals = {
    document: { querySelector: () => ({ content: "local" }) },
    window: {},
    navigator: {
      locks: { request: async (_name, _options, callback) => callback({}) },
      serviceWorker: {
        register: async () => registration,
        ready: Promise.resolve(registration),
      },
    },
    Worker: class {
      postMessage({ id, path }) {
        this.onmessage({ data: {
          id,
          response: { status: 200, body: JSON.stringify({ path }) },
        } });
      }
    },
  };
  for (const [name, value] of Object.entries(globals)) {
    const original = Object.getOwnPropertyDescriptor(globalThis, name);
    Object.defineProperty(globalThis, name, { value, configurable: true });
    t.after(() => {
      if (original) Object.defineProperty(globalThis, name, original);
      else delete globalThis[name];
    });
  }
  const { request } = await import("../../frontend/runtime/client.js");
  let response;
  const requestDone = request("/health").then((value) => { response = value; });
  await new Promise((resolve) => globalThis.setImmediate(resolve));
  assert.ok(response, "The active version must not wait for the pending worker");
  assert.deepEqual(await response.json(), { path: "/health" });
  await requestDone;
});
