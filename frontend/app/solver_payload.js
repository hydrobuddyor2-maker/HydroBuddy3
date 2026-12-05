import { parseAssayInput } from "./formatting.js";

export function formatClipboardIonLabel(key) {
  return key === "N_total" ? "N" : key;
}

export const NUTRIENT_SOLUTION_SETUP_FIELDS = [
  "liters",
  "water_profile",
  "water_mg_l",
  "ro_mg_per_l",
  "osmosis_percent",
  "fertilizers_allowed",
  "fixed_grams",
  "ph_adjuster_names",
  "urea_as_nh4",
  "solver_config",
  "nutrient_bounds_mg_per_l",
  "inventory_uncertainty",
  "fertilizer_prices_per_kg",
  "fertilizer_stock_kg",
  "solution_chemistry",
  "stock_solution",
  "advisory_nutrient_bounds",
];

export function positiveEntries(values = {}) {
  return Object.fromEntries(
    Object.entries(values).filter(([, value]) => Number(value) > 0),
  );
}

export function activeFixedAmountCount(values = {}) {
  return Object.keys(positiveEntries(values)).length;
}

export function nutrientSolutionHasSetup(solution = {}) {
  return NUTRIENT_SOLUTION_SETUP_FIELDS.some((field) =>
    Object.prototype.hasOwnProperty.call(solution, field)
  );
}

export function buildNutrientSolutionPayload({
  name,
  targets,
  includeSetup = false,
  liters,
  waterProfile,
  waterMgPerL,
  roMgPerL,
  osmosisPercent,
  allowedFertilizers,
  fixedGrams,
  phAdjusterNames = [],
  ureaAsNh4,
  solverConfig,
  nutrientLimits = {},
  inventoryOptions,
  solutionChemistry,
  fertilizerPrices,
  fertilizerStock = {},
  stockSettings = null,
}) {
  const payload = {
    name,
    source: "Horticalc UI",
    targets_mg_per_l: targets,
  };
  if (!includeSetup) return payload;
  return {
    ...payload,
    liters,
    ...(waterProfile ? { water_profile: String(waterProfile).replace(/\.yml$/i, "") } : {}),
    ...(waterMgPerL == null ? {} : { water_mg_l: { ...waterMgPerL } }),
    ...(roMgPerL == null ? {} : { ro_mg_per_l: { ...roMgPerL } }),
    osmosis_percent: osmosisPercent,
    fertilizers_allowed: [...allowedFertilizers],
    fixed_grams: positiveEntries(fixedGrams),
    ...(phAdjusterNames.length ? { ph_adjuster_names: phAdjusterNames.filter((name) => Number(fixedGrams?.[name]) > 0) } : {}),
    urea_as_nh4: ureaAsNh4,
    solver_config: solverConfig,
    ...(Object.keys(nutrientLimits).length ? { nutrient_bounds_mg_per_l: nutrientLimits } : {}),
    ...(inventoryOptions == null ? {} : { inventory_uncertainty: inventoryOptions }),
    ...(solutionChemistry == null ? {} : { solution_chemistry: solutionChemistry }),
    ...(fertilizerPrices == null ? {} : { fertilizer_prices_per_kg: fertilizerPrices }),
    ...(Object.keys(fertilizerStock).length ? { fertilizer_stock_kg: fertilizerStock } : {}),
    ...(stockSettings == null ? {} : { stock_solution: stockSettings }),
  };
}

export function parseNutrientLimitInputs(inputs) {
  const limits = {};
  for (const [element, sides] of Object.entries(inputs)) {
    const minimum = parseAssayInput(sides.minimum);
    const maximum = parseAssayInput(sides.maximum);
    if (minimum === null && maximum === null) continue;
    if ([minimum, maximum].some((value) => value !== null && (!Number.isFinite(value) || value < 0))
        || (minimum !== null && maximum !== null && minimum > maximum)) {
      return { invalidElement: element };
    }
    limits[element] = {
      ...(minimum === null ? {} : { minimum }),
      ...(maximum === null ? {} : { maximum }),
    };
  }
  return { limits };
}

export function buildSolvePayload({
  liters,
  targetValues,
  nutrientLimits = {},
  inventoryOptions,
  solutionChemistry,
  fertilizerPrices,
  fertilizerStock = {},
  waterMgPerL,
  roMgPerL,
  osmosisPercent,
  allowedFertilizers,
  fixedGrams,
  phAdjusterNames = [],
  ureaAsNh4,
  solverConfig,
}) {
  return {
    liters,
    targets: { ...targetValues },
    ...(Object.keys(nutrientLimits).length ? { nutrient_bounds_mg_per_l: nutrientLimits } : {}),
    ...(inventoryOptions == null ? {} : { inventory_uncertainty: inventoryOptions }),
    ...(solutionChemistry == null ? {} : { solution_chemistry: solutionChemistry }),
    ...(fertilizerPrices == null ? {} : { fertilizer_prices_per_kg: fertilizerPrices }),
    ...(Object.keys(fertilizerStock).length ? { fertilizer_stock_kg: fertilizerStock } : {}),
    water_profile: {
      mg_per_l: waterMgPerL,
      osmosis_percent: osmosisPercent,
      ...(roMgPerL == null ? {} : { ro_mg_per_l: roMgPerL }),
    },
    fertilizers_allowed: allowedFertilizers,
    fixed_grams: positiveEntries(fixedGrams),
    ...(phAdjusterNames.length ? { ph_adjuster_names: phAdjusterNames.filter((name) => Number(fixedGrams?.[name]) > 0) } : {}),
    urea_as_nh4: ureaAsNh4,
    solver_config: solverConfig,
  };
}

export function solverResultDisplayKeys(data, summaryColumnOrder) {
  const nitrogenKeys = ["N_total", "N_NO3", "N_NH4", "N_UREA"];
  const orderedKeys = [
    ...nitrogenKeys,
    ...summaryColumnOrder.map(({ element }) => element).filter((key) => !nitrogenKeys.includes(key)),
  ];
  const seen = new Set(orderedKeys);
  const addKey = (key) => {
    if (key && !seen.has(key)) {
      seen.add(key);
      orderedKeys.push(key);
    }
  };
  Object.keys(data?.targets_mg_per_l || {}).forEach(addKey);
  Object.keys(data?.achieved_elements_mg_per_l || {}).forEach(addKey);
  Object.keys(data?.nutrient_diagnostics?.elements || {}).forEach(addKey);
  (data?.objective_elements || []).forEach(addKey);
  return orderedKeys;
}
