const assert = require("node:assert/strict");
const { URL } = require("node:url");

async function assertHistoryListRequests(page) {
  const url = new URL("/solver-history", page.url()).href;
  for (const obsoleteStatus of [200, 500]) {
    let firstRequested;
    let releaseFirst;
    const requested = new Promise((resolve) => { firstRequested = resolve; });
    const holdFirst = new Promise((resolve) => { releaseFirst = resolve; });
    let requests = 0;
    const routeHistory = async (route) => {
      requests += 1;
      if (requests === 1) {
        firstRequested();
        await holdFirst;
        await route.fulfill({ status: obsoleteStatus, json: {
          entries: [{ id: "obsolete", liters: 10, targets_mg_per_l: {} }], limit: 1000,
        } });
        return;
      }
      await route.fulfill({ json: {
        entries: [{ id: "current", liters: 20, targets_mg_per_l: {} }], limit: 24,
      } });
    };
    await page.route(url, routeHistory);
    try {
      await page.reload();
      await requested;
      await page.locator('#apiStatus[data-state="ready"]').waitFor();
      await page.locator(".rail-settings").evaluate((details) => { details.open = true; });
      const limit = page.locator("#solverHistoryLimit");
      await limit.fill(obsoleteStatus === 200 ? "24" : "23");
      await limit.press("Tab");
      const current = page.locator('[data-history-id="current"]');
      await current.waitFor();
      const delivered = page.waitForResponse(url);
      releaseFirst();
      assert.equal((await delivered).status(), obsoleteStatus);
      await page.evaluate(() => new Promise(resolve => {
        globalThis.requestAnimationFrame(() => globalThis.requestAnimationFrame(resolve));
      }));
      assert.equal(await current.count(), 1);
      assert.equal(await page.locator('[data-history-id="obsolete"]').count(), 0);
    } finally {
      releaseFirst();
      await page.unroute(url, routeHistory);
    }
  }
}

async function assertHistoryComparisonRequests(page, { origin, open, close }) {
  const compareUrl = `${origin}/solver-history/A/compare/C`;
  let releaseFirstComparison;
  const holdFirstComparison = new Promise((resolve) => { releaseFirstComparison = resolve; });
  let comparisonCount = 0;
  await page.route(compareUrl, async (route) => {
    const sequence = ++comparisonCount;
    if (sequence === 1) await holdFirstComparison;
    await route.fulfill({ json: { changes: [{ path: [`comparison-${sequence}`], before: 10, after: 30 }] } });
  });
  try {
    await open("A");
    const comparisons = page.locator("#solverHistoryDialog select");
    const firstComparison = page.waitForRequest(compareUrl);
    await comparisons.selectOption("C");
    await firstComparison;
    await comparisons.selectOption("");
    await comparisons.selectOption("C");
    const output = page.locator("#solverHistoryDialogOutput");
    await output.filter({ hasText: "comparison-2" }).waitFor();
    const obsolete = page.waitForResponse(compareUrl);
    releaseFirstComparison();
    await (await obsolete).finished();
    await page.evaluate(() => new Promise((resolve) => {
      globalThis.requestAnimationFrame(() => globalThis.requestAnimationFrame(resolve));
    }));
    assert.match(await output.innerText(), /comparison-2/);
    await close();
  } finally {
    releaseFirstComparison();
    await page.unroute(compareUrl);
  }
}

module.exports = { assertHistoryComparisonRequests, assertHistoryListRequests };
