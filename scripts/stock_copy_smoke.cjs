const assert = require("node:assert/strict");

async function copyResultText(page, button, { confirmation = null, contains = "", normalize = true } = {}) {
  await page.context().grantPermissions(["clipboard-read", "clipboard-write"]);
  if (confirmation) await confirmation.waitFor({ state: "detached" });
  await page.evaluate(() => globalThis.navigator.clipboard.writeText(""));
  await page.locator(button).click();
  if (confirmation) await confirmation.waitFor();
  // Return the observed snapshot, not a second potentially racing read.
  const snapshot = await page.waitForFunction(async (expected) => {
    const value = await globalThis.navigator.clipboard.readText();
    return value.trim() && value.includes(expected) ? value : false;
  }, contains);
  try {
    const value = await snapshot.jsonValue();
    assert.ok(typeof value === "string" && value.trim(), "Copy produced no report text: " + button);
    return normalize ? value.replace(/\r\n?/g, "\n") : value;
  } finally {
    await snapshot.dispose();
  }
}

module.exports = { copyResultText };
