import { qs, qsa } from "./dom.js";
import { parseAssayInput } from "./formatting.js";

export function createInventoryControls({ panel = qs("#calculatorInventory"), onChange, t, format }) {
  const enabled = qs("[data-inventory-enabled]", panel);
  const fields = qsa("[data-inventory-key]", panel);
  const result = qs("[data-inventory-result]", panel);
  const body = qs("[data-inventory-bounds] tbody", panel);

  function sync() {
    fields.forEach((field) => { field.disabled = !enabled.checked; });
  }

  function options(liters) {
    if (!enabled.checked) return null;
    const values = {};
    for (const field of fields) {
      const value = parseAssayInput(field.value);
      if (!Number.isFinite(value) || value < 0) {
        throw new Error(t("inventory.invalid"));
      }
      values[field.dataset.inventoryKey] = value;
    }
    if (values.volume_error_liters >= liters || values.water_relative_error > 1) {
      throw new Error(t("inventory.invalid"));
    }
    return values;
  }

  function restore(values) {
    enabled.checked = values != null;
    fields.forEach((field) => { field.value = values?.[field.dataset.inventoryKey] ?? ""; });
    sync();
    render(null);
  }

  function render(report) {
    body.replaceChildren();
    result.hidden = !report;
    if (!report) return;
    for (const [element, bounds] of Object.entries(report.elements || {})) {
      const row = document.createElement("tr");
      row.dataset.inventoryElement = element;
      for (const value of [
        element, format(bounds.lower_mg_per_l),
        bounds.upper_mg_per_l == null ? t("inventory.unknown") : format(bounds.upper_mg_per_l),
      ]) {
        const cell = document.createElement("td");
        cell.textContent = value;
        row.append(cell);
      }
      body.append(row);
    }
  }

  function mount() {
    sync();
    panel.addEventListener("input", (event) => {
      if (event.target !== enabled && !event.target.matches("[data-inventory-key]")) return;
      sync();
      render(null);
      onChange();
    });
  }

  return { mount, options, restore, render };
}
