// Explicit build-time selection: desktop remains HTTP, packaged apps always local.
const local = globalThis.document?.querySelector('meta[name="horticalc-runtime"]')?.content === "local";
let transport;
let counter = 0;
const pending = new Map();

async function acquireWebLock() {
  if (!navigator.locks) throw new Error("This browser does not support safe local database locking.");
  await new Promise((resolve, reject) => {
    navigator.locks.request("horticalc-local-database", { ifAvailable: true }, async (lock) => {
      if (!lock) {
        reject(new Error("Horticalc is already open in another tab."));
        return;
      }
      resolve();
      await new Promise(() => {}); // Lock is released when the document is destroyed.
    }).catch(reject);
  });
}

async function prepare() {
  const native = window.Capacitor?.isNativePlatform?.() === true;
  if (!native) {
    await acquireWebLock();
    if (!navigator.serviceWorker) throw new Error("Offline installation requires a service worker.");
    const registration = await navigator.serviceWorker.register(new URL("../offline-sw.js", import.meta.url));
    // An update waits for the current clients to close. Let those clients
    // continue using the active bundle, and wait only on first installation.
    const installing = registration.active ? null : registration.installing || registration.waiting;
    if (installing) {
      await new Promise((resolve, reject) => {
        function checkState() {
          if (installing.state === "activated") resolve();
          else if (installing.state === "redundant") reject(new Error("Offline asset installation failed."));
        }
        installing.addEventListener("statechange", checkState);
        checkState();
      });
    }
    await navigator.serviceWorker.ready;
  }
  // WKWebView custom-scheme workers are not consistently available. The same
  // local runtime is loaded directly on iOS, not replaced by a remote API.
  if (native && window.Capacitor.getPlatform() === "ios") {
    const { localEngineRequest } = await import("./local_engine.js");
    return localEngineRequest;
  }
  const worker = new globalThis.Worker(new URL("./local_worker.js", import.meta.url), { type: "module" });
  let failure;
  worker.onmessage = ({ data }) => {
    const request = pending.get(data.id);
    if (!request) return;
    pending.delete(data.id);
    if (data.error) request.reject(new Error(data.error));
    else request.resolve(data.response);
  };
  worker.onerror = (error) => {
    failure = new Error(error.message || "Local Python worker stopped.");
    for (const request of pending.values()) request.reject(failure);
    pending.clear();
    worker.terminate();
  };
  return (method, path, body) => new Promise((resolve, reject) => {
    if (failure) return reject(failure);
    const id = ++counter;
    pending.set(id, { resolve, reject });
    worker.postMessage({ id, method, path, body });
  });
}

async function requestLocal(url, options) {
  transport ||= prepare();
  const send = await transport;
  const response = await send(options.method || "GET", url, options.body || "");
  return new globalThis.Response(response.body || null, {
    status: response.status,
    headers: { "Content-Type": "application/json" },
  });
}

export function request(url, options) {
  return local ? requestLocal(url, options || {}) : fetch(url, options);
}

export const isLocalRuntime = () => local;
