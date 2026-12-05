const fs = require("node:fs");
const path = require("node:path");
const output = process.env.HORTICALC_AUDIT_OUTPUT;
const group = path.basename(process.argv[1] || "node", ".cjs");
if (!output || !group.endsWith("_smoke")) return;
const { chromium } = require(path.resolve("node_modules/playwright"));
const base = new URL(process.env.HORTICALC_TEST_URL || "http://127.0.0.1:8767");
const records = new Map();
const record = (data) => {
  const key = JSON.stringify(data);
  records.set(key, (records.get(key) || 0) + 1);
};
const control = "button,input,select,textarea,summary,[role=button],[role=checkbox],[role=switch],[role=tab]";
function leaves(value, prefix = "", paths = new Set()) {
  if (Array.isArray(value)) {
    for (const item of value) leaves(item, prefix + "[]", paths);
  } else if (value !== null && typeof value === "object") {
    for (const [key, item] of Object.entries(value)) {
      const current = prefix ? prefix + "." + key : key;
      paths.add(current);
      leaves(item, current, paths);
    }
  }
  return [...paths].sort();
}
const observedPages = new WeakSet();
async function observe(page) {
  if (observedPages.has(page)) return page;
  observedPages.add(page);
  await page.exposeBinding("hortiAuditControl", (_source, data) => record({ kind: "control", ...data }));
  await page.addInitScript((selector) => {
    for (const event of ["click", "input", "change", "submit", "keydown"]) {
      addEventListener(event, (e) => {
        if (!e.isTrusted || (event === "keydown" && !["Enter", "Escape", "Tab"].includes(e.key))) return;
        const element = e.target?.closest?.(selector);
        if (!element) return;
        const ancestor = element.parentElement?.closest("[id]")?.id || "";
        const names = element.getAttributeNames().filter((name) => name.startsWith("data-")).sort();
        const keys = Object.fromEntries(names.map((name) => [name,
          /^(data-(water-key|ro-water-key|target-key|field|tank|point-field|point-action|shell-view))$/.test(name)
            ? element.getAttribute(name) : ""]));
        void window.hortiAuditControl({ event, tag: element.localName, id: element.id, ancestor, keys }).catch(() => {});
      }, {capture: true, passive: true});
    }
  }, control);
  page.on("response", response => {
    const url = new URL(response.url());
    if (url.origin !== base.origin) return;
    const request = response.request();
    if (!["fetch", "xhr"].includes(request.resourceType()) || request.method() === "GET") return;
    let fields = [];
    try { fields = leaves(request.postDataJSON()); } catch {}
    record({ kind: "response", method: request.method(), pathname: url.pathname, status: response.status(), fields });
  });
  return page;
}
const launch = chromium.launch.bind(chromium);
chromium.launch = async (...args) => {
  const browser = await launch(...args);
  const newPage = browser.newPage.bind(browser);
  browser.newPage = async (...pageOptions) => observe(await newPage(...pageOptions));
  const newContext = browser.newContext.bind(browser);
  browser.newContext = async (...contextOptions) => {
    const context = await newContext(...contextOptions);
    const create = context.newPage.bind(context);
    context.newPage = async (...pageOptions) => observe(await create(...pageOptions));
    return context;
  };
  return browser;
};
process.on("exit", (exitCode) => {
  fs.writeFileSync(path.join(output, group + ".json"),
    JSON.stringify({group, exitCode, records: Array.from(records, ([value, count]) => ({...JSON.parse(value), count}))}, null, 2));
});
