import { parseAssayInput } from "./formatting.js";

export function renderStockRoleAndInventory({ id, tank, parent, settings, plan, t, textElement, injectionInput, changed, renderSettings }) {
  const details = document.createElement("details");
  details.append(textElement("summary", `${id} · ${t("stock.roleInventory")}`));
  const roleLabel = textElement("label", t("stock.roleInventory") + " ");
  const role = document.createElement("select");
  role.className = "input-field";
  role.dataset.tank = id;
  role.dataset.field = "role";
  for (const value of ["fertilizer", "micronutrient", "acid", "organic", "other", "inactive"]) {
    role.add(new window.Option(t(`stock.role.${value}`), value));
  }
  role.value = tank.role || "fertilizer";
  role.addEventListener("change", () => { tank.role = role.value; changed(); });
  roleLabel.append(role);
  details.append(roleLabel, textElement("p", t("stock.preparedNote"), "hint"));
  const toggle = document.createElement("input");
  toggle.type = "checkbox";
  toggle.checked = Boolean(tank.prepared);
  toggle.dataset.tank = id;
  toggle.dataset.field = "prepared";
  const toggleLabel = textElement("label", t("stock.usePrepared") + " ");
  toggleLabel.append(toggle);
  details.append(toggleLabel);
  toggle.addEventListener("change", () => {
    if (toggle.checked) tank.prepared = { available_liters: null, amounts_per_l: {} };
    else delete tank.prepared;
    changed();
    renderSettings();
  });
  if (tank.prepared) {
    details.open = true;
    const available = injectionInput(t("stock.preparedAvailable"), `stockPreparedAvailable-${id}`, (value) => {
      tank.prepared.available_liters = value;
      changed();
    });
    available.querySelector("input").value = tank.prepared.available_liters ?? "";
    const actual = injectionInput(t("stock.preparedActual"), `stockPreparedActual-${id}`, (value) => {
      if (value == null) delete tank.prepared.actual_liters;
      else tank.prepared.actual_liters = value;
      changed();
    });
    actual.querySelector("input").value = tank.prepared.actual_liters ?? "";
    details.append(actual, available);
    const knownUnits = new Map((plan?.ingredients || []).map((item) => [item.name, item.unit]));
    const names = new Set([...Object.keys(tank.prepared.amounts_per_l), ...[...knownUnits.keys()].filter((name) => settings.assignments[name] === id)]);
    for (const name of names) {
      const unit = knownUnits.get(name);
      const field = injectionInput(`${name} (${unit ? `${unit}/L` : t("stock.preparedUnknownUnit")})`, `stockPrepared-${id}-${name}`, (value) => {
        if (value == null) delete tank.prepared.amounts_per_l[name];
        else tank.prepared.amounts_per_l[name] = value;
        changed();
      });
      field.querySelector("input").value = tank.prepared.amounts_per_l[name] ?? "";
      details.append(field);
    }
  }
  parent.append(details);
}

function ecScopeLabel(scope, t) {
  return scope === "final" ? t("stock.finalVolume") : scope;
}

export function manualECReportLines(plan, t) {
  const report = plan.delivery?.manual_ec;
  if (!report || report.status === "not_recorded") return [];
  if (report.status === "stale") return [t("stock.manualEcStale")];
  return Object.entries(report.values_mS_cm_at_25 || {}).map(([scope, value]) =>
    ecScopeLabel(scope, t) + " · " + t("stock.manualEcRecorded") + ": " + value + " mS/cm");
}

export function renderManualECObservations({ plan, parent, t, textElement, onApply }) {
  const report = plan.delivery?.manual_ec;
  if (!report || !plan.exportable) return;
  const details = document.createElement("details");
  details.id = "stockManualEC";
  details.append(textElement("summary", t("stock.manualEcLabel")), textElement("p", t("stock.manualEcHint"), "hint"));
  const fields = new Map();
  for (const scope of report.scopes) {
    const label = textElement("label", ecScopeLabel(scope, t) + " · " + t("stock.manualEcLabel"));
    const input = document.createElement("input");
    input.type = "text";
    input.className = "input-field";
    input.inputMode = "decimal";
    input.id = "stockManualEC-" + scope;
    input.value = report.values_mS_cm_at_25[scope] ?? "";
    fields.set(scope, input);
    label.append(input);
    details.append(label);
  }
  const save = textElement("button", t("stock.manualEcSave"), "btn btn--outline");
  save.type = "button";
  save.id = "stockManualECSave";
  const status = textElement("p", "");
  status.setAttribute("role", "status");
  save.addEventListener("click", () => {
    const values = {};
    for (const [scope, input] of fields) {
      const value = parseAssayInput(input.value);
      if (value === null) continue;
      if (!Number.isFinite(value) || value < 0) {
        status.textContent = t("stock.manualEcInvalid");
        return;
      }
      values[scope] = value;
    }
    onApply(Object.keys(values).length ? {
      preparation_fingerprint: report.preparation_fingerprint,
      values_mS_cm_at_25: values,
    } : null);
  });
  details.append(save, status);
  parent.append(details);
}
