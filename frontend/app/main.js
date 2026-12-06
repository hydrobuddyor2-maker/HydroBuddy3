import * as api from "./api.js";
import { mountPlantTissue } from "./plant_tissue.js";
import { mountScienceModules } from "./science_modules.js";
import { mountLandAssessment } from "./land_assessment.js";
import * as i18n from "../i18n/runtime.js?v=4";
import {
  DEFAULT_LITERS,
  DEFAULT_THEME,
  DEFAULT_UI_SCALE,
  FALLBACK_UI_SCALES,
  FALLBACK_LIQUID_VOLUME_UNITS,
  FALLBACK_MASS_UNITS,
  FALLBACK_SOLVER_CONFIG_DEFINITIONS,
  FALLBACK_VOLUME_UNITS,
} from "./constants.js";
import { createCalculatorController } from "./calculator.js";
import { createEditorController } from "./editor.js";
import { createHistoryController } from "./history.js";
import { createNotifications } from "./notifications.js";
import { createProfilesController } from "./profiles.js";
import { createSettingsController } from "./settings.js";
import { createShellController } from "./shell.js";
import { createSolverController } from "./solver.js";
import { createStocksController } from "./stocks.js";
import { renderAcidSolverReview } from "./acid_report_view.js";
import { replaceAcidAdjusters } from "./stock_acid_view.js";
import {
  buildNutrientSolutionPayload,
  nutrientSolutionHasSetup,
} from "./solver_payload.js";
import { createBrowserSnapshotStore, migrateStoredSelections } from "./browser_catalogue_storage.js";
import { createUnitService } from "./units.js";
import { createWaterController } from "./water.js";
import { mountWaterLab } from "./water_lab.js";

const notifications = createNotifications(i18n);
const snapshotStore = createBrowserSnapshotStore({
  convert: (snapshot) => api.migrateBrowserReferences(snapshot, i18n.t("catalogue.migrationFailed")),
  migrateStock: (stock) => api.migrateStockSettings(stock, i18n.t("stock.migrationFailed")),
});
let calculator;
let editor;
let history;
let profiles;
let settings;
let shell;
let solver;
let stocks;
let water;
let plantTissue;
let scienceModules;
let waterLab;
let acidReportForReview = null;
const acidSolverReview = document.getElementById("solverAcidSimulationReview");

function renderAcidReview() {
  if (!acidReportForReview) return;
  renderAcidSolverReview(acidSolverReview, acidReportForReview, i18n.t);
  acidSolverReview.hidden = false;
}

const units = createUnitService({
  onLitersChange({ previousLiters, nextLiters, scaleBatch, recalculate, invalidateSolver }) {
    if (scaleBatch && previousLiters > 0 && previousLiters !== nextLiters) {
      calculator.scaleBatch(previousLiters, nextLiters);
      solver.scaleFixedAmounts(previousLiters, nextLiters);
      stocks?.onBatchVolumeChange();
    }
    if (invalidateSolver) solver.renderResults(null);
    if (recalculate) calculator.scheduleRecalculate();
    settings?.render();
  },
  onDoseUnitsChange() {
    calculator.refreshDoseUnits();
    solver.refreshDoseUnits();
    history?.refreshDisplay();
    stocks?.refreshLocalized();
  },
});

water = createWaterController({
  api,
  i18n,
  notifications,
  onChange: () => {
    solver.renderResults(null);
    calculator.scheduleRecalculate();
    solver.scheduleRecommendation();
  },
});

solver = createSolverController({
  api,
  i18n,
  notifications,
  units,
  water,
  getSelectedFertilizers: () => calculator.collectSelectedFertilizerNames(),
  getStockSettings: () => stocks?.attachment || null,
  onApplyResult: (options) => calculator.applySolverResult(options),
  onFixedAmountsChange: () => profiles?.refreshSetupWarning(),
  onSolved: () => history?.refresh(),
  isActive: () => shell?.isActive("solver") || false,
});

calculator = createCalculatorController({
  api,
  i18n,
  notifications,
  units,
  water,
  getSolverResult: () => solver.lastResult,
  getSolverAllowed: () => solver.allowedFertilizers,
  getSolverUrea: () => solver.ureaAsNh4,
  getSolverRecipe: () => solver.resultRecipe,
  saveSnapshot: snapshotStore.save,
  getStockSettings: () => stocks?.attachment || null,
  onRecipeApplied(recipe) {
    stocks?.load(recipe.stock_solution || null);
    if (shell?.isActive("stocks")) shell.show("fertilizers");
  },
  onResultStateChange(current) {
    if (!current) stocks?.invalidate();
    else stocks?.refreshBatch();
  },
  onCalculation: (data) => shell.updateLiveResult(data),
  onShowCalculator: () => shell.show("fertilizers"),
});

stocks = createStocksController({
  api, i18n, units, notifications,
  onReviewAcidReport(review) {
    acidReportForReview = review;
    renderAcidReview();
    shell.show("solver", { scroll: false });
    acidSolverReview.focus();
    acidSolverReview.scrollIntoView({ block: "nearest" });
  },
  async onApplyAcidDoses(doses, isCurrent, stockSettings) {
    const fertilizers = await api.fetchFertilizers(i18n.t("errors.loadFertilizers"));
    if (!isCurrent()) return;
    calculator.setFertilizers(fertilizers);
    solver.setFertilizers(fertilizers);
    editor.setData(fertilizers);
    const next = replaceAcidAdjusters(solver.allowedFertilizers, solver.fixedGrams, solver.phAdjusterNames, doses);
    solver.setAllowedFertilizers(next.allowed, "replace");
    solver.setFixedGrams(next.fixed);
    solver.setPhAdjusters(next.roles);
    shell.show("solver");
    if (Object.values(solver.targets).some(value => Number.isFinite(value) && value > 0)) {
      const assignments = { ...stockSettings.assignments, ...Object.fromEntries(next.roles.map(name => [name, "separate"])) };
      await solver.runSolve({ allowAutoApply: false, stockSettings: { ...stockSettings, assignments } });
    }
  },
  getRecipe: () => calculator.currentRequest,
  getTargets: () => solver.targets,
  getWater: () => ({
    mg_per_l: water.buildWaterPayload(),
    ro_mg_per_l: water.buildRoPayload?.() ?? undefined,
    osmosis_percent: water.osmosisPercent,
  }),
  onDisplayResult(result) {
    const shown = result || calculator.lastCalculation;
    if (shown) water.renderCalculation(shown);
    else water.renderEmptyCalculation();
    document.querySelector("#stockSidebarLabel").textContent = result ? i18n.t("stock.expected") : "";
  },
  onSettingsChange: ({ valid = true } = {}) => {
    solver.invalidateRecommendation();
    if (!valid || water.osmosisPercent === null) return;
    Promise.resolve().then(() => snapshotStore.save(calculator.buildSolutionSnapshot()))
      .catch((error) => notifications.reportError(error, i18n.t("errors.saveFailed")));
  },
  onClose: () => shell.show("fertilizers"),
});

async function openSolverStocks() {
  if (!calculator.applySolverResult({ switchToCalculator: true })) return;
  try {
    if (await calculator.calculateAndRender()) shell.show("stocks");
  } catch (error) { notifications.reportError(error, i18n.t("stock.failed")); }
}

async function restoreSolverHistorySetup(setup = {}) {
  const missing = solver.missingFertilizers([...new Set([
    ...(setup.fertilizers_allowed || []),
    ...Object.keys(setup.fixed_grams || {}),
  ])]);
  if (missing.length) {
    throw new Error(i18n.t("errors.solverHistoryMissingFertilizers", { names: missing.join(", ") }));
  }

  const waterProfile = setup.water_profile || {};
  units.setLiters(setup.liters || DEFAULT_LITERS, {
    scaleBatch: false,
    recalculate: false,
    invalidateSolver: false,
  });
  water.setSelectedProfile("");
  water.applyProfile({
    name: "",
    mg_per_l: waterProfile.mg_per_l || {},
    ro_mg_per_l: waterProfile.ro_mg_per_l,
    osmosis_percent: waterProfile.osmosis_percent || 0,
  });
  solver.applyNutrientSolution({
    targets_mg_per_l: setup.targets || {},
    nutrient_bounds_mg_per_l: setup.nutrient_bounds_mg_per_l,
    inventory_uncertainty: setup.inventory_uncertainty,
    fertilizer_prices_per_kg: setup.fertilizer_prices_per_kg,
    fertilizer_stock_kg: setup.fertilizer_stock_kg,
    solution_chemistry: setup.solution_chemistry,
    solver_config: setup.solver_config || {},
  });
  solver.setAllowedFertilizers(setup.fertilizers_allowed || [], "replace");
  solver.setFixedGrams(setup.fixed_grams || {});
  solver.setPhAdjusters(setup.ph_adjuster_names || []);
  solver.setUreaAsNh4(setup.urea_as_nh4);
  stocks.load(setup.stock_settings || null);
  shell.show("solver");
}

history = createHistoryController({
  api,
  i18n,
  notifications,
  units,
  onRestore: restoreSolverHistorySetup,
});

editor = createEditorController({
  api,
  i18n,
  notifications,
  isActive: () => shell?.isActive("editor") || false,
  onCatalogChange(fertilizers) {
    calculator.setFertilizers(fertilizers);
    solver.setFertilizers(fertilizers);
    solver.renderResults(null);
    calculator.scheduleRecalculate();
  },
});

function getSavedRecipeWater(recipe) {
  if (recipe.water_mg_l == null && recipe.ro_mg_per_l == null) {
    return recipe.stock_solution?.source_water ?? null;
  }
  return {
    mg_per_l: recipe.water_mg_l || {},
    ro_mg_per_l: recipe.ro_mg_per_l ?? null,
    osmosis_percent: recipe.osmosis_percent ?? 0,
  };
}

async function applyRecipeProfile(recipe, context, isCurrent = () => true) {
  const missing = solver.missingFertilizers([...new Set([
    ...(recipe.fertilizers || []).map(({ name }) => name),
    ...(recipe.fertilizers_allowed || []),
  ])]);
  if (missing.length) {
    throw new Error(i18n.t("errors.recipeMissingFertilizers", { names: missing.join(", ") }));
  }
  let profile = null;
  let filename = "";
  const savedWater = getSavedRecipeWater(recipe);
  if (recipe.water_profile && !savedWater) {
    filename = recipe.water_profile.endsWith(".yml") ? recipe.water_profile : `${recipe.water_profile}.yml`;
    profile = await water.loadProfile(recipe.water_profile);
  }
  if (!isCurrent()) return false;
  const allowedContext = context || recipe?.filename || recipe?.name || "global";
  calculator.applyRecipe(recipe);
  solver.renderResults(null);
  if (recipe?.solver_config && Object.keys(recipe.solver_config).length) {
    solver.applyConfig({ ...solver.buildConfigPayload(), ...recipe.solver_config });
  }
  const restored = solver.setAllowedContext(allowedContext);
  if (!restored) {
    solver.setAllowedFertilizers(
      Array.isArray(recipe?.fertilizers_allowed)
        ? recipe.fertilizers_allowed
        : calculator.collectSelectedFertilizerNames(),
      "replace",
    );
  }
  if (profile) {
    water.setSelectedProfile(filename);
    water.applyProfile(profile);
  }
  if (recipe.osmosis_percent !== undefined && recipe.osmosis_percent !== null) {
    water.setOsmosisPercent(recipe.osmosis_percent);
  }
  if (savedWater) {
    water.setSelectedProfile("");
    water.applyProfile(savedWater);
  }
  calculator.scheduleRecalculate();
  return true;
}

function hasOwn(object, field) {
  return Boolean(object) && Object.prototype.hasOwnProperty.call(object, field);
}

async function loadReferencedSolverWater(profileName) {
  try {
    return await water.loadProfile(profileName);
  } catch (error) {
    throw new Error(i18n.t("errors.solverSetupMissingWater", { name: profileName }), { cause: error });
  }
}

function restoreProfileWater(appliedSolution, hasWaterSnapshot, profile, filename) {
  if (hasWaterSnapshot) {
    water.restoreSnapshot({
      water_profile_value: filename,
      water_unit: water.inputUnit,
      water_values: appliedSolution.water_mg_l,
      ro_mg_per_l: appliedSolution.ro_mg_per_l,
      osmosis_percent: appliedSolution.osmosis_percent,
    });
  } else if (profile) {
    water.setSelectedProfile(filename);
    water.applyProfile(profile);
  }
  if (hasOwn(appliedSolution, "osmosis_percent")) {
    water.setOsmosisPercent(appliedSolution.osmosis_percent);
  }
}

async function applyNutrientSolutionProfile(
  solution,
  { includeSetup = true, isCurrent = () => true } = {},
) {
  const appliedSolution = includeSetup
    ? solution
    : { targets_mg_per_l: solution?.targets_mg_per_l || solution?.targets || {} };
  const allowed = hasOwn(appliedSolution, "fertilizers_allowed")
    ? appliedSolution.fertilizers_allowed || []
    : null;
  const missing = solver.missingFertilizers([...new Set([...(allowed || []), ...Object.keys(appliedSolution.fixed_grams || {})])]);
  if (missing.length) {
    throw new Error(i18n.t("errors.solverSetupMissingFertilizers", { names: missing.join(", ") }));
  }

  let profile = null;
  let filename = "";
  const hasWaterSnapshot = hasOwn(appliedSolution, "water_mg_l");
  if (hasOwn(appliedSolution, "water_profile")) {
    filename = appliedSolution.water_profile.endsWith(".yml")
      ? appliedSolution.water_profile
      : `${appliedSolution.water_profile}.yml`;
    if (!hasWaterSnapshot) profile = await loadReferencedSolverWater(appliedSolution.water_profile);
  }
  if (!isCurrent()) return false;

  if (hasOwn(appliedSolution, "liters")) {
    units.setLiters(appliedSolution.liters, {
      scaleBatch: false,
      recalculate: false,
      invalidateSolver: false,
    });
  }
  solver.applyNutrientSolution(nutrientSolutionHasSetup(appliedSolution)
    ? { nutrient_bounds_mg_per_l: {}, inventory_uncertainty: null, fertilizer_prices_per_kg: null, fertilizer_stock_kg: null, solution_chemistry: null, ...appliedSolution }
    : appliedSolution);
  if (allowed) solver.setAllowedFertilizers(allowed, "replace");
  if (hasOwn(appliedSolution, "fixed_grams")) solver.setFixedGrams(appliedSolution.fixed_grams || {});
  if (hasOwn(appliedSolution, "ph_adjuster_names") || hasOwn(appliedSolution, "fixed_grams")) {
    solver.setPhAdjusters(appliedSolution.ph_adjuster_names || []);
  }
  if (hasOwn(appliedSolution, "urea_as_nh4")) solver.setUreaAsNh4(appliedSolution.urea_as_nh4);
  restoreProfileWater(appliedSolution, hasWaterSnapshot, profile, filename);
  if (nutrientSolutionHasSetup(appliedSolution)) {
    stocks.load(appliedSolution.stock_solution || null);
    calculator.scheduleRecalculate();
  }
  if (!allowed) solver.scheduleRecommendation();
  return true;
}

function buildTargetProfile(name, includeSetup) {
  if (solver.hasWueDraft) throw new Error(i18n.t("tissue.wueDraft"));
  solver.requireValidInputs();
  return buildNutrientSolutionPayload({
    name,
    targets: solver.targets,
    includeSetup,
    liters: units.liters,
    waterProfile: water.selectedProfile,
    waterMgPerL: water.buildWaterPayload(),
    roMgPerL: water.buildRoPayload(),
    osmosisPercent: includeSetup ? water.requireOsmosisPercent() : undefined,
    allowedFertilizers: solver.allowedFertilizers,
    fixedGrams: solver.fixedGrams,
    phAdjusterNames: solver.phAdjusterNames,
    ureaAsNh4: solver.ureaAsNh4,
    solverConfig: solver.buildConfigPayload(),
    nutrientLimits: includeSetup ? solver.buildNutrientLimits() : {},
    inventoryOptions: includeSetup ? solver.buildInventoryOptions() : null,
    fertilizerPrices: includeSetup ? solver.buildFertilizerPrices() : null,
    fertilizerStock: includeSetup ? solver.buildFertilizerStock() : {},
    solutionChemistry: includeSetup ? solver.buildSolutionChemistry() : null,
    stockSettings: includeSetup ? stocks.attachment : null,
  });
}

profiles = createProfilesController({
  api,
  i18n,
  notifications,
  actions: {
    applyNutrientSolution: applyNutrientSolutionProfile,
    applyRecipeProfile,
    applySolverResult: (options) => calculator.applySolverResult(options),
    buildCalculatorRecipe: (name) => calculator.buildRecipePayloadFromSelection(name),
    buildNutrientSolution: buildTargetProfile,
    buildSolverRecipe: (name) => calculator.buildRecipePayloadFromSolver(name),
    getActiveFixedAmountCount: () => solver.activeFixedAmountCount,
    hasSolverResult: () => solver.canApplyResult,
    resetSolverTargets: () => solver.resetTargets(),
  },
});

shell = createShellController({
  i18n,
  onViewChange(nextView, previousView) {
    if (previousView === "editor") editor.deactivate();
    if (previousView === "solver") solver.deactivate();
    profiles.setMode(nextView === "solver" ? "solver" : "calculator");
    if (nextView === "editor") editor.activate();
    if (nextView === "solver") solver.activate();
    if (nextView === "fertilizers") calculator.refreshLocalized();
    if (nextView === "tissue") plantTissue?.activate();
    if (nextView === "water-lab") waterLab?.activate();
    if (nextView === "soil") scienceModules?.activateSoil();
    stocks.setActive(nextView === "stocks");
    if (nextView === "stocks") stocks.open();
    else stocks.close();
  },
});

function refreshLocalizedUi() {
  notifications.refreshApiStatus();
  settings.render();
  shell.refreshLocalized();
  profiles.refreshLocalized();
  water.refreshLocalized();
  waterLab?.refreshLocalized();
  if (shell.isActive("editor")) editor.refreshLocalized();
  else if (shell.isActive("solver")) solver.refreshLocalized();
  else if (shell.isActive("fertilizers")) calculator.refreshLocalized();
  history.refreshLocalized();
  stocks.refreshLocalized();
  renderAcidReview();
}

settings = createSettingsController({
  units,
  i18n,
  persistPreferences: api.persistPreferences,
  onLocaleChange: refreshLocalizedUi,
  onUnitsChange: () => { history.refreshDisplay(); stocks.refreshLocalized(); },
  clearSolverHistory: api.clearSolverHistory,
  onSolverHistoryChange: () => history.refresh(),
  reportError: notifications.reportError,
});

function resourceValue(result, fallback, message, errors) {
  if (result.status === "fulfilled") return result.value;
  errors.push({ error: result.reason, message });
  return fallback;
}

async function loadStartupResources() {
  const results = await Promise.allSettled([
    api.fetchPreferenceOptions(i18n.t("errors.loadPreferenceOptions")),
    api.fetchSolverConfigDefinitions(i18n.t("errors.loadSolverConfig")),
    api.fetchFertilizerCompKeys(i18n.t("errors.loadFertilizerSchema")),
    api.fetchFertilizers(i18n.t("errors.loadFertilizers")),
    api.fetchMolarMasses(i18n.t("errors.loadMolarMasses")),
    api.fetchWaterProfiles(i18n.t("errors.loadWaterProfiles")),
    api.fetchRecipes(i18n.t("errors.loadRecipes")),
    api.fetchNutrientSolutions(i18n.t("errors.loadNutrientSolutions")),
    api.fetchUnitDefinitions(i18n.t("errors.loadUnitSchema")),
    api.fetchAppVersion(),
  ]);
  const errors = [];
  return {
    preferenceOptions: resourceValue(results[0], {
      defaultTheme: DEFAULT_THEME,
      defaultUiScale: DEFAULT_UI_SCALE,
      themes: [DEFAULT_THEME],
      uiScales: [...FALLBACK_UI_SCALES],
      locales: i18n.supportedLocales,
    }, i18n.t("errors.loadPreferenceOptions"), errors),
    solverConfigDefinitions: resourceValue(
      results[1],
      [...FALLBACK_SOLVER_CONFIG_DEFINITIONS],
      i18n.t("errors.loadSolverDefaults"),
      errors,
    ),
    fertilizerKeys: resourceValue(results[2], [], i18n.t("errors.loadFertilizerSchema"), errors),
    fertilizers: resourceValue(results[3], [], i18n.t("errors.loadFertilizers"), errors),
    molarMasses: resourceValue(results[4], {}, i18n.t("errors.loadMolarMasses"), errors),
    waterProfiles: resourceValue(results[5], [], i18n.t("errors.loadWaterProfiles"), errors),
    recipes: resourceValue(results[6], [], i18n.t("errors.loadRecipes"), errors),
    solutions: resourceValue(results[7], [], i18n.t("errors.loadNutrientSolutions"), errors),
    unitDefinitions: resourceValue(results[8], {
      volumeUnits: [...FALLBACK_VOLUME_UNITS],
      massUnits: [...FALLBACK_MASS_UNITS],
      liquidVolumeUnits: [...FALLBACK_LIQUID_VOLUME_UNITS],
    }, i18n.t("errors.loadUnitSchema"), errors),
    appVersion: results[9].status === "fulfilled" ? results[9].value : "",
    errors,
  };
}

async function loadInitialWater(preferences, errors) {
  const preferred = preferences.last_water_profile || "default.yml";
  try {
    const profile = await water.loadProfile(preferred);
    water.setSelectedProfile(preferred.endsWith(".yml") ? preferred : `${preferred}.yml`);
    water.applyProfile(profile);
  } catch {
    try {
      const profile = await water.loadProfile("default");
      water.setSelectedProfile("default.yml");
      water.applyProfile(profile);
    } catch (defaultError) {
      errors.push({ error: defaultError, message: i18n.t("errors.loadWaterProfile") });
      notifications.reportError(defaultError, i18n.t("errors.loadWaterProfile"));
      water.renderTable();
    }
  }
}

async function init() {
  notifications.setApiStatus(i18n.t("status.loadingData"), "loading");
  const [preferences, resources] = await Promise.all([api.loadPreferences(), loadStartupResources()]);
  resources.errors.forEach(({ error, message }) => notifications.reportError(error, message));

  i18n.configureSupportedLocales(resources.preferenceOptions.locales);
  settings.mount(preferences, resources.unitDefinitions, resources.preferenceOptions);
  water.setResources({ profiles: resources.waterProfiles, masses: resources.molarMasses });
  water.mount();
  document.querySelector("#waterContinueToSolver").addEventListener("click", () => {
    if (water.osmosisPercent === null) {
      document.querySelector("#osmosisPercent").focus();
      return;
    }
    shell.show("solver");
  });
  calculator.mount();
  stocks.mount();
  document.querySelector("#makeSolverStocks").addEventListener("click", openSolverStocks);
  calculator.setFertilizers(resources.fertilizers);
  solver.setFertilizers(resources.fertilizers, { persist: false });
  solver.mount({ configDefinitions: resources.solverConfigDefinitions, config: preferences.solver_config || {} });
  editor.setData(resources.fertilizers, resources.fertilizerKeys);
  editor.mount();
  profiles.setFavorites(preferences);
  profiles.setProfiles({ recipeProfiles: resources.recipes, solutions: resources.solutions });
  profiles.mount();
  shell.mount({ version: resources.appVersion });
  history.mount();
  waterLab = mountWaterLab({ api, i18n });
  scienceModules = mountScienceModules({ api, i18n, onNutritionContext: solver.setSoilContext });
  mountLandAssessment({ i18n });
  plantTissue = mountPlantTissue({ api, i18n, onNutritionContext: solver.setTissueContext });
  const migrationMessage = i18n.t("catalogue.migrationFailed");
  const reportMigrationError = (error) => {
    resources.errors.push({ error, message: migrationMessage });
    notifications.reportError(error, migrationMessage);
  };
  try { migrateStoredSelections(resources.fertilizers); }
  catch (error) { reportMigrationError(error); }
  solver.setAllowedContext("global");

  let snapshot = null;
  try {
    snapshot = await snapshotStore.restore();
  } catch (error) {
    reportMigrationError(error);
    if (!window.confirm(i18n.t("catalogue.recoverSnapshot"))) {
      notifications.finishStartup(resources.errors);
      return;
    }
    try { await snapshotStore.recover(); }
    catch (recoveryError) {
      reportMigrationError(recoveryError);
      notifications.finishStartup(resources.errors);
      return;
    }
  }
  if (snapshot) {
    water.restoreSnapshot(snapshot);
    units.setLiters(snapshot.liters || DEFAULT_LITERS, {
      scaleBatch: false,
      recalculate: false,
      invalidateSolver: false,
    });
    calculator.applyRecipe({
      fertilizers: snapshot.fertilizers || [],
      urea_as_nh4: snapshot.urea_as_nh4,
      stock_solution: snapshot.stock_solution,
      inventory_uncertainty: snapshot.inventory_uncertainty,
      solution_chemistry: snapshot.solution_chemistry,
      ph_adjuster_names: snapshot.ph_adjuster_names,
    }, { applyLiters: false });
    try {
      await calculator.calculateAndRender();
    } catch (error) {
      resources.errors.push({ error, message: i18n.t("errors.calculateFailed") });
      notifications.reportError(error, i18n.t("errors.calculateFailed"));
    }
    notifications.finishStartup(resources.errors);
    return;
  }

  await loadInitialWater(preferences, resources.errors);
  try {
    const recipe = await api.fetchDefaultRecipe(i18n.t("errors.loadDefaultRecipe"));
    calculator.applyRecipe(recipe, { applyLiters: false });
    await calculator.calculateAndRender();
  } catch (error) {
    resources.errors.push({ error, message: i18n.t("errors.loadDefaultRecipe") });
    notifications.reportError(error, i18n.t("errors.loadDefaultRecipe"));
    calculator.refreshLocalized();
  }
  notifications.finishStartup(resources.errors);
}

init().catch((error) => {
  notifications.reportError(error, i18n.t("errors.unknown"));
  notifications.setApiStatus(i18n.t("status.dataIncomplete"), "error");
});
