import test from "node:test";
import assert from "node:assert/strict";
import catalogs from "../../frontend/i18n/industrial_ui.js";
import { industrialText, industrialError } from "../../frontend/app/industrial_display.js";

const translate = locale => key => catalogs[locale]?.[key] ?? catalogs.en[key] ?? key;

test("industrial labels and errors translate without changing their source evidence", () => {
  const fa = translate("fa");
  const en = translate("en");
  const failure = new Error("Gateway signature verification failed");
  assert.equal(industrialError(fa, failure), "اعتبارسنجی امضای درگاه ناموفق بود");
  assert.equal(industrialError(en, failure), failure.message);
  assert.equal(failure.message, "Gateway signature verification failed");
  assert.equal(industrialText(fa, "Meter ID"), "شناسه دبی‌سنج");
  assert.equal(industrialError(fa, new Error("Missing raw reading · A")), "قرائت خام وارد نشده · A");
  assert.equal(industrialText(fa, "Sensor calibration: {sensor} ({unit})", { sensor: "pH", unit: "mS/cm" }), "کالیبراسیون حسگر: pH (mS/cm)");
  assert.equal(industrialError(fa, new Error("Unmapped remote error")), "Unmapped remote error");
});

test("central runtime reports missing translations without rewriting evidence", async () => {
  const runtime = await import("../../frontend/i18n/runtime.js");
  runtime.clearMissingTranslationKeys();
  assert.equal(runtime.translate("fa", "industrial.ui.Meter ID"), "شناسه دبی‌سنج");
  assert.equal(runtime.translate("fa", "industrial.ui.Sensor calibration: {sensor} ({unit})", { sensor: "pH", unit: "mS/cm" }),
    "کالیبراسیون حسگر: pH (mS/cm)");
  const coverage = runtime.translationCoverage("fa");
  assert.equal(coverage.translated + coverage.missing.length, coverage.total);
  for (const locale of runtime.supportedLocales) {
    assert.deepEqual(runtime.translationCoverage(locale).missing, [], locale);
  }
  assert.equal(runtime.translate("fa", "test.missing.message"), "test.missing.message");
  runtime.translate("fa", "test.optional.lookup", {}, { optional: true });
  assert.deepEqual(runtime.missingTranslationKeys(), [{ locale: "fa", keys: ["test.missing.message"] }]);
  runtime.clearMissingTranslationKeys();
});

test("industrial statuses use the shared dictionary without changing payload codes", () => {
  const fa = translate("fa");
  const report = { status: "counter_evidence_invalid", sample_time_source: "plc" };
  assert.equal(industrialText(fa, report.status), "شواهد شمارنده نامعتبر");
  assert.equal(industrialText(fa, report.sample_time_source), "زمان ثبت PLC");
  assert.deepEqual(report, { status: "counter_evidence_invalid", sample_time_source: "plc" });
});

test("all six locales translate industrial errors and form messages without fallback", async () => {
  const runtime = await import("../../frontend/i18n/runtime.js");
  const examples = {
    de: ["Zähler-ID", "Überprüfung der Gateway-Signatur fehlgeschlagen", "Anfrage vorbereiten"],
    es: ["ID del medidor", "Falló la verificación de la firma de pasarela", "Preparar solicitud"],
    nl: ["Meter-ID", "Verificatie gatewayhandtekening mislukt", "Verzoek voorbereiden"],
    zh: ["仪表 ID", "网关签名验证失败", "准备请求"],
  };
  runtime.clearMissingTranslationKeys();
  for (const [locale, [meter, error, form]] of Object.entries(examples)) {
    const local = (key, params, options) => runtime.translate(locale, key, params, options);
    assert.equal(industrialText(local, "Meter ID"), meter);
    assert.equal(industrialError(local, new Error("Gateway signature verification failed")), error);
    assert.equal(local("industrial.form.panelEnable"), form);
    const sample = industrialText(local, "Sensor calibration: {sensor} ({unit})", { sensor: "A", unit: "mS/cm" });
    assert.ok(sample.includes("A") && sample.includes("mS/cm"));
    assert.equal(industrialText(local, "device_id"), "device_id");
  }
  assert.deepEqual(runtime.missingTranslationKeys(), []);
});

test("EC limits and the prepared acid receipt retain technical values in all locales", async () => {
  const runtime = await import("../../frontend/i18n/runtime.js");
  for (const locale of runtime.supportedLocales) {
    const local = (key, params, options) => runtime.translate(locale, key, params, options);
    const side = industrialText(local, "inlet");
    const translated = industrialText(local, "Invalid {side} EC limits", { side });
    assert.equal(industrialError(local, new Error("Invalid inlet EC limits")), translated);
    const fingerprint = "a0b1c2";
    assert.ok(industrialText(local, "Confirmed · {fingerprint}", { fingerprint }).includes(fingerprint));
    assert.notEqual(industrialText(local, "Confirm prepared acid receipt"), "industrial.ui.Confirm prepared acid receipt");
    if (locale !== "en") assert.notEqual(industrialText(local, "Confirm prepared acid receipt"), "Confirm prepared acid receipt");
  }
});
