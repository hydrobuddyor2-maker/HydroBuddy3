async function copyResultText(page, button) {
  await page.context().grantPermissions(["clipboard-read", "clipboard-write"]);
  await page.evaluate(() => globalThis.navigator.clipboard.writeText(""));
  await page.locator(button).click();
  await page.waitForFunction(async () => Boolean(await globalThis.navigator.clipboard.readText()));
  return page.evaluate(async () => (await globalThis.navigator.clipboard.readText()).replace(/\r\n?/g, "\n"));
}

module.exports = { copyResultText };
