export function diagnosticLabel(t, category, code) {
  const key = "industrial." + category + "." + code;
  if (code == null) return "—";
  const label = t(key, {}, { optional: true });
  if (label !== key) return label;
  return category === "status" ? industrialText(t, code) : code;
}

export function diagnosticWarning(t, reason) {
  const split = reason.indexOf(":");
  const code = split < 0 ? reason : reason.slice(split + 1);
  const key = "industrial.warning." + code;
  const translated = t(key);
  const warning = translated === key ? t("industrial.unknownWarning", { code }) : translated;
  if (split < 0) return warning;
  return t("industrial.subjectWarning", { subject: diagnosticLabel(t, "sensor", reason.slice(0, split)), warning });
}

export function industrialDateTime(seconds, locale) {
  return seconds == null ? "—" : new Date(seconds * 1000).toLocaleString(locale);
}

export function industrialText(t, source, params = {}, options = {}) {
  if (source == null) return "—";
  const key = "industrial.ui." + source;
  const translated = t(key, params, options);
  const label = translated === key ? source : translated;
  return label.replace(/\{(\w+)\}/g, (match, name) => Object.prototype.hasOwnProperty.call(params, name) ? String(params[name]) : match);
}

const errorPatterns = [
  [/^Conflicting nutrient limits · (.+)$/, "Conflicting nutrient limits · {field}"],
  [/^Missing meter calibration · (.+)$/, "Missing meter calibration · {field}"],
  [/^Invalid pulse count · (.+)$/, "Invalid pulse count · {field}"],
  [/^Missing raw reading · (.+)$/, "Missing raw reading · {field}"],
  [/^Missing or invalid (.+)$/, "Missing or invalid {field}"],
  [/^Missing (.+)$/, "Missing {field}"],
  [/^Invalid (.+)$/, "Invalid {field}"],
];

export function industrialError(t, error) {
  const message = error?.message ?? String(error ?? "");
  const exact = industrialText(t, message, {}, { optional: true });
  if (exact !== message) return exact;
  const ecLimit = /^(Invalid (inlet|outlet) EC limits|EC range exceeds approved (inlet|outlet) limits)$/.exec(message);
  if (ecLimit) {
    const side = industrialText(t, ecLimit[2] || ecLimit[3]);
    return industrialText(t, ecLimit[2] ? "Invalid {side} EC limits" : "EC range exceeds approved {side} limits", { side });
  }
  for (const [pattern, source] of errorPatterns) {
    const match = pattern.exec(message);
    if (match) return industrialText(t, source, { field: match[1] });
  }
  return message;
}
