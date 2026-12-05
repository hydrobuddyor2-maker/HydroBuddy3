const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { chromium } = require("playwright");

const origin = process.env.P0_WASM_ORIGIN || "http://127.0.0.1:8765";
const reference = JSON.parse(fs.readFileSync(process.env.P0_WASM_REFERENCE, "utf8"));
const output = process.env.P0_WASM_OUTPUT;
const executablePath = process.env.HORTICALC_BROWSER_PATH || "/usr/bin/google-chrome";

function sameNumbers(actual, expected, label) {
  const keys = new Set([...Object.keys(actual), ...Object.keys(expected)]);
  for (const key of keys) {
    const a = actual[key] ?? 0;
    const b = expected[key] ?? 0;
    assert.ok(Number.isFinite(a) && Number.isFinite(b), `${label}: nonfinite ${key}`);
    assert.ok(Math.abs(a - b) <= 1e-6 * Math.max(1, Math.abs(b)), `${label}: ${key} ${a} != ${b}`);
  }
}

function compare(actual, expected) {
  assert.equal(actual.engine_version, expected.engine_version);
  assert.equal(actual.bank_sha256, expected.bank_sha256);
  assert.deepEqual(Object.keys(actual.models), Object.keys(expected.models));
  for (const [model, result] of Object.entries(actual.models)) {
    assert.equal(result.application_status, expected.models[model].application_status);
    sameNumbers(result.achieved, expected.models[model].achieved, model + " achieved");
    sameNumbers(result.doses, expected.models[model].doses, model + " doses");
    sameNumbers(result.reopened_elements, result.achieved, model + " reopened elements");
    sameNumbers(result.reopened_doses, result.doses, model + " reopened doses");
  }
}

async function boot(page) {
  await page.goto(origin, { waitUntil: "load" });
  await page.addScriptTag({ url: origin + "/pyodide/pyodide.js" });
  await page.evaluate(async () => {
    const runtime = await globalThis.loadPyodide({ indexURL: "/pyodide/" });
    await runtime.loadPackage(["numpy", "scipy", "pyyaml"]);
    const archive = await (await globalThis.fetch("/product.zip")).arrayBuffer();
    runtime.unpackArchive(archive, "zip", { extractDir: "/product" });
    runtime.FS.mkdir("/persist");
    runtime.FS.mount(runtime.FS.filesystems.IDBFS, {}, "/persist");
    await new Promise((resolve, reject) => runtime.FS.syncfs(true, (error) => error ? reject(error) : resolve()));
    globalThis.p0Runtime = runtime;
  });
}

async function runOffline(page, context, reopen) {
  await context.setOffline(true);
  try {
    return await page.evaluate(async (restore) => {
      const runtime = globalThis.p0Runtime;
      runtime.globals.set("p0_reopen", restore);
      const result = await runtime.runPythonAsync(`
import json
import sys
from pathlib import Path
sys.path.insert(0, "/product/src")
sys.path.insert(0, "/product/scripts")
from p0_wasm_engine_probe import run
json.dumps(run(Path("/product"), json.loads(Path("/product/fixture.json").read_text()), Path("/persist"), p0_reopen), ensure_ascii=False)
`);
      await new Promise((resolve, reject) => runtime.FS.syncfs(false, (error) => error ? reject(error) : resolve()));
      return JSON.parse(result);
    }, reopen);
  } finally {
    await context.setOffline(false);
  }
}

async function main() {
  const browser = await chromium.launch({ executablePath, headless: true });
  const blocked = [];
  try {
    const context = await browser.newContext();
    await context.route("**/*", (route) => {
      if (route.request().url().startsWith(origin + "/")) return route.continue();
      blocked.push(route.request().url());
      return route.abort();
    });
    let page = await context.newPage();
    await boot(page);
    const first = await runOffline(page, context, false);
    compare(first, reference);
    await page.close();
    page = await context.newPage();
    await boot(page);
    const reopened = await runOffline(page, context, true);
    assert.equal(reopened.reopened, true);
    compare(reopened, first);
    assert.deepEqual(blocked, [], "Unexpected external network dependency");
    fs.mkdirSync(path.dirname(output), { recursive: true });
    fs.writeFileSync(output, JSON.stringify({ first, reopened, parity: true }, null, 2));
    console.log("P0_WASM_BROWSER", JSON.stringify({ first, reopened, parity: true }));
  } finally {
    await browser.close();
  }
}

main().catch((error) => { console.error(error); process.exitCode = 1; });
