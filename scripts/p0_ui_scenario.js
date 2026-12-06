// Test-only adapter for the existing UI. No product calculation logic.
import * as api from "./app/api.js";
import { exerciseStockControls, exerciseStockParity, exerciseSessionSafety, exerciseAcidSessionSafety } from "./p0-stock-parity.js";

export const check = (condition, label) => { if (!condition) throw new Error(label); };
export const sameDoses = (left, right) => left.length === right.length && left.every((row, i) =>
  row.name === right[i].name && row.grams === right[i].grams);

export async function until(predicate, label) {
  const end = Date.now() + 180000;
  while (Date.now() < end) {
    if (await predicate()) return;
    await new Promise((resolve) => setTimeout(resolve, 250));
  }
  throw new Error("Timed out: " + label);
}

function field(selector, value) {
  const input = document.querySelector(selector);
  check(input, "Missing control " + selector);
  input.value = String(value);
  input.dispatchEvent(new Event("input", { bubbles: true }));
  input.dispatchEvent(new Event("change", { bubbles: true }));
}

async function exerciseScientificForms(label) {
  const q = selector => document.querySelector(selector);
  q("#openSoilTest").click();
  await until(() => !q("#soilCalculate").disabled, "Soil form ready");
  field("#soilCrop", "pepper");
  field("#soilStage", "fruiting");
  field("#soilDepthStart", "۰");
  field("#soilDepthEnd", "۳۰");
  field('#soilMeasurements input[aria-label="P"]', "۵");
  const soilRow = q('#soilMeasurements input[aria-label="P"]').closest("tr");
  soilRow.querySelector("select").value = "olsen";
  soilRow.querySelector("select").dispatchEvent(new Event("change", { bubbles: true }));
  q("#soilCalculate").click();
  await until(() => !q("#soilReportDownload").disabled, "Soil diagnosis report");
  check(!q("#soilReportPrint").disabled && !q("#soilExport").disabled, "Soil output buttons");
  check(q("#soilResult tr[data-rating='low']") !== null, "Soil phosphorus deficiency");
  q("#soilReset").click();
  check(q('#soilMeasurements input[aria-label="P"]').value === "" && q("#soilReportDownload").disabled, "Soil reset");
  q("#openPlantTissue").click();
  await until(() => !q("#tissueCalculate").disabled, "Tissue form ready");
  field("#tissueMode", "diagnosis");
  field("#tissueDiagnosisReference", "pepper_veg");
  q("#tissueSampleMatch").click();
  field("#tissueCultivar", "P0");
  field('[data-tissue-element="N"]', "۲");
  q("#tissueCalculate").click();
  await until(() => !q("#tissueDiagnosisSave").disabled, "Leaf diagnostic calculation");
  check(!q("#tissueExport").disabled && !q("#tissueReportPrint").disabled, "Leaf output buttons");
  field("#tissueDiagnosisName", label + "_leaf");
  q("#tissueDiagnosisSave").click();
  const saved = [...q("#tissueSavedDiagnosis").options].find(o => o.textContent === label + "_leaf");
  check(saved && !q("#tissueDiagnosisLoad").disabled, "Leaf sample saved");
  const savedId = saved.value;
  q("#tissueReset").click();
  check(q('[data-tissue-element="N"]').value === "" && q("#tissueDiagnosisSave").disabled, "Leaf reset");
  field("#tissueSavedDiagnosis", savedId);
  q("#tissueDiagnosisLoad").click();
  await until(() => !q("#tissueReportDownload").disabled, "Restore and calculate leaf test");
  check(q('[data-tissue-element="N"]').value === "2" && q("#tissueCultivar").value === "P0" &&
    q("#tissueSampleMatch").checked && q("#tissueDiagnosisReference").value === "pepper_veg", "Leaf context and values restored");
  q("#tissueReset").click();
  return { soil: true, leaf: true, save_restore: true, report_controls: true };
}

export async function exerciseOriginalUI(fixture, label, stockFertilizers = null) {
  await until(() => document.querySelector("#apiStatus").dataset.state === "ready", "Original application ready");
  document.querySelector("#openLandAssessment").click();
  check(document.querySelector("#landAssessmentDialog").open,"Land farmer dialog");
  field("#landName",label+"-land");
  field("#landCrop","pepper");
  field("#landUse","open");
  for (const [id,value] of Object.entries({landWest:"۵۷٫۱",landSouth:"۲۷٫۲",landEast:"۵۷٫۱۱",landNorth:"۲۷٫۲۱"})) field("#"+id,value);
  document.querySelector("#landArea").click();
  check(/ha/.test(document.querySelector("#landAreaOutput").textContent),"Land Persian coordinates and offline area");
  document.querySelector("#landSaveField").click();
  await until(()=>[...document.querySelector("#landRecords").options].some(o=>o.textContent.includes(label+"-land")),"Save independent land field");
  const landId=[...document.querySelector("#landRecords").options].find(o=>o.textContent.includes(label+"-land")).value;
  document.querySelector("#landReset").click();
  document.querySelector("#landRecords").value=landId;
  document.querySelector("#landRestore").click();
  check(document.querySelector("#landName").value===label+"-land" && document.querySelector("#landWest").value==="57.1","Restore land offline");
  check(!document.querySelector("#landExport").disabled,"Land report export");
  document.querySelector("#landAssessmentDialog").close();
  if (!stockFertilizers) {
    const balanced = await api.solve({
      liters: 1000, targets: fixture.profile.targets_mg_per_l,
      water_profile: { mg_per_l: fixture.water_raw, osmosis_percent: 0 },
      fertilizers_allowed: fixture.products.map(item => item.name),
      solver_config: { balanced_nutrients: true },
    });
    stockFertilizers = balanced.fertilizers;
  }
  document.querySelector("[data-shell-view='water']").click();
  check(!document.querySelector("#waterSection").classList.contains("is-hidden"), "Water view");
  if (document.querySelector("#waterUnitToggle").checked) document.querySelector("#waterUnitToggle").click();
  for (const input of document.querySelectorAll("input[data-water-key]")) {
    field('input[data-water-key="' + input.dataset.waterKey + '"]', fixture.water_raw[input.dataset.waterKey] ?? "");
  }
  field("#osmosisPercent", 0);
  field("#configLiters", 1000);
  field("#waterProfileName", label);
  document.querySelector("#saveWaterProfile").click();
  await until(() => [...document.querySelector("#waterProfileSelect").options].some((option) => option.textContent === label), "Save water form");
  const selectWater = document.querySelector("#waterProfileSelect");
  selectWater.value = [...selectWater.options].find((option) => option.textContent === label).value;
  document.querySelector("#loadWaterProfile").click();
  await until(() => document.querySelector("#waterProfileName").value === label, "Reopen water form");

  document.querySelector("[data-shell-view='solver']").click();
  await until(() => !document.querySelector("#solverMode").classList.contains("is-hidden"), "Solver view");
  document.querySelector("#clearCropFilters").click();
  field("#cropFilter-cultivation", "hydro");
  check(document.querySelector("#cropFilter-cultivation").value === "hydro", "Hydroponic choice missing");
  check([...document.querySelector("#cropFilter-substrates").options].some(option => option.value === "coir"), "Hydroponic substrate missing");
  check(![...document.querySelector("#profileSelect").options].some(option => option.value === "AGR001_Yara2026_p53_Base.yml"), "Soil formula visible during hydroponic filtering");
  for (const [key, expected] of Object.entries({ cultivation: "soil", substrates: "soil", crop: "pepper", stage: "base" })) {
    const selector = "#cropFilter-" + key;
    const control = document.querySelector(selector);
    check([...control.options].some(option => option.value === expected), "Missing crop filter choice " + key);
    control.focus();
    field(selector, expected);
    check(control === document.activeElement && control.value === expected, "Crop filter lost focus or choice " + key);
  }
  const profiles = document.querySelector("#profileSelect");
  await until(() => [...profiles.options].some((option) => option.value === "AGR001_Yara2026_p53_Base.yml"), "Yara P53");
  document.querySelector("#includeSolverSetup").checked = false;
  profiles.value = "AGR001_Yara2026_p53_Base.yml";
  profiles.dispatchEvent(new Event("change", { bubbles: true }));
  document.querySelector("#loadProfile").click();
  await until(() => document.querySelector("#profileName").value === fixture.profile.name, "Load target profile");
  field("#solverConfigModel", "relative_minimax");
  document.querySelector("#solverAllowedClear").click();
  const names = new Set(fixture.products.map((item) => item.name));
  const controls = [...document.querySelectorAll("#solverAllowedFertilizers input[type=checkbox]")];
  const found = controls.filter((item) => names.has(item.value));
  check(found.length === names.size, "Original fertilizer picker missing products");
  for (const item of found) if (!item.checked) item.click();
  const before = new Set((await api.fetchSolverHistory()).entries.map((entry) => entry.id));
  document.querySelector("#solveBtn").click();
  await until(() => !document.querySelector("#solverTargetsResultsTable").classList.contains("is-hidden"), "Real solver results");
  check(document.querySelectorAll("#solverFertilizersTable tbody tr").length > 0, "Missing actual dose rows");
  let entry;
  await until(async () => {
    entry = (await api.fetchSolverHistory()).entries.find((row) => !before.has(row.id));
    return Boolean(entry);
  }, "Actual UI solver history");
  const detail = await api.fetchSolverHistoryEntry(entry.id);
  check(detail.setup.liters === 1000, "UI batch volume changed");
  check(detail.setup.fertilizers_allowed.length === names.size && detail.setup.fertilizers_allowed.every((name) => names.has(name)), "UI fertilizer inventory changed");
  for (const [key, value] of Object.entries(fixture.water_raw)) {
    const actual = detail.setup.water_profile.mg_per_l[key];
    check(typeof value === "number" ? Math.abs(value - actual) < 1e-8 : value === actual, "UI water " + key);
  }
  for (const [key, value] of Object.entries(fixture.profile.targets_mg_per_l)) {
    check(detail.setup.targets[key] === value, "UI target " + key);
  }
  check(detail.setup.solver_config.solver_model === "relative_minimax", "Wrong solver model");
  const result = detail.result;
  check(result.nutrient_diagnostics.feasibility.application_status === "draft_only", "UI scientific status changed");
  check(Math.abs(result.achieved_elements_mg_per_l.N_total - 125.90719034966145) < 1e-6, "UI actual dose parity");
  const byName = new Map(fixture.products.map(product => [product.name, product]));
  const inventory = { ...fixture.water };
  for (const { name, grams } of result.fertilizers) {
    check(byName.has(name) && Number.isFinite(grams) && grams >= 0, "Invalid UI dose: " + name);
    for (const [element, percent] of Object.entries(byName.get(name).elements)) {
      inventory[element] = (inventory[element] ?? 0) + grams * percent * 10 / detail.setup.liters;
    }
  }
  inventory.N_total = (inventory.N_NO3 ?? 0) + (inventory.N_NH4 ?? 0) + (inventory.N_UREA ?? 0);
  for (const element of Object.keys(fixture.profile.targets_mg_per_l)) {
    const actual = result.achieved_elements_mg_per_l[element];
    const expected = inventory[element] ?? 0;
    check((actual === undefined && expected === 0) || Math.abs(actual - expected) < 1e-7,
      "UI fertilizer and water mass balance: " + element);
  }
  const { scrollWidth, clientWidth } = document.documentElement;
  check(scrollWidth <= window.innerWidth + 2,
    `Native viewport horizontal overflow (document ${scrollWidth}px, client ${clientWidth}px, viewport ${window.innerWidth}px)`);
  const stock = await exerciseStockParity(api, fixture, stockFertilizers, label);
  const stockControls = await exerciseStockControls();
  const sessionSafety = await exerciseSessionSafety(api);
  const acidSessionSafety = await exerciseAcidSessionSafety(api, label + "_acid");
  const science = await exerciseScientificForms(label);
  return { id: entry.id, fingerprint: detail.fingerprint, elements: result.achieved_elements_mg_per_l, fertilizers: result.fertilizers, science, stock, stockControls, sessionSafety, acidSessionSafety };
}
