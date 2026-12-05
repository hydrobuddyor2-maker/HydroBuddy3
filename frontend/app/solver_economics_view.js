import { fertilizerDisplayName, qs } from "./dom.js";
import { parseAssayInput } from "./formatting.js";
import { storageGet, storageSet } from "./storage.js";

const PRICE_STORAGE = "horticalc.fertilizer_prices_per_kg";
const STOCK_STORAGE = "horticalc.fertilizer_stock_kg";

function createStoredValues(storageKey) {
  const saved = new Map(Object.entries(storageGet(storageKey, {}) || {}));
  let edited = new Map(saved);
  function persist(key) {
    const value = parseAssayInput(edited.get(key));
    if (value === null) saved.delete(key);
    else if (Number.isFinite(value) && value >= 0) saved.set(key, value);
    else return;
    storageSet(storageKey, Object.fromEntries(saved));
  }
  return {
    read: (key) => edited.get(key),
    write: (key, value) => edited.set(key, value),
    restore: (entries) => { edited = new Map(entries); },
    persist,
  };
}

export function createSolverEconomicsView({ t, getLocale, onChange, format }) {
  const panel = qs("#solverEconomics");
  const enabled = qs("#solverEconomicsEnabled");
  const table = qs("#solverEconomics tbody");
  const result = qs("#solverEconomicsResult");
  const priceValues = createStoredValues(PRICE_STORAGE);
  const stockValues = createStoredValues(STOCK_STORAGE);
  let catalogue = [];

  const keyOf = (item) => item.catalogue_id || item.name;

  function appendValue(row, item, label, values, field, titleKey) {
    const key = keyOf(item);
    const input = document.createElement("input");
    input.type = "text";
    input.inputMode = "decimal";
    input.value = values.read(key) ?? "";
    input.dataset[field] = item.name;
    input.setAttribute("aria-label", `${label} · ${t(titleKey)}`);
    input.addEventListener("input", () => {
      values.write(key, input.value);
      onChange();
    });
    input.addEventListener("change", () => values.persist(key));
    row.insertCell().append(input);
  }

  function renderInputs() {
    table.replaceChildren();
    if (!panel.open) return;
    for (const item of catalogue) {
      const row = table.insertRow();
      const label = fertilizerDisplayName(item, getLocale());
      row.insertCell().textContent = label;
      appendValue(row, item, label, priceValues, "priceFor", "solver.pricePerKg");
      appendValue(row, item, label, stockValues, "stockFor", "solver.stockKg");
    }
  }

  function providedValues(values, invalidKey) {
    return Object.fromEntries(catalogue.flatMap((item) => {
      const value = parseAssayInput(values.read(keyOf(item)));
      if (value === null) return [];
      if (!Number.isFinite(value) || value < 0) throw new Error(t(invalidKey, { name: item.name }));
      return [[item.name, value]];
    }));
  }

  function prices(names) {
    if (!enabled.checked) return null;
    const items = new Map(catalogue.map((item) => [item.name, item]));
    if (names == null) return providedValues(priceValues, "solver.invalidPrice");
    return Object.fromEntries(names.map((name) => {
      const item = items.get(name);
      const value = item && parseAssayInput(priceValues.read(keyOf(item)));
      if (!Number.isFinite(value) || value < 0) throw new Error(t("solver.invalidPrice", { name }));
      return [name, value];
    }));
  }

  function restoredValues(values) {
    return catalogue.flatMap((item) => Object.prototype.hasOwnProperty.call(values || {}, item.name)
      ? [[keyOf(item), values[item.name]]] : []);
  }

  function restore(values) {
    enabled.checked = values != null;
    priceValues.restore(restoredValues(values));
    renderInputs();
  }

  function restoreStock(values) {
    stockValues.restore(restoredValues(values));
    renderInputs();
  }

  function render(report) {
    result.hidden = !report;
    if (!report) {
      result.textContent = "";
      return;
    }
    const estimate = t("solver.costValues", { total: format(report.total_cost), perM3: format(report.cost_per_m3) });
    result.textContent = report.status === "not_optimized_in_this_mode"
      ? `${estimate} ${t("solver.costReportOnly")}` : estimate;
  }

  panel.addEventListener("toggle", renderInputs);
  enabled.addEventListener("change", onChange);
  return {
    prices, restore, restoreStock, render, refresh: renderInputs,
    stock: () => providedValues(stockValues, "solver.invalidStock"),
    setCatalogue(items) { catalogue = items; renderInputs(); },
  };
}
