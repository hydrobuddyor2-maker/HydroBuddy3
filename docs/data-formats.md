# Data formats

Horticalc calculates and persists canonical quantities. Display units and UI
language never rename stored keys or change the physical value.

## Data layout

Shipped data is read from:

- `data/fertilizers.csv` and `data/molar_masses.yml`;
- `data/water_profiles/*.yml` and `data/nutrient_solutions/*.yml`;
- `recipes/*.yml`.

User edits are written below `user/`: fertilizer overrides and disabled names,
preferences, Solver history, water profiles, target profiles, and recipes. A
user YAML file overrides a shipped file with the same filename. Deleting that
user file reveals the shipped version again.

Path resolution and portable-directory creation are owned by
`src/horticalc/paths.py`; CSV/YAML loading and saving are owned by
`src/horticalc/data_io.py`.

## Canonical units

| Quantity | Stored contract | UI alternatives |
| --- | --- | --- |
| Batch volume | liters | L, US gal, Imp gal, m³ |
| Solid dose | `grams` in g | g, kg, oz, lb |
| Liquid dose | `grams` interpreted as mL | mL, L, US fl oz, Imp fl oz |
| Element, oxide, and water concentration | `mg/L` | water input may show `mmol/L` |
| Ion concentration | `mmol/L` and `meq/L` | fixed |
| EC | `mS/cm` and `uS/cm` | fixed |

Exact conversion factors come from `src/horticalc/units.py` and are exposed to
the UI by `GET /schema/units`.

## Fertilizer CSV

The catalogue begins with these fields:

| Column | Meaning |
| --- | --- |
| `Düngername` | Unique product name |
| `Liquid` | `0` for solid, `1` for liquid |
| `Gewicht` | Positive weight factor; density for liquids |
| `SolverMaxDosePerL` | Optional non-negative variable Solver limit |

Remaining numeric columns are composition mass fractions. Supported forms are
defined by `COMP_COLS` in `src/horticalc/chemistry.py`: nitrogen forms, common
oxides and salts, and trace elements. For example, `0.14` is 14% by mass.

For a canonical dose:

```text
effective product mass (g) = grams × Gewicht
nutrient concentration (mg/L) = grams × Gewicht × fraction × 1000 / liters
```

An empty `SolverMaxDosePerL` is unlimited; `0` excludes a product from variable
Solver dosing but not from an explicit fixed dose.

## Water profiles

```yaml
name: Example water
source: Laboratory report, 2026-01-15
osmosis_percent: 0
mg_per_l:
  Ca: 80
  Mg: 20
  HCO3: 120
```

`osmosis_percent` is between `0` and `100`. Horticalc multiplies every source-
water concentration by `1 - osmosis_percent / 100`; RO water is modelled as
`0 mg/L`. Accepted water keys are `ALLOWED_WATER_KEYS` in
`src/horticalc/chemistry.py`.

## Calculator recipes

```yaml
name: Example recipe
liters: 10
water_profile: default
osmosis_percent: 0
urea_as_nh4: false
fertilizers:
  - name: Yara Tera CALCINIT
    grams: 10
```

`liters` must be positive. Fertilizer amounts are finite and non-negative. The
shipped `default.yml` contains no fertilizer. Reference recipes are zero-water
calculations; manufacturer recipes transcribe source-specific published doses.

Recipes saved through the API may instead store inline `water_mg_l` and optional
`ro_mg_per_l` with `osmosis_percent`. The analysis is validated and retained,
including unknown and below-detection-limit evidence. Do not mix a saved
`water_profile` reference with inline analysis. A reopened inline recipe can be
sent directly to the calculation and stock-plan APIs without losing its water basis.

Custom fertilizer records in the active catalogue receive a persistent `user-` UUID in
`CatalogueId`. `CatalogueAliases` stores historical custom display names as a JSON
array in the existing user CSV. Renaming does not change the identifier or assay;
old recipe and browser references are migrated through the same catalogue resolver.
Names already reserved by another record are rejected. Historical factory CSVs without
persisted identifiers remain readable.

### Greenhouse production catalogue

The shipped catalogue contains 79 selected fertilizer grades, including
single-nutrient salts, commercial grades, chelated and inorganic trace
sources, selected international and Iran-market NPK grades, acidifying PK, and conditional pH and alternative nutrient sources. AgSil and two partial Agroland mineral assays are fixed-dose-only, not automatic solver options; their declared inventory is not proof of plant availability or a complete organic nitrogen balance. The shipped
target catalogue preserves all 88 original nutrient target profiles. The three shipped
recipes are the empty default and two calculator verification recipes.
The reviewed selection and exclusions are recorded in
`data/greenhouse_catalogue_manifest.json`.

A target profile is not a fixed manufacturer dose schedule. Distinct crop,
substrate, growth stage, and replenishment targets retain their original
source and unit. Research and historical targets retain their original purpose;
they are not automatically approved field recommendations. Retired fixed
manufacturer schedules are historical test inputs only; they are not
packaged or loaded by the application. Personal user recipes remain
unchanged. A missing fertilizer must be explicitly restored or replaced
by the user; a recipe is not silently recalculated with another grade.

A retained commercial assay is not proof of complete ionic identity or
stock solubility. Missing evidence remains explicitly unresolved.

### Stock preparation attachment

Recipes may contain an optional `stock_solution` object. Its validated schema
is `StockSettings` in `src/horticalc/stock_solutions.py`. Optional
`temperature_min_c`, `temperature_c` and `temperature_max_c` fields on each
tank are ordered liquid temperatures. Operational plans use the default
`temperature_policy: fixed_25` regardless of previously recorded temperatures;
`research_range` explicitly opts into scientific temperature scenarios. Optional `carrier_temperature` and
`final_temperature` objects use the same fields. Omitted values are unknown,
not zero or 25 °C. Each liquid-temperature object may also store optional
`chemistry_evidence` (`solvent_kg_per_l`, `inorganic_carbon_mmol_per_l`,
`measured_ph`, `residual_charge_eq_per_kg_water`, `allocate_solids`,
`phase_scope` (`selected` or `all_supported`)). These
are explicit liquid-state inputs, not derived from weather. Older
attachments with one temperature remain valid:

```yaml
stock_solution:
  schema_version: 2
  tanks:
    A: {liters: 1, factor: 100}
    B: {liters: 1, factor: 100}
  assignments:
    Yara Tera CALCINIT: A
  source_water: {mg_per_l: {Ca: 80}, osmosis_percent: 0}
```

Tank keys are A, B and optional C. Stock volumes are finished liters; factors
must exceed 1. Assignments use a catalog material name and A/B/C, `separate`, or
`null` for an unresolved assignment. Duplicate recipe rows are combined by name
for preparation only. Empty tanks are not dosed.

The attachment also records `material_fingerprints` for reassessment.
Fingerprints bind material name, liquid flag, density/weight factor
and composition, excluding Solver limits. Quantities and findings are computed
again. A changed definition retains its previously reviewed fingerprint until
the user explicitly confirms the assignment against the current product data.
Missing attachments retain the ordinary recipe behavior. The UI restores
`source_water` when present instead
of resolving a potentially changed named water profile.

For canonical recipe dose `q` in `V` liters, a stock of `S` finished liters at
factor `F` contains `q / V * S * F` of that product. Dose `1000 / F` mL per final
liter. The usual solid-g/liquid-mL convention applies; density conversion occurs
in the existing calculation core. Water contributions are normalized separately
and the source-water RO fraction applied once. Stocks use mineral-free
RO/distilled water and displace batch water using an additive-volume estimate.

Composition-based suggestions inspect pairs of different fertilizer products,
not ingredients within one manufacturer formulation. They identify potential
calcium/phosphorus, calcium/sulfate, magnesium/phosphorus, carbonate and silicon
mixing risks. Trace-metal contents alone do not trigger a finding. Oxide
declarations do not identify chemical species, chelators, pH or product
solubility limits. Findings
are advisory and do not establish either incompatibility or compatibility.

Loading a version-one recipe attachment migrates mineral-free preparation-water
settings to version two and saves the original file beside it with a
`.legacy-backup` suffix (numbered when necessary). Mineralized preparation water
is rejected with an explanation; the original file stays unchanged. The desktop
snapshot uses the same migration through an internal endpoint and retains its
original value under `last_solution_calculated_stock_backup`. Normal planning
and saving accept only the current schema.

## Nutrient target profiles

```yaml
name: Example target
source: Example Author (2026)
targets_mg_per_l:
  N_total: 140
  P: 30
  K: 180
solver_config:
  solver_model: hierarchical
  target_priorities:
    N_total: {under: 1, over: 1}
```

Targets are elemental `mg/L`; accepted keys are `ALLOWED_TARGET_KEYS` in
`src/horticalc/chemistry.py`. `K2O`, `P2O5`, and `SO4` are composition forms,
not target aliases. `S` means elemental sulfur.

A target profile may also store a complete Solver setup: `liters`,
`water_profile`, `osmosis_percent`, `fertilizers_allowed`, `fixed_grams`,
`urea_as_nh4`, and `solver_config`. The normalization contract shared by API
and YAML is in `src/horticalc/nutrient_profiles.py`.

## Sulfur conversion and profile sources

When a source reports sulfate or sulfur trioxide, convert it to elemental
sulfur before storing a target:

```text
S mg/L = SO4 mg/L × molar_mass(S) / molar_mass(SO4)
S mg/L = SO3 mg/L × molar_mass(S) / molar_mass(SO3)
```

Each shipped target YAML contains its own concise provenance and any required
conversion note. That file, rather than a second catalogue in the docs, owns
the source for its values.

## Results

Calculator JSON groups the full solution, fertilizer-only contribution, and
water-only contribution into elemental, oxide, ion, ion-balance, and EC data.
It also returns NPK metrics, Sluijsmann, batch liters, and RO-water proportion.
The authoritative mapping is `CalcResult.to_dict()` in `src/horticalc/core.py`.

Solver JSON returns the actual solver model, fertilizer doses,
`objective_elements`, target and achieved concentrations, residuals, and
priority audit data. `SolveResult.to_dict()` in `src/horticalc/solver.py` owns
the authoritative mapping. The HTTP representations are available in generated
OpenAPI as described in [HTTP API](api.md).

Optional CSV `ChemistryIdentity` stores JSON with a nonempty `source` and exactly one of `identity_id` or `ion_forms`. Missing fields retain legacy storage behavior. The packaged reference identities and reviewed assay fingerprints do not replace supplier analysis.

Multi-tank attachments accept 2–12 named tanks (A–L). Existing schema version 2 attachments with up to eight tanks remain valid. Reducing the number clears assignments to removed tanks; no fertilizer is silently reassigned. The thirteenth tank is rejected.

On migration of an old full user fertilizer CSV, the retired factory assay fingerprint list prevents unchanged removed factory products from returning as custom products. The original factory values and their standard ten-significant-digit CSV serialization are recognized. Edited retired assays and explicitly saved modern overrides remain user data; the old full CSV is backed up. The fingerprint list is migration metadata only, never a production fertilizer catalogue.

The material audit separates commercial declarations from ideal-formula and nominal aqueous solution references. Reference comparisons are not batch certificates. The four legacy acid names represent nominal mass-percent aqueous references at 20 °C; their volume-to-mass factors are reference densities, and they are fixed-dose-only. Verify the actual product concentration and density before use. The nitrate assay column stores elemental nitrate nitrogen, not the mass of nitrate ion.

Commercial reconciliation reports distinguish approximate labels, guaranteed minima, legacy supplier grades, stoichiometric estimates and unknown impurities. Omitted unquantified components are not certified zero; numerical inventory is nominal and not a complete batch assay.

Optional `MaterialFamily` and `LabelSource` columns persist user classification and bag evidence text in user overrides; family is not an ionic identity. The existing `comp` field always stores normalized as-sold mass fractions. The bag-label API accepts percentages and converts elemental/oxide forms in the shared Python engine. The supplied template's physical evidence is never copied. All calculation and delivery modes use the same record.


### Browser catalogue recovery

The existing browser snapshot is migrated as one operation (stock schema and catalogue
references). Invalid JSON, alias collisions, or failed conversion leave the original
snapshot intact and block replacement. Reload retries restoration. If the user explicitly
chooses recovery, the exact original bytes are archived under
`horticalc.catalogue_recovery::last_solution_calculated` (with a suffix if needed),
then a new recipe may be started. An archive-write failure does not clear the original.
Selection contexts are preflighted before migration; the explicit Clear control can
archive and reset an invalid selection. Signed server-side histories are not modified.
