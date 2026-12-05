// Presentation of the original core's independent delivery balance. Never calculate a second recipe.
export function stockMassBalanceLines(plan, t) {
  const balance = plan.delivery?.mass_balance;
  if (!balance) return [];
  const title = t("stock.massBalance");
  if (balance.status !== "balanced") return [title, t("stock.massIncomplete")];
  const number = value => Number.isFinite(value) ? String(Number(value.toPrecision(8))) : t("stock.massUnknown");
  const lines = [title, t("stock.massBalanced"),
    t("stock.massVolumeResidual") + ": " + number(balance.volume_residual_liters) + " L"];
  for (const [name, stream] of Object.entries(balance.streams || {})) {
    const label = name === "carrier" ? t("stock.massCarrier") : name === "separate" ? t("stock.massSeparate") : name;
    lines.push(label + ": " + number(stream.volume_liters) + " L");
    for (const [product, dose] of Object.entries(stream.product_doses || {})) {
      lines.push(label + " · " + product + ": " + number(dose.amount) + " " + dose.unit);
    }
  }
  lines.push(t("stock.massElementHeader") + " (mg/L)");
  for (const [element, row] of Object.entries(balance.elements || {})) {
    lines.push(element + ": " + [row.known_sum_mg_per_l, row.verified_mg_per_l, row.residual_mg_per_l].map(number).join(" / "));
  }
  return lines;
}
