import de from "./de.js";
import en from "./en.js";
import es from "./es.js";
import fa from "./fa.js";
import industrialFormDe from "./industrial_form_de.js";
import industrialFormEs from "./industrial_form_es.js";
import industrialFormNl from "./industrial_form_nl.js";
import industrialFormZh from "./industrial_form_zh.js";
import industrialFormEn from "./industrial_form_en.js";
import industrialFormFa from "./industrial_form_fa.js";
import nl from "./nl.js";
import zh from "./zh.js";
import solverAlternatives from "./solver_alternatives.js";
import solverReports from "./solver_reports.js";
import extendedMessages from "./extended_messages.js";
import industrialUi from "./industrial_ui.js";
import tissueMessages from "./tissue_messages.js";
import scientificContext from "./scientific_context_messages.js";
import scienceMessages from "./science_messages.js";
import landMessages from "./land_messages.js";
import waterLabMessages from "./water_lab_messages.js";

export const DEFAULT_LOCALE = "en";
export const LOCALE_STORAGE_KEY = "horticalc.locale";
const baseCatalogs = { de: { ...de, ...industrialFormDe }, en: { ...en, ...industrialFormEn }, es: { ...es, ...industrialFormEs }, fa: { ...fa, ...industrialFormFa }, nl: { ...nl, ...industrialFormNl }, zh: { ...zh, ...industrialFormZh } };
const catalogs = Object.fromEntries(Object.entries(baseCatalogs).map(([locale, catalog]) => [
  locale, Object.freeze({ ...catalog, ...solverAlternatives[locale], ...solverReports[locale], ...industrialUi[locale], ...extendedMessages[locale], ...tissueMessages[locale], ...scienceMessages[locale], ...scientificContext[locale], ...landMessages[locale], ...waterLabMessages[locale] }),
]));
export let supportedLocales = Object.keys(catalogs);
const listeners = new Set();
const missingMessages = new Map();
const own = (object, key) => Object.prototype.hasOwnProperty.call(object, key);

export function translationCoverage(locale = currentLocale) {
  const local = catalogs[locale] || {};
  const reference = catalogs[DEFAULT_LOCALE];
  const missing = Object.keys(reference).filter(key => !own(local, key)).sort();
  return { locale, total: Object.keys(reference).length, missing,
    translated: Object.keys(reference).length - missing.length };
}

export function missingTranslationKeys() {
  return [...missingMessages.entries()].map(([locale, keys]) => ({ locale, keys: [...keys].sort() }));
}

export function clearMissingTranslationKeys() {
  missingMessages.clear();
}

export function configureSupportedLocales(locales) {
  if (!Array.isArray(locales)) return;
  const configured = locales.filter((locale) => typeof locale === "string" && catalogs[locale]);
  if (configured.length) supportedLocales = configured;
}

function isSupportedLocale(locale) {
  return supportedLocales.includes(locale) && catalogs[locale];
}

function readStoredLocale() {
  try {
    return localStorage.getItem(LOCALE_STORAGE_KEY);
  } catch {
    return null;
  }
}

function writeStoredLocale(locale) {
  try {
    localStorage.setItem(LOCALE_STORAGE_KEY, locale);
  } catch {
    // The active page language still changes when storage is unavailable.
  }
}

export function normalizeLocale(locale) {
  return isSupportedLocale(locale) ? locale : DEFAULT_LOCALE;
}

export function detectBrowserLocale(languages = globalThis.navigator?.languages, language = globalThis.navigator?.language) {
  const browserLocales = Array.isArray(languages) && languages.length ? languages : [language];
  for (const locale of browserLocales) {
    const candidate = String(locale || "").trim().toLowerCase().split(/[-_]/, 1)[0];
    if (isSupportedLocale(candidate)) return candidate;
  }
  return DEFAULT_LOCALE;
}

let currentLocale = normalizeLocale(readStoredLocale() || detectBrowserLocale());

function interpolate(text, params) {
  return String(text).replace(/\{([a-zA-Z0-9_]+)\}/g, (match, key) =>
    Object.prototype.hasOwnProperty.call(params || {}, key) ? String(params[key]) : match
  );
}

export function translate(locale, key, params = {}, { optional = false } = {}) {
  const activeCatalog = catalogs[locale] || {};
  const fallbackCatalog = catalogs[DEFAULT_LOCALE];
  if (own(activeCatalog, key)) return interpolate(activeCatalog[key], params);
  if (!optional) {
    if (!missingMessages.has(locale)) missingMessages.set(locale, new Set());
    const keys = missingMessages.get(locale);
    if (keys.size < 2000) keys.add(key);
  }
  return interpolate(own(fallbackCatalog, key) ? fallbackCatalog[key] : key, params);
}

export function t(key, params = {}, options = {}) {
  return translate(currentLocale, key, params, options);
}

const bindings = [
  ["data-i18n", null],
  ["data-i18n-placeholder", "placeholder"],
  ["data-i18n-aria-label", "aria-label"],
  ["data-i18n-title", "title"],
];
const bindingSelector = bindings.map(([name]) => "[" + name + "]").join(",");

function applyElement(element) {
  const params = element.dataset.i18nCount ? { count: element.dataset.i18nCount } : {};
  for (const [source, target] of bindings) {
    const key = element.getAttribute(source);
    if (!key) continue;
    const value = t(key, params);
    if (target === null) {
      // Text bindings belong on leaf captions, never containers with form controls.
      if (element.childElementCount === 0 && element.textContent !== value) element.textContent = value;
    } else if (element.getAttribute(target) !== value) {
      element.setAttribute(target, value);
    }
  }
}

export function applyDomTranslations(root = document) {
  if (root.matches?.(bindingSelector)) applyElement(root);
  root.querySelectorAll(bindingSelector).forEach(applyElement);
}

// Observe explicit translation bindings on newly created UI elements.
// Never rewrite arbitrary text, input values, identifiers or API data.
function observeTranslations() {
  if (!globalThis.MutationObserver || typeof document === "undefined") return;
  const observer = new globalThis.MutationObserver(records => {
    for (const record of records) {
      if (record.type === "attributes") applyElement(record.target);
      else for (const node of record.addedNodes) {
        if (node.nodeType === 1) applyDomTranslations(node);
      }
    }
  });
  observer.observe(document.documentElement, {
    subtree: true, childList: true, attributes: true,
    attributeFilter: [...bindings.map(([name]) => name), "data-i18n-count"],
  });
}

function applyDocumentLocale() {
  if (typeof document === "undefined") return;
  document.documentElement.lang = currentLocale;
  document.documentElement.dir = currentLocale === "fa" ? "rtl" : "ltr";
}

export function setLocale(locale, { persist = true } = {}) {
  currentLocale = normalizeLocale(locale);
  applyDocumentLocale();
  if (persist) writeStoredLocale(currentLocale);
  if (typeof document !== "undefined") {
    const select = document.querySelector("#languageSelect");
    if (select) select.value = currentLocale;
    applyDomTranslations();
  }
  listeners.forEach((listener) => listener(currentLocale));
}

export function getLocale() {
  return currentLocale;
}

export function onLocaleChange(listener) {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

applyDocumentLocale();
observeTranslations();
