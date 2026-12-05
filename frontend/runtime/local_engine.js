// The single product API in a local Python runtime. Never sends API requests to a host.
const asset = (path) => new URL("../" + path, import.meta.url).href;
let boot;
let queue = Promise.resolve();
let storageFailed = false;

function sync(runtime, populate) {
  return new Promise((resolve, reject) => {
    runtime.FS.syncfs(populate, (error) => error ? reject(error) : resolve());
  });
}

async function start() {
  console.info("P0_RUNTIME: load interpreter");
  const { loadPyodide } = await import(asset("pyodide/pyodide.mjs"));
  const runtime = await loadPyodide({ indexURL: asset("pyodide/") });
  console.info("P0_RUNTIME: load scientific libraries");
  await runtime.loadPackage(["numpy", "scipy", "pyyaml", "micropip", "cryptography"]);
  const manifest = await fetch(asset("runtime-wheels.json")).then((response) => {
    if (!response.ok) throw new Error("Missing packaged API dependencies");
    return response.json();
  });
  const wheelUrls = manifest.map((name) => asset("wheels/" + name));
  // micropip 0.11.1 rejects capacitor:// wheel URLs. Fetch the exact
  // bundled wheels through WKWebView and use micropip's supported emfs scheme.
  const stagedWheels = [];
  if (new URL(asset("wheels/")).protocol === "capacitor:") {
    runtime.FS.mkdir("/p0-local-wheels");
    for (const [index, name] of manifest.entries()) {
      const response = await fetch(wheelUrls[index]);
      if (!response.ok) throw new Error("Missing packaged wheel: " + name);
      const path = "/p0-local-wheels/" + name;
      runtime.FS.writeFile(path, new Uint8Array(await response.arrayBuffer()));
      stagedWheels.push(path);
      wheelUrls[index] = "emfs://" + path;
    }
  }
  console.info("P0_RUNTIME: install pinned API dependencies");
  const urls = runtime.toPy(wheelUrls);
  runtime.globals.set("local_wheel_urls", urls);
  try {
    await runtime.runPythonAsync("import micropip\nawait micropip.install(local_wheel_urls, deps=False)");
  } finally {
    runtime.globals.delete("local_wheel_urls");
    urls.destroy();
    for (const path of stagedWheels) runtime.FS.unlink(path);
    if (stagedWheels.length) runtime.FS.rmdir("/p0-local-wheels");
  }
  console.info("P0_RUNTIME: unpack original application");
  const archive = await fetch(asset("product.zip"));
  if (!archive.ok) throw new Error("Missing packaged product source");
  runtime.unpackArchive(await archive.arrayBuffer(), "zip", { extractDir: "/product" });
  runtime.FS.mkdir("/product/user");
  runtime.FS.mount(runtime.FS.filesystems.IDBFS, {}, "/product/user");
  console.info("P0_RUNTIME: reopen persistent data");
  await sync(runtime, true);
  console.info("P0_RUNTIME: initialize FastAPI");
  await runtime.runPythonAsync(`
import sys
sys.path.insert(0, "/product")
sys.path.insert(0, "/product/src")
from api.browser_transport import initialize, dispatch
initialize()
`);
  await sync(runtime, false);
  console.info("P0_RUNTIME: ready");
  return runtime;
}

export function localEngineRequest(method, path, body = "") {
  const operation = queue.then(async () => {
    if (storageFailed) throw new Error("Local storage failed; reopen the app before continuing.");
    boot ||= start().catch((error) => { console.error("Local runtime initialization failed", error); throw error; });
    const runtime = await boot;
    const dispatch = runtime.globals.get("dispatch");
    try {
      const result = await dispatch(method, path, body);
      // Acknowledge mutations only after IndexedDB persistence succeeds.
      try {
        await sync(runtime, false);
      } catch (error) {
        storageFailed = true;
        throw error;
      }
      return JSON.parse(result);
    } finally {
      dispatch.destroy();
    }
  });
  queue = operation.catch(() => {});
  return operation;
}
