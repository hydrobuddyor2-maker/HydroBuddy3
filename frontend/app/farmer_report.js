// Shared output of actual rendered advisory, independent of opt-in nutrition context.
export function farmerReportText(root) {
  return ["Agrinest NutriLab", ...Array.from(root.children, (node) => node.tagName === "TABLE" ? Array.from(node.rows, row => Array.from(row.cells, cell => cell.textContent.trim()).join(" | ")).join("\n") : node.textContent.trim()).filter(Boolean)].join("\n\n");
}

export function printFarmerReport(root, i18n) {
  const sheet = document.createElement("pre");
  sheet.id = "sciencePrintableSheet";
  sheet.dir = i18n.getLocale() === "fa" ? "rtl" : "ltr";
  sheet.textContent = farmerReportText(root);
  document.getElementById(sheet.id)?.remove();
  document.body.append(sheet);
  const cleanup = () => sheet.remove();
  window.addEventListener("afterprint", cleanup, { once: true });
  try { window.print(); } catch (error) { cleanup(); throw error; }
}

export function createFarmerReportActions({ prefix, root, i18n }) {
  const download = document.getElementById(prefix + "ReportDownload");
  const print = document.getElementById(prefix + "ReportPrint");
  function clear() { root.replaceChildren(); download.disabled = true; print.disabled = true; }
  function ready() { download.disabled = false; print.disabled = false; }
  download.addEventListener("click", () => {
    if (download.disabled) return;
    const url = URL.createObjectURL(new Blob([farmerReportText(root)], { type: "text/plain;charset=utf-8" }));
    const anchor = document.createElement("a");
    anchor.href = url;
    anchor.download = "agrinest-nutrilab-" + prefix + "-report.txt";
    anchor.click();
    window.setTimeout(() => URL.revokeObjectURL(url), 1000);
  });
  print.addEventListener("click", () => {
    if (print.disabled) return;
    printFarmerReport(root, i18n);
  });
  return { clear, ready };
}
