# HTTP API

Horticalc exposes a loopback HTTP API for calculation automation. The desktop
launcher chooses an available local port. For a fixed development endpoint,
complete the [source setup](../CONTRIBUTING.md#set-up-from-source) and use the
commands below.

The supported endpoints cover calculation, Solver, health, and their
machine-readable schemas.

## Run locally

After completing the source setup, start a fixed development endpoint.

Linux:

```bash
./.venv/bin/python -m uvicorn api.app:app --host 127.0.0.1 --port 8000
```

Windows PowerShell:

```powershell
.\.venv\Scripts\python.exe -m uvicorn api.app:app --host 127.0.0.1 --port 8000
```

## Supported endpoints

| Method | Path | Purpose |
| --- | --- | --- |
| `GET` | `/health` | Return the service status and current application version. |
| `GET` | `/schema/fertilizer-comp-keys` | Return accepted fertilizer composition keys. |
| `GET` | `/schema/solver-config` | Return Solver configuration definitions and defaults. |
| `GET` | `/schema/units` | Return supported volume and dose units. |
| `POST` | `/calculate` | Calculate a solution from explicit fertilizer doses. |
| `POST` | `/solve` | Solve nutrient targets into fertilizer doses. |

FastAPI publishes the exact request and response schemas at `/docs` and
`/openapi.json`. Those generated schemas, the Pydantic models in `api/app.py`,
and the domain keys in `src/horticalc/chemistry.py` own field-level truth.

## Calculate

`POST /calculate` accepts a positive batch volume, fertilizer names and
non-negative canonical doses, optional water composition, RO-water proportion,
and the urea-display mode.

Example for Bash:

```bash
curl -s http://127.0.0.1:8000/calculate \
  -H 'Content-Type: application/json' \
  --data '{
    "liters": 10,
    "fertilizers": [{"name": "Yara Tera CALCINIT", "grams": 10}],
    "water_mg_l": {},
    "osmosis_percent": 100,
    "urea_as_nh4": false
  }'
```

Equivalent PowerShell:

```powershell
$body = @{
  liters = 10
  fertilizers = @(@{name = "Yara Tera CALCINIT"; grams = 10})
  water_mg_l = @{}
  osmosis_percent = 100
  urea_as_nh4 = $false
} | ConvertTo-Json -Depth 4
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/calculate `
  -ContentType "application/json" -Body $body
```

Instead of `water_mg_l`, `water_profile_name` may select a stored profile. The
response reports elemental and oxide concentrations, ions, ion balances,
water/fertilizer contributions, EC, NPK metrics, Sluijsmann, volume, and
RO-water proportion.

## Solve

`POST /solve` accepts elemental targets, a positive batch volume, allowed
fertilizer names, optional fixed doses, optional water, and Solver settings.

Example for Bash:

```bash
curl -s http://127.0.0.1:8000/solve \
  -H 'Content-Type: application/json' \
  --data '{
    "targets": {"N_total": 155, "Ca": 190},
    "liters": 10,
    "water_profile": {"mg_per_l": {}, "osmosis_percent": 100},
    "fertilizers_allowed": ["Yara Tera CALCINIT"],
    "fixed_grams": {},
    "urea_as_nh4": false,
    "solver_config": {"solver_model": "nnls_tuning"}
  }'
```

Equivalent PowerShell:

```powershell
$body = @{
  targets = @{N_total = 155; Ca = 190}
  liters = 10
  water_profile = @{mg_per_l = @{}; osmosis_percent = 100}
  fertilizers_allowed = @("Yara Tera CALCINIT")
  fixed_grams = @{}
  urea_as_nh4 = $false
  solver_config = @{solver_model = "nnls_tuning"}
} | ConvertTo-Json -Depth 5
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/solve `
  -ContentType "application/json" -Body $body
```

The response identifies the model used, proposed doses, objective elements,
targets, achieved concentrations, errors, and model-specific priority audit
data. A successful API solve is also recorded in local Solver history when the
configured retention limit permits it; a history-write failure does not replace
a valid Solver response.

Canonical API `grams` means grams for solid fertilizers and milliliters for
liquid fertilizers. Concentrations use `mg/L`. See [Data formats](data-formats.md)
and [Solver](solver.md).

## Validation and errors

Malformed request bodies return HTTP `400`; model-shape and bounded-field errors
return `422`; domain validation such as unknown nutrient keys or fertilizer
names returns `400`. A named water profile that does not exist returns `404`.
All numeric inputs must be finite, and concentrations and doses must be
non-negative. Request bodies are limited to 1 MiB.

## Internal routes

Preferences, Solver history, launcher activation, fertilizer persistence,
water-profile persistence, nutrient-target profiles, recipes, molar-mass data,
and the static frontend are implementation APIs for the desktop UI. They may be
visible in OpenAPI, but they are not part of the supported external contract
defined by this page. The persistence and desktop-data routes require the
authenticated session established by the launcher and reject foreign origins.

The desktop stock planner uses `POST /stock-solutions/plan`, under the same
session and origin checks. It accepts `recipe` with the calculation input shape
and `settings` with the version-two recipe stock-attachment shape described in
[Data formats](data-formats.md#stock-preparation-attachment). The response
contains material assignments, finished stock quantities, per-liter and batch
dosing, advisory product-pair findings, the normalized settings, and the
expected diluted solution with its adjusted water contribution. Set
`suggest_assignments: true` to fill open assignments from declared composition;
existing choices are preserved. Normal planning does not assign products
automatically. Request-level `assess_chemistry: false` skips equilibrium screening
without changing the nominal delivery calculation, individual solubility screen,
or the saved settings. `preview_separation: true` evaluates reassignment of
conflicting products using the same planner; the original response remains intact.
`separation_preview.candidate` is a separate trial plan, not a saved recipe.
A ready trial reduces pair warnings and is complete and exportable; it does not
establish physical compatibility. Request `preview_dilution: true` for an
exploratory half-factor, double-finished-volume trial for tanks above a reference
screen. New preparation-water evidence is not inferred; entered injector flow
is retained and checked against required flow. The candidate is not ready when
qualified reference coverage or the delivery requirements are not met.
A qualified monotonic temperature range may include `temperature_guidance`
with the original and checked alternative temperature/limit, source and basis;
this is conditional single-product guidance, never a change to saved settings. `complete` is false and `final_solution` is null
while any ingredient remains unassigned. Chemistry review findings do not
disable the arithmetic. `exportable` requires complete assignments, sufficient
stock capacity for the batch and reviewed product changes. A `material_changed`
finding includes the current `fingerprint`; after explicit review the client
copies it into `settings.material_fingerprints` and recalculates. Recalculation
alone retains the previously reviewed fingerprint and the finding.
Invalid stock dimensions or non-finite calculations are rejected. This route
is internal to the desktop UI; the supported external
calculation and Solver contracts are unchanged.

`POST /stock-solutions/migrate-settings` accepts a persisted attachment in
`settings` and returns current settings. It is used once for a saved desktop
snapshot, under the same session/origin checks. Legacy mineralized preparation
water returns `400` rather than being replaced silently; normal planning rejects
legacy attachment fields with `422`.

### Nutrient bounds for `POST /solve`

The optional `nutrient_bounds_mg_per_l` object accepts elemental concentration
limits per nutrient. For example,
`{"K":{"minimum":95,"maximum":105},"B":{"maximum":0.05}}`.
Either side can be omitted. An explicit zero target still applies its existing
numerical zero limit. Nutrients without explicit bounds retain the existing
target tolerance. The bounds are retained in the solver history setup.

`nutrient_diagnostics.feasibility.constraint_checks` gives the assessed limits,
reconstructed final concentration and status for each applicable nutrient.
The feasibility check assesses whether the allowed doses could satisfy the limits.
The application status independently checks the candidate actually returned
using its emitted doses and analyzed water. All five solver configurations
respect declared limits in dose selection. The independent feasibility and
cost certificate requires both the declared limits and the target tolerance.
When declared constraints are mathematically incompatible, a diagnostic-only
fit minimizes normalized bound violations and then relative target error.
Physical dose and stock caps are never relaxed.

The legacy `advisory_nutrient_bounds` input is retained for reading historical
setups but does not affect the fit or authorize any delivery. The response
`manual_nutrient_limits.can_export_with_warning` describes eligibility, not
approval. The UI requires a deliberate per-result choice to copy an unverified
manual dose report. Quantitative water evidence and the existing delivery
checks must pass except for nutrient-only deviations. Automatic application,
recipe approval and stock preparation remain blocked. Diagnostics include the
original declared bounds, actual concentration, and signed target deviations.

### Fertilizer cost and measured RO blend

`POST /solve` accepts optional `fertilizer_prices_per_kg`. Supply a price for
each allowed fertilizer in the same currency. The solver minimizes fertilizer
cost within the existing nutrient and dose constraints, then rechecks the
emitted doses. Liquid doses are converted from milliliters to mass using the
declared product density. See `nutrient_diagnostics.economics` for the outcome,
batch cost and cost per cubic meter (`cost_per_m3`). Relative Minimax retains
all nutrient-priority optima within its existing numerical tolerances before
minimizing price and then product mass. A fixed-only recipe reports
`no_variable_doses`; an infeasible constraint draft is not economically
certified. The economic status does not authorize delivery.

`POST /solve/recommend` also accepts a price catalogue. Include a price for
every eligible fertilizer, including products with a positive fixed dose. An
explicit zero fixed dose excludes the product from the candidate pool. Each evaluated alternative
uses its own subset of those prices. Recommendations rank delivery readiness,
constraint violations and nutrient error ahead of price. The response reports
the evaluated dose cost for the winner and each alternative.

`fertilizer_stock_kg` supplies optional batch-wide product stock in kilograms.
A missing product has no declared stock cap. Zero prevents automatic allocation
and removes the product from bank-assisted candidates. A fixed dose above
declared stock is rejected. Liquid caps are converted to milliliters using the
product density before solving.

`POST /calculate`, saved water profiles and the recipe passed to
`POST /stock-solutions/plan` accept `ro_mg_per_l` alongside their existing well
analysis and `osmosis_percent`. For `POST /solve`, include `ro_mg_per_l` inside
`water_profile` next to `mg_per_l`. The fraction is by volume. Omit the RO
analysis to use the legacy ion-free assumption. With an explicit RO analysis,
an unreported or unquantified analyte stays unknown whenever that source
contributes to the blend. Both analyses use the existing analytical keys and
units. The blend report exposes source evidence, proportions and available
hardness, SAR, carbonate alkalinity and RSC. EC is calculated from the mixed
ion inventory. No blend pH is inferred. Measured carbonate and bicarbonate
are independent ions, including when no RO analysis is supplied. Enter only
one alkalinity proxy (KH or CaCO3), or measured carbonate/bicarbonate, per
source; combining numerical proxies and ionic measurements is rejected to
avoid double counting. A proxy is carried as bicarbonate-equivalent charge,
not a verified bicarbonate measurement. The blend report identifies
`alkalinity_basis` and leaves incomplete carbonate alkalinity unverified.

### Final solution chemistry

Optional `solution_chemistry` is accepted by `POST /calculate`,
`POST /solve` and the recipe of `POST /stock-solutions/plan`. Specify
`temperature_c` (5–45 °C temperature-dependent screening estimate; 25 °C preserves the original reaction set),
`solvent_kg_per_l` (mass of water per litre of final solution), and
`inorganic_carbon_mmol_per_l` of the final solution. Supply
`measured_final_ph` to evaluate saturation at a measured batch pH.
Without it the model solves charge balance with closed carbon. That
calculation assumes zero residual charge unless
`residual_charge_eq_per_kg_water` is explicitly provided.

The report covers aqueous speciation and the saturation indices of calcite,
gypsum and brushite. It records the water basis and model limits. Missing
analysis, unresolved iron/ligands, unsupported inventory and out-of-domain
conditions return a report status instead of an inferred pH. Inorganic
carbon must be supplied separately from the source-water bicarbonate.
A positive saturation index is a screen for precipitation risk, not a
prediction of amount or timing. Chemical screening does not alter
nutrient acceptance status. No pH correction dose is calculated.

### Balanced nutrient fitting

Set `solver_config.balanced_nutrients` to `true` on `POST /solve` to
minimize the sum of absolute relative nutrient deviations. Positive nitrogen
form targets are fitted independently when provided; total nitrogen remains
in acceptance checks. Sulfur is included. The fit retains fixed doses and
maximum product doses. Explicit nutrient bounds and declared zero targets
constrain the fit. The emitted doses go through independent acceptance.
See `nutrient_diagnostics.balanced_nutrients` for the fitting outcome.
The existing default solver behavior remains available.

When ammonium falls short, balanced fitting reports a non-binding `ammonium_source_options` list. It screens unused bank entries against water, fixed additions, product dose limits and declared nutrient ceilings without changing the allowed fertilizers. The reported fraction describes a single source's screened upper contribution relative to the ammonium target, not a recommended dose.

### Fertilizer selection before solving

Send the same request as `POST /solve` to `POST /solve/fertilizer-screen` to
screen ammonium sources without optimizing doses. The estimated upper bound
adds individual source bounds under the declared limits or nutrient targets,
with quantified water and fixed additions included. It can overestimate
joint supply. Unquantified water contributions are not included. A shortfall
describes this screen and is not a claim that an arbitrary broader fertilizer
pool is infeasible. Candidate products are independent screening options.
The service does not add products to the allowed pool. Balanced solve also
returns the preflight outcome under `nutrient_diagnostics.balanced_nutrients.fertilizer_screen`.

### Evaluated ammonium alternatives

Set `evaluate_remedies: true` in `POST /solve` to re-run up to 12 single
catalogue additions from the existing ammonium screen, without changing
water, targets, fixed doses, nutrient bounds or solver configuration.
The original result remains the primary response. Trial-only data under
`nutrient_diagnostics.evaluated_remedies` compares known concentrations,
absolute error reduction (negative means worse), and resolved, remaining and
introduced constraints. A known-contribution-only comparison is conditional,
not a measured final concentration. Missing price for an added product
prevents an economic trial; no price is invented. Candidates are not applied
or stored in solver history. To adopt a candidate, explicitly select that
product in the normal fertilizer list and solve again; normal acceptance
and application gates still apply. This is a bounded search, not a global
optimality or physical compatibility guarantee.

### Direct delivery and concentrate tanks

In `POST /stock-solutions/plan` set `settings.mode` to `direct`, `ab`
(tanks A and B), or `multi` (2–12 configured tanks A–L).
An omitted mode retains the legacy A–C contract. Set the final output flow
with `settings.final_flow_l_per_h`; each tank's `factor` gives the required
injector flow. Optional `injection_flow_l_per_h` is checked against that
required value. API requests that omit the policy retain the legacy default `temperature_policy: fixed_25`:
all tank, carrier and final chemistry/solubility calculations use 25 °C as an
assumed preparation reference, not an observation. Delivery metadata includes
that reference and the UI/clipboard warns about temperature during preparation.
Old temperature measurements remain in saved settings; a pH measured away
from 25 °C or without a recorded measurement temperature is not reused for the
25 °C chemistry screen. The UI accepts current liquid temperature independently
of pH even under fixed-reference planning; editing pH or acid settings never
sets a measurement temperature automatically. New UI plans select the variable liquid-temperature policy by default. Saved plans retain their previous policy and the temperature selector can switch policies. API callers can select
`temperature_policy: research_range`. Each tank can then carry `temperature_c` (current liquid temperature),
`temperature_min_c` and `temperature_max_c`. Supplied values must be ordered.
Optional `carrier_temperature` and `final_temperature` objects use the same
three keys; they record liquid temperatures, not ambient weather or a thermal
prediction. Existing single-temperature settings remain valid. For tanks with
a bound, `solubility.temperature_range` screens supplied points and all reference
knots between both bounds, reports the worst checked reference and explicitly
marks incomplete coverage. A sampled exceedance adds a review finding to the screen and exported instructions. It does not block dose reconstruction or copying. Delivery and material errors still block export. This does
not certify concentrated solutions or infer local hydraulic mixing. The
15–40 °C range applies only to research-range plans; explicit fixed-reference plans use 25 °C.
`delivery` reports final flow, batch duration and separate carrier, stock and
direct-liquid volumes. Without any flow input, each active tank reports
`capacity_final_m3` (planned full-stock yield), `dose_l_per_final_m3`, and,
for a complete recipe, `dose_l_per_carrier_m3`. The latter divides the final
volume-based dose by the carrier-water fraction, including all stock and direct
liquid displacements. `delivery.preparation` reports batch volume, carrier and
stock per final cubic metre, and limiting stock yield. The reported yield is
based on planned finished stock volumes, not a sensor-measured inventory.
New explicit A/B or multi settings without a tank definition default to 1000 L
per tank; existing explicit volumes and legacy defaults are preserved.
A tank may declare `role` (fertilizer, micronutrient, acid, organic, other, inactive).
Automatic allocation uses only ordinary fertilizer tanks without prepared stock;
micronutrient tanks require explicit assignment, acid/organic/other dedicated
roles allow one explicitly selected catalogue product, and inactive
channels cannot receive assignments. Role is an operator declaration, not a
chemical identity or compatibility check. Optional `prepared` contains
`available_liters` (withdrawable volume), optional `actual_liters` (measured or
declared liquid inventory), and `amounts_per_l` keyed by material (g/L for solids,
mL/L for liquids). Known actual volume must not exceed nominal tank volume, and
withdrawable volume must not exceed known actual volume. An unused prepared tank
retains its inventory and material fingerprints without participating in dosing. The existing planner derives one effective dilution factor
from the recipe and all declared concentrations; incompatible proportions are
rejected, not silently corrected. Actual available stock limits yield; saved
concentrations and the input factor remain unchanged. Prepared stock requires
explicit replacement, not automatic dilution or reassignment previews.
An optional request-only `injection` object accepts `flow_basis` (carrier or
final) and `flow_l_per_h`. It returns an independent `injection_plan` draft
without changing the original preparation or recipe. Direct transfer requires
finished-solution flow and does not infer a second dilution. For stock injection,
carrier flow is converted using the existing full volume balance. Optional
`pumps` maps active channel IDs to declared min/max flow, calibrated and operating
pressure (bar), and available liters. For a prepared tank, its declared stock
inventory is the source of truth for injection availability and remaining runtime;
a conflicting duplicate pump inventory is rejected. Each channel reports resolved
`available_liters` and `available_runtime_h`, even without pump calibration when
stock inventory is known. Mismatches and missing equipment evidence are review
findings; no pump curve or live hardware command is inferred. Optional
`simultaneous_max_flow_l_per_h` is the declared combined pump throughput;
without it, multi-channel simultaneous capacity remains unverified. The common
final-flow range intersects all calibrated channel limits and the shared limit,
without extrapolating across pressure. `controller_draft` contains explicit
channel targets and preparation data, with canonical SHA-256 fingerprints of
preparation and draft. Schema version 1 is a non-executable exchange draft:
`hardware_command=false`, `authorization=not_authorized`, operator review
required. It is not a PLC protocol or a hardware approval. Optional `equipment_profile` binds a declared
brand-neutral profile and its fingerprint to the draft. Profile pump calibration must match any
entered operating point; current pressure and inventory remain explicit. A declared profile
shared limit is used automatically, and conflicting manual limits are rejected.
POST `/stock-solutions/equipment-profile/validate` accepts a version-1 profile with ID, revision,
name, transport, optional pump and flowmeter calibrations and shared capacity. POST
`/stock-solutions/flowmeter/convert` accepts profile, channel, raw sample and optional pulse_count;
returns calibrated m³/h and counter m³ without extrapolation, no live measurement or counter-reset
inference. Transport is a declaration only; no register or hardware command is inferred.
The optional `session_preview` on POST `/stock-solutions/plan` is mutually exclusive with manual
`injection`. It accepts a session ID, evaluated time, declared maximum sample age and minimum
main flow, tolerance, communication flag, prior stop latch, profile and fingerprint, explicit main
flow basis, pump operating points and per-meter observations. Samples carry their raw unit,
quality, timestamp and optional epoch-tagged pulse counter. Session volume is calculated only
from a consistent baseline, previous checkpoint and current counter; discontinuities are not
silently repaired. `session_material_amounts` reports calculated product g or mL only when a
prepared concentration, unchanged material identity and valid counter volume are available;
it does not measure dissolved ions or decrement stock inventory. Valid observations reuse the
existing volumetric injection planner and compare
actual and target channel flow. A fault, invalid/stale sample, profile mismatch, low main flow or
prior stop latch suppresses new targets; a capacity review is reported as a stop requirement.
This is a non-executable diagnostic preview, not telemetry ingestion, persisted session history,
trusted PLC state, safety-rated logic, automatic restart or physical validation.
An optional BLE binding on a `ble_gateway` profile declares device ID, canonical service/characteristic
UUIDs and maximum sample age. The read-only AGRINEST JSON gateway frame v1 includes `schema_version`,
`device_id`, `boot_id`, `sequence`, `profile_fingerprint` and `samples` in the same observation schema.
POST `/stock-solutions/gateway/review` takes `profile`, `evaluated_at_s`, `frame` and optional `previous`
checkpoint (boot ID, sequence, fingerprint). It rejects mismatched profile/device/meter mapping, stale
or faulty readings, sequence replay and boot changes; it returns a checkpoint only on acceptance.
The session preview may instead receive `gateway_frame` and `gateway_previous`, never both a frame
and manual samples. It uses the same review and same injection planner. This is a declared AGRINEST
exchange format, not a claim that a commercial device implements it. Device authentication is not
verified by matching identifiers; no command is emitted and reconnection cannot authorize restart.

For an authenticated read in a compatible browser or native Android/iOS shell, provision the gateway's P-256
public key out of band in `ble_binding.public_key_hex` (uncompressed SEC1 point:
04 followed by 64 bytes, lowercase hexadecimal) and declare the ordered,
distinct `frame_characteristic_uuids` (1–32, none equal to `characteristic_uuid`).
Both fields must be present together. They participate in the equipment fingerprint.
The read-only GATT transport v2 uses the configured primary characteristic as a
UTF-8 manifest with `schema_version: 2`, `length` (1–16384 bytes), `chunk_count`
and `signature` (64-byte raw ECDSA r||s, lowercase hex). The first chunk_count
declared characteristics contain ordered raw fragments, each 1–512 bytes.
The gateway must sign the exact concatenated UTF-8 bytes of the frame-v1 JSON
with ECDSA P-256/SHA-256 and maintain a consistent snapshot during the read.
The client verifies the signature before parsing the payload, checks the exact
length and submits the frame to the shared core acceptance API. A browser uses Web
Crypto; the native Android shell uses the Android GATT API and JCA, and iOS uses
Core Bluetooth and CryptoKit. Both native shells explicitly select a device
advertising the configured service, read only the declared manifest and chunks,
disconnect, and reject malformed frames, cancellation, radio errors and timeouts.
For signed bindings the API requires `proof` containing the exact `payload_hex`
and `signature_hex`. The shared Python core independently verifies ECDSA with
cryptography and checks that the signed JSON matches the supplied frame; duplicate
JSON keys, missing evidence and invalid signatures are rejected. The session
preview and trace use `gateway_proof` with the same verification. A valid signature
proves possession of the declared key, not sensor accuracy, independent freshness,
physical device authorization or a trusted live measurement. No private key,
hardware command, automatic reconnect or automatic restart is stored or enabled.
The post-selection GATT transaction has a 15-second deadline. Unsigned legacy
frames remain diagnostic API inputs only, not authenticated UI reads.
Browser UI reads also require a working Web Locks API and persistent local
storage. The checkpoint read/review/write is serialized per equipment fingerprint
across same-origin windows. Native shells instead use an atomic compare-and-set
checkpoint outside WebView storage (Android private preferences, iOS application
support file); a conflicting transaction is rejected. Corrupt or unwritable
storage, mismatched review checkpoints and obsolete profile selections cannot
report a successful read. A timeout after an atomic update has started may retain
the advanced checkpoint conservatively, without reporting a successful read.
Actual authenticated UI reads use POST `/stock-solutions/gateway/accept` with
`profile`, `frame`, mandatory `proof` and an optional previous client checkpoint.
Unlike diagnostic review, acceptance uses the runtime clock and its own stored
continuity in the existing user directory. The supplied checkpoint can only
add continuity constraints; it cannot erase the stored checkpoint. The core
atomically retains the latest 64 accepted signed records per profile fingerprint
and up to 4096 retired boot IDs; it refuses further boot recovery at that limit.
A rejected, stale, repeated or corrupt-storage read cannot update that history.
The authenticated UI then commits its existing browser/native checkpoint.
For a verified newer frame with a changed boot, rejection can identify
`recovery_from_boot_id`. An explicit subsequent read may supply the corresponding
`recover_from_boot_id`; all meter timestamps must advance, the previous boot is
retired and automatic restart and hardware command remain forbidden. Legacy
checkpoints without full timestamps cannot authorize boot recovery.
Clearing just localStorage does not clear the core history. Clearing all site data,
removing the app, restoring an old installation or resetting the OS can still
remove or roll back history; these stores are not hardware-backed freshness
evidence. The core history is local to this installation, not synchronized across
devices. A failed client commit after a successful core write conservatively
consumes the frame. Use a newer signed frame, never reset history to retry.
Optional `modbus_read` declares unit ID and meter register mapping (zero-based address,
function 3/4, explicit signedness/width, scale/offset). POST `/stock-solutions/modbus/read-preview`
constructs a read request and optionally verifies a supplied TCP/RTU response frame, including
transaction/header or CRC, unit/function and length. No network connection or write is performed.
Optional `pump_curves` declares strictly increasing flow/setpoint points at the matching
calibrated pressure. `session_preview.mode_settings` selects proportional, fixed_session,
target_ec or hybrid diagnostics. Fixed sessions compare actual cumulative volumes against the
original recipe. EC is compared at 25 C against the existing core estimate or explicit target;
no automatic nutrient or pH correction is authorized. Optional pressure and level limits require
fresh readings; curve setpoints are non-executable and not PLC commands.
The optional `session_trace` (exclusive of `injection` and `session_preview`) accepts `initial`
(the existing session preview request), `max_step_gap_s`, `acknowledgement_timeout_s`, and up to
100 `steps` with observations, time, communication, optional simulated emergency stop, process
readings and simulated acknowledgement. The trace holds profile, recipe, session ID, counter
baseline, mode and limits constant. It advances valid checkpoints internally, latches faults,
checks watchdog gaps and exact numbered proposal acknowledgements, and never resets on recovery.
Observation source cannot change mid-trace; timestamps cannot regress or carry changed values
at the same timestamp.
All proposal values and acknowledgements are simulation artifacts; there is no device command,
persistent PLC state, verified local authorization, safety certification or automatic restart.
Separate material
additions remain outside stock pump targets. Final concentrations are reconstructed from delivered
stock amounts. Concentrate preparation water uses the existing ion-free
assumption, while carrier water can use measured well and RO data.

Each solid ingredient assigned to stock has a single-product `solubility`
report. It uses a matching bank assay and a temperature within the
documented FlahaX or manufacturer reference data. Altered assays, unavailable grades or missing
temperatures remain unassessed. The result neither extrapolates a solubility
limit nor certifies mixtures. `concentration_per_l`, `concentration_unit`,
`reference_occupancy_percent`, `reference_headroom_g_per_l`, `reference_product`,
`reference_grade`, `source`, `basis`, `reference_notes` and `reason` describe the
screen; missing values are null or absent, not zero. Manufacturer mass-per-water
values use the documented density convention, not a measured saturation limit.
A result above the conservative reference or an
inconsistent injector flow disables export of the plan.

Set `solution_chemistry.allocate_solids` to true to additionally compute
equilibrium solid allocation for calcite, gypsum and brushite by default. Set
`phase_scope: all_supported` to simultaneously allocate every applicable phase
with a temperature-supported constant (the FlahaX full-phase calculation).
`all_phase_saturation_indices` and `phase_coverage` list actual checked,
missing and inapplicable phases, independent of the allocation choice.
All positive allocated solids are identified as theoretical risk; this is
not a kinetic prediction. Both allocation modes operate under the same
5–45 °C screening domain and the unchanged Davies ionic-strength limit of
0.1 mol/kg water. The original 25 °C results are retained. The off-reference
model uses MINTEQ reaction enthalpies transformed to the pinned master basis
and the constant-enthalpy Van’t Hoff expression, plus a temperature-scaled
Davies coefficient. Missing active aqueous reaction data prevents screening;
missing applicable phase data and database zero enthalpies are reported as
limitations. Independent off-reference validation remains pending. The
original saturation screen remains in the response.
The `solid_equilibrium` result reports amounts per kg of solvent water,
remaining dissolved analytical components and component balance residuals.
At measured pH the second result is conditional on holding that pH fixed.
This option does not model kinetics or validate concentrated stocks.

### Recipe-linked precipitation assessment

The stock plan now includes `precipitation_chemistry.recipe_linked`: actual
carrier, individual populated tanks, and fully mixed final inventory from the
existing nutrient calculator. `chemistry_evidence` is optional on each tank,
`carrier_temperature` and `final_temperature`: supply solvent water kg/L of
solution, total inorganic carbon mmol/L, measured current pH and/or explicit
residual charge eq/kg water, and optionally `allocate_solids` and `phase_scope`
(`selected` or `all_supported`). Explicit local points accept the same scope. pH measured
at the current temperature is never copied to another temperature. For a
bounded temperature range the report samples the supplied temperatures and
5 °C grid points from 5 to 45 °C; worst reported SI is a sampled maximum, not
proof of the continuous maximum. If all stock/carrier solvent and carbon
inventories are supplied, derive the ideal completely mixed final solvent
and carbon from delivered volumes, retaining and flagging differences from
explicit final measurements. Separate additions or incomplete deliveries
prevent that derivation. Known nutrient balance residuals do not certify
unknown water ions. The result does not infer local pipe mixing, residence
time, kinetics or concentrated-stock validity. Explicit local scenarios
remain available in `chemistry_points`. No screen constitutes approval.

### Measured carrier-water chemistry (25 C)

In the fixed-25 plan, carrier chemistry evidence accepts measured pH and
optional `alkalinity_mg_l_as_caco3` (titrated alkalinity of the prepared
carrier). Otherwise use the source's CaCO3/KH or both quantified HCO3 and CO3
(carbonate alkalinity). Carbon and charge residual are inferred with the
FlahaX proton accounting; original ions are never adjusted. Missing analytes
remain explicitly unknown. The ordinary dilute calculation may estimate 1 kg
solvent/L, labeled as an approximation. The final provisional closed-carbon
estimate carries source carbon and residual through the actual carrier volume,
assuming ion-free stock water and no undeclared carbon from fertilizer; liquid
additions and known fertilizer carbon disable that shortcut. Positive water
iron without identity and unqualified alkalinity species remain unsupported.
No result is a physical approval; concentrated stocks still need evidence.

### Material identity quality

`GET /fertilizers/chemistry-identities` exposes all 35 FlahaX reference identities. Fertilizer records carry `material_quality` and optional `chemistry_identity` (either `identity_id` or charge-balanced `ion_forms`, plus nonempty `source`). The actual assay is retained; theoretical and stoichiometric differences, missing/foreign fields and stale fingerprints are reported. Unknown trace forms, conflicting/incomplete identities and unresolved ligand inventories prevent unsupported equilibrium screening, not nutrient accounting. Unknown macro identities can be screened provisionally from stated forms. No trace valence, ligand or missing counterion is fabricated. Stock and solver diagnostics expose the audit. Off-proportion declared labels require reconciliation; no automatic correction is claimed.

### Solver history version review

When history is enabled, a successful solve includes the recorded entry ID and
fingerprint in `nutrient_diagnostics.recorded_version`. History detail retains
the exact setup, water, input fertilizer assays, molar masses and emitted doses.
Compare two retained snapshots with
`GET /solver-history/{entry_id}/compare/{other_id}`.
`POST /solver-history/{entry_id}/accept` requires the stored fingerprint and a
review reason. It pins the entry and records the acknowledgment without changing
nutrient acceptance or the doses. Older records remain readable.

`nutrient_diagnostics.nutrient_ratios` reports target and verified final
mass ratios for nitrate-N/ammonium-N, K/Ca, Ca/Mg, total N/K, K/Mg,
total N/S and total N/P, matching the seven ratio categories of the read-only
NPKTools reference. Unquantified concentrations and zero denominators produce
null; ratios are descriptive, not new constraints or uptake predictions.

### Independent analytical contribution balance

Calculation responses (including stock-plan final solutions) expose
`contribution_balance`; solve responses expose it inside `nutrient_diagnostics`.
It separates well and RO contributions by volume fraction, with elemental
mg/L on the final analytical inventory basis, before reactions. Each source
retains its own evidence status and distinguishes known contributions from
verified concentrations. Unused sources contribute zero; assumed pure RO
is explicitly labeled. Per-element residuals compare independently summed
water and product contributions with the aggregate water, fertilizer and final
inventories (absolute and relative numerical tolerance 1e-9). Nitrogen forms
and total are reported separately, not summed together. A balanced provisional
inventory is not proof of complete water measurements or physical stability.

Each water source includes `input_evidence` (original normalized input and
evidence status, including explicit zero, Trace, detection limit, unknown)
and `known_contribution_mg` (known elemental concentration × final liters).
The blend fraction alone is not physical carrier-water volume in stock delivery.
`material_sources` reconstructs each emitted product from its bank assay,
weight factor and volume, with dose units (g for solid, mL for liquid), nominal
product mass in g, and contributions in mg/L and mg.

Optional `ph_adjuster_names` on calculate, solve, stock-plan recipe, and saved
recipe declares which existing doses serve as pH adjusters. Solve requires
named adjusters to have fixed doses and be allowed products. This does not
choose acid or dose from a pH target. New solver-history snapshots retain the
declaration. `contribution_balance.elements` splits water, fertilizer and
pH-adjuster concentration and reports known total mass. Legacy fertilizer
totals and contributions include ALL dosed bank products, including adjusters;
do not add them again. Result details show the declared role separately.
Ordinary UI role entry and automatic pH selection, product assay/density
verification, reaction/speciation and recalculation after neutralization are
not part of this nominal pre-reaction inventory contract.

### Conditional inventory uncertainty

Saved calculator recipes may also carry `inventory_uncertainty`; saving validates
the same four error limits and reopening preserves them.

Optional `inventory_uncertainty` on calculate and solve accepts exactly
`solid_weighing_error_g`, `liquid_dosing_error_ml`, `volume_error_liters`,
and `water_relative_error` (fraction from 0 to 1). All are nonnegative
absolute error bounds except the relative water error. Product doses are
bounded independently at fixed declared assay. Final volume remains positive;
water concentration assumes unchanged source fractions. A numeric detection
limit may bound an individual water analyte; Trace without a numeric limit
and unreported analytes remain unbounded above. Results are analytical
intervals, not confidence intervals or acceptance of chemical stability.
Flow, assay, EC, pH and precipitation uncertainty are not assessed by this
contract. Solve returns the report in nutrient_diagnostics, without changing
the optimizer or its acceptance status.


### Commercial fertilizer documents

`material_quality.commercial_evidence` exposes product-specific manufacturer documents, original assay basis, converted elemental percentages, explicitly stated specification bounds (a missing endpoint remains null), hydration, and physical properties when documented. It lists exact assay matches but does not infer a lot or attach an ion identity by product name. An optional `chemistry_identity` declaration of `product_document_id` plus `source` selects an exact commercial document instead of `identity_id` or `ion_forms`; mismatch is unbound, and document-only selection does not qualify equilibrium species. The bank's SOP Bio sulfur is converted from declared SO3 to sulfate-equivalent using M(SO4)/M(SO3). Nutrient targets are unchanged. Bulk density is not solution density. Borax remains a theoretical identity reference, not a new unverified commercial bank entry.

### Independent stock delivery mass balance

All complete direct, A/B and multi-tank plans expose `delivery.mass_balance`
even when precipitation chemistry is disabled. The existing nutrient core
recalculates the known analytical inventory from original blended carrier
water, actual planned stock withdrawals (including accounted preparation acid)
and separate products. The report separates volume, product dose units (g/mL),
known element mass (mg) and concentration (mg/L), residuals and verified
concentrations; unknown water measurements remain null. Incomplete assignments
do not claim a balance. A numerical volume, product or element imbalance
rejects the plan. This is a planned additive-volume analytical balance before
reactions, not a measurement of precipitation, stock availability or hardware
delivery.

### Stock solubility evidence

Legacy stock migration checks the actual active well/RO analyses before discarding preparation-water evidence. Explicit nonzero, unknown, trace or below-detection-limit values prevent silent migration to an ion-free assumption. Unused sources are not counted. The fixed-25 °C preparation policy does not reinterpret measured pH at a different or unspecified measurement temperature; the original observation remains in `manual_ph`. Complete-mix chemistry requires unique streams, positive finite solvent and volume inputs and a closed additive-volume balance before deriving solvent/carbon concentrations.

Each `/fertilizers` record exposes `solubility_evidence`, including a reason when unresolved. Stock tank settings optionally accept `preparation_water_mass_kg` and `preparation_water_liters`: measured water before adding salts, not finished stock volume. Water-based limits are normalized using that water quantity and finished stock volume; missing quantities remain unassessed. If both preparation-water quantities are entered, the input mass/volume ratio must lie within a broad 0.95–1.05 kg/L input consistency band for the existing mineral-free stock-water assumption. Pure water at 15–40 °C is approximately 0.9922–0.9991 kg/L ([OpenStax Chemistry 2e, Appendix E](https://openstax.org/books/chemistry-2e/pages/e-water-properties)); the broader band is a software input-error guard, not a physical density model. The actual entered values remain independent; no missing quantity is derived. Valid paired values return `preparation_water_density_kg_per_l` for display. A selected matching commercial document is required for grade-specific references. Single temperature values are never extrapolated. Comparison data from NPKTools remain in their original water basis. For ten anhydrous CRC reference salts, the original saturated-solution mass percentages are retained: with preparation-water mass, the limit is 1000 × mass_percent / (100 − mass_percent) × kg_water_per_l_finished_stock. Otherwise the historical conservative density-one screen remains explicitly identified by `reference_limit_kind` and `density_assumed_g_per_ml`; it is not a measured saturation boundary. The historical screen reports missing inputs in `historical_reference_requirements` and identifies the assumption in `qualification.unverified`; it never becomes a qualified reference because a historical number is displayed. The tank UI and clipboard explicitly warn that assumed density does not confirm solubility. No single-product screen approves a mixture. The `reference_applicable` flag indicates that identity and any required grade document allow use of the reference (not that a numeric limit exists). Inapplicable records retain diagnostic source attribution, but do not expose numerical points, independent comparison values or conversion evidence as applicable to the current product. A composition-only match remains analogue evidence and does not inherit independent grade-specific comparison values. When multiple matching compositions have different source provenance, grade, basis, curve or qualification, the result is `ambiguous_composition_reference`, without numeric limits; equal numerical points alone are not sufficient to choose a reference. The packaged reference bank rejects duplicate JSON keys, malformed points, invalid source/measurement bases, missing provenance, invalid composition signatures and invalid hydrate/phase metadata before screening. Explicitly unresolved source values and aqueous records are retained without invented temperature points. The 18 solid records with unspecified volume denominator carry `basis_review` (source-specific finding and missing source inputs). Even measured tank water cannot resolve an undocumented source denominator. Missing source temperature is separately reported; raw unqualified values retain their source basis label. No alternate regional grade is substituted as an operational limit. NPK screens expose `npk_assay_comparison` with source/target percentages, differences only for jointly declared nutrients, and separate source-only/target-only fields. Five aqueous grades expose `aqueous_dose` nominal density, mass and volume fraction, not a measured density, solid saturation limit or dilution approval. An extended independently documented water-mass curve is selected whole if the original does not span the requested range and the extended curve does; curves are never spliced or extrapolated. The current-temperature screen uses the same selected curve as the requested stock temperature range, when a range is supplied. `qualified_coverage` distinguishes a fully qualified range from historical numeric coverage. A documented grade may also carry `stock_preparation_guidance`, a published preparation recommendation in grams per litre of water, without a documented test temperature. It is normalized only with actual preparation-water volume and reported as an advisory comparison, not a saturation limit, and never inherited by a composition-only match. Every packaged analogue-only record has a mandatory `analogue_review` with an enumerated chemical relationship and source-specific review. The screen and report expose that review only after identity checks. Same macro grade, metal/ligand or related formulation never establishes target-grade saturation; even when a comparison number can be normalized, it is the comparator's value, not executable target capacity.

The Solver fixed-dose table and calculator expose an explicit pH-adjuster role toggle. It does not choose acid or dose. A saved recipe and a Solver setup preserve the role; Solver setup accepts only names with a positive fixed dose. History restoration also preserves the separately supplied RO analysis.

`GET /fertilizers/families` lists chemical families and optional base template names. `GET /fertilizers` includes `family_id` (explicit user classification), `material_family` (effective classification) and `label_source`. `PUT /fertilizers` still saves the entire effective list, with optional `family_id`, `label_source` and `label_percent` for new uniquely named bag entries. `label_percent` is mutually exclusive with `comp` and inherited identity. Keys use existing assay forms in percent, plus elemental P/K/Ca/Mg/Na/S/Si, SO3 and optional N_total consistency check. A liquid entry requires density; omitted quantities are not verified zeros. Family classification does not bind solubility or chemical identity.

When the explicit Haifa MAP water-basis document is selected, preparation water mass is required; it cannot fall back to the historical density-one screen. Temperature-range screening uses the selected reference's knots. Ambiguous litre bases never generate numerical stock limits.

Chemical analogue references compare the same chemical formula with a documented pure salt or related grade. They return `analogue_limit_g_per_l` and `analogue_occupancy_percent` only, with `status: not_checked` and no actual-grade limit or mixture approval. A missing temperature or volume basis cannot be assumed.

The stock evidence catalogue includes all 79 shipped records, including qualitative and aqueous-solution cases. A renamed or custom material can compare against a unique reference by exact nonzero assay fractions, chemical family, unit and density/factor; the returned value remains an analogue, never an actual-grade limit. Conflicting comparison curves cannot be selected by name or arbitrary ordering. No finite solid saturation limit is assigned to aqueous acid/base preparations.

Hydrate equilibrium references may report anhydrous grams per 100 g total solvent water or molality per kg total solvent water. `hydrate_masses` provides anhydrous and crystal-water molar masses; the engine solves the water balance against actual initial water mass before converting to g/L finished tank. `reference_source_value` remains in the original basis. No extrapolation across hydrate phase transitions is performed. `measurement_uncertainty` is in the source basis; it is not a measured batch uncertainty.

All ordinary and label-derived fertilizer assays are checked on an elemental mass basis before API storage and scientific calculation. The sum of declared elemental nutrient masses cannot exceed the product mass; oxide-equivalent reporting fractions are converted before this check. A malformed or negative recognized nutrient cell in a CSV is rejected, not silently omitted. Existing impossible assays are flagged by material quality and blocked from calculator and optimizer use.

Recognized fertilizer assay cells are also checked for impossible elemental mass on CSV load and save, before persistence. Historical unmapped numeric columns remain available for migration, but are not accepted as nutrient inputs by the scientific core. Commercial document bounds retain missing sides and reject duplicate equivalent reporting bases (such as SO3 and SO4). Bulk density, insoluble-matter specifications and hydration designations are grade evidence, not batch measurements or liquid-density inputs.

Grade evidence may include explicitly declared primary raw materials, chelate ligands and counterion identity, and impurity limits with original measurement units. It is not a quantitative ingredient recipe or a measured counterion assay. A grade declaration never authorizes equilibrium species or a batch purity claim by itself.

The fertilizer catalogue response includes `chemical_catalogue_identity` (stable factory record ID, chemical family, neutral English/Persian labels derived from the actual assay, NPK and verified reference-formula match where available). It is metadata for the staged identifier migration, not a replacement for the existing request key yet. A neutral label is not physical or lot verification; unknown user records do not receive a factory ID.

The `material_quality.nominal_assay_valid` flag reports the same elemental-mass validation used for nominal calculation. It is independent of `physical_approval`, commercial-document selection and `blocks_equilibrium`. No laboratory certificate or brand is needed to calculate nutrition from a valid declared assay. The optional identity-source text can reference a chemical formula or standard data. Advanced chemistry retains its existing applicability and evidence requirements; unknown species or solubility basis do not invalidate ordinary nutrition calculation.


### Local industrial transport and bounded EC candidate

The existing session preview accepts an optional `mode_settings.ec_adjustment` policy for
target-EC or hybrid mode: explicitly calibrated EC sensitivity per multiplier, approved minimum
and maximum multipliers, maximum change per observation, mixing delay, previous multiplier and
last change time. All eligible fertilizer flows are scaled together and checked against inventory,
pump curves and shared capacity. This is a candidate only; it can change delivered concentrations,
not the saved nutrient targets. Acid/organic/other channels and direct transfer are excluded.
The preview remains non-executable. No automatic acid adjustment is added.

The local Python transport in `horticalc.industrial_modbus` supports TCP socket transactions
and RTU over a caller-provided timeout-bounded serial stream. The local
`horticalc.industrial_session.LocalInjectionSession` reads declared flowmeter registers,
reuses the existing proportional planner, verifies approved preparation/profile fingerprints
and can send setpoints through an explicitly configured PLC mailbox with local operator
approval. The mailbox requires a separate PLC implementation of permit, fault, sequence,
lease expiry, acknowledgement and readback. It is not a generic PLC register map.
No start command is sent; no retry or automatic rearm is performed. The PLC must
enforce all local interlocks independently. No HTTP write endpoint is provided.
Native serial opening, runtime integration and physical PLC acceptance remain outstanding.

The local session additionally accepts explicit `LiveInstrumentation` and a local JSONL journal path. Each configured flow/process sample must use an atomic PLC register block [quality=1, increasing sequence, value words], with explicitly declared header and value addresses. Counter blocks use [epoch, high word, low word]; discontinuity is rejected by the existing session planner. The local service reads EC (only documented 25 C compensated output), pH, pressure and level from mapped registers, never from caller-entered readings. With operator-approved dispatch, all measured flow channels require counters, pressure and level limits and measurements are required, and journal observations/acknowledgements are fsynced. The EC multiplier checkpoint advances only after a verified PLC acknowledgement; the mode and policy cannot change during a session. No HTTP write endpoint, PLC safety program, native serial driver or physical commissioning is claimed. Sequence rollover requires explicit new session and verification.

Live dispatch additionally checks that the actual transport unit matches the declared profile, freezes session settings, rejects overlapping measurement blocks, and requires explicit setpoint encoding units matching the pump curves. The common measured pump operating pressure must match the declared operating point; installations with separate pressure regimes are not yet supported. Remaining stock must cover the next command lease, and old measurements are rejected before dispatch. EC-adjusted flow comparisons use the corrected rather than nominal target. These checks complement, not replace, independent PLC protections.

### Local wired diagnostics

`POST /stock-solutions/modbus/connection-probe` accepts the same `ConnectionProbeConfig` as the industrial CLI. It requires the authenticated same-origin desktop session and loopback client. The explicit local TCP or RTU endpoint must match the saved profile's transport and unit. Only the declared FC03/04 registers are read; one concurrent probe is permitted. A successful response includes raw readings, calibrated flow and the profile fingerprint, with `sensor_quality_verified: false`, `hardware_command: false` and `authorization: not_authorized`. The browser/mobile WASM transport rejects this route rather than using a remote fallback. No actuator command or discovery is exposed.

A saved recipe's `water_profile` reference is accepted by the calculation API as well as the existing `water_profile_name`; conflicting or mixed water sources are rejected. The wired probe returns `bound_equipment` after a successful read; a changed endpoint creates a new revision and fingerprint. The read-only probe's `scan_timeout_s` is bounded (default 15 s, maximum 60 s). A plain register value has unknown sensor quality. A single installation-level OS lock excludes concurrent CLI sessions and API probes.

For saved recipes, explicit inline water takes precedence over the stored stock water snapshot; the snapshot takes precedence over a mutable named reference. Conflicting named and inline request sources are rejected. Saving explicit inline analysis updates an attached stock water snapshot. An explicit RO percentage overrides the named profile's percentage when no frozen analysis is present.

The signed BLE public key is rejected at profile validation unless its coordinates lie on P-256. Accepted gateway checkpoints include `sample_times` per declared meter. A subsequent frame must advance both sequence and every sample timestamp; legacy checkpoints without timestamps migrate on the next accepted frame. The post-GATT lock/review transaction has a separate 15-second deadline, and late responses cannot update the checkpoint. A verified local snapshot can be explicitly selected for the existing diagnostic session preview; the current evaluation time is used and missing safety inputs are not invented. The Python core independently verifies signed bytes; this is not live telemetry or authorization.


### C11 read-only observation evidence

The existing local PLC instrumentation accepts a declared `temperature` process
mapping in addition to pressure, level, EC and pH. Temperature is in °C;
quality/sequence and value must be read from the declared contiguous register
block. No sensor values may be invented. Session preview exposes
`mode_review.process_observations` even in proportional mode; missing, invalid,
or stale evidence has no usable value. A meter report includes sample time,
quality, raw unit, counter epoch/count, and `counter_volume_m3` only when its
counter continuity is established, distinct from `session_volume_m3` (delta
from the session baseline). The counter total is relative to the counter's
declared epoch, not a lifetime water total. These fields are diagnostic only
and do not change hardware authorization or control policy.


C11 optional timestamped PLC contract: set `timestamped: true` in
`LiveInstrumentation` only for a PLC explicitly configured for this layout.
The flow/process header contains quality, sequence, and four big-endian
16-bit words representing unsigned Unix milliseconds, then the existing
declared value register(s). Counter function 03 reads nine contiguous words:
quality, independent sequence, four timestamp words, a word with event in the
high two bits (0 normal, 1 reset, 2 overflow, 3 invalid) and epoch in the low
14 bits, then two big-endian count words. A reset/overflow never reconstructs
an assumed delta; discontinuous counters require review. An unexplained count
decrease is reported as ambiguous, not proof of wrap. Legacy layouts retain
host-read time explicitly marked `host_read` and lack independent counter
timestamp/quality. No device-specific addresses are assumed. Optional
per-channel meter identity, model, manufacturer and serial number are part of
the existing profile revision and fingerprint when declared.


A saved equipment revision may contain `live_instrumentation` (the same
PLC declaration used by the local observation session). POST
`/stock-solutions/modbus/monitor` accepts only `profile` and
`max_sample_age_s` (0–60 s, exclusive of zero), reads the bound endpoint
through the existing local transport lock, and returns calibrated
`meters`, `process_observations`, timestamps and read-only status. It needs
no fertilizer recipe, pump commands, or actuator mailbox. It is desktop
loopback only, not a public remote PLC endpoint. The installation stores its
latest observed sequence/time, counter baseline and previous valid count
under the profile fingerprint in the existing user directory. Counter reset
or overflow latches that counter's unavailable status for the saved
monitoring revision; no inferred delta and no implicit reset. Stored
unblocked counters must agree with their saved epoch, count, time and
sequence evidence before a new read. Contradictory baseline timestamps
cannot establish a volume delta. Legacy
host-read timestamps are explicitly distinguished from PLC timestamps.
Changing the profile revision creates a new monitoring scope, not an
assertion of uninterrupted cumulative volume.


C11 signed BLE process telemetry: an authenticated binding may declare
`process_sensors` from pressure, level, ec (outlet), ec_inlet, ph and temperature. The signed
frame's optional `process` map must match the declared names exactly.
All values must meet the same process unit, quality and freshness rules as
wired observations. The accepted checkpoint includes `process_times` when
declared; signed history and the client mirror enforce increasing times.
The diagnostic session uses those signed readings, never replacing them
with manually supplied values. Legacy flow-only binding fingerprints and
checkpoint shapes are unchanged. No automatic restart or command.


C11 follow-up: monitor results identify stable channel and declared meter
identity, with explicit flow/volume units. Once independent counter evidence
is observed, loss of that evidence or a changed counter at an unchanged
sequence cannot establish a valid delta. A signed gateway boot change is
a counter discontinuity, never a volume bridge. The structured equipment
editor exposes signed BLE binding and process sensor declarations. The
monitor clears values when they expire including request latency. These
are read-only observations; no actuator commands.


C13 diagnostic feedback exposes per-channel actual/target L/h, difference
and L per m³ of main flow; the recipe preparation fingerprint is retained
for a valid preview. Session volumes remain counter-derived. The trace
labels two consecutive newer samples within tolerance, not PLC stability.
EC is compared to the same recipe's 25 °C estimate even in proportional
mode when supplied. Bounded correction uses the EC sample time for the
mixing delay. On trace stop, correction candidates and feedback targets
are cleared. Actual PLC control remains disabled pending C12/C14 acceptance.


Before an EC adjustment candidate is evaluated, each measured channel
must agree with its recipe flow at the previous multiplier within the
session's declared flow tolerance. A delivery discrepancy is reported as
`ec_actual_flow_requires_review`, not as a reason to change nutrients.
A mixing hold is not permission to correct. All candidates remain
non-executable and the original recipe and per-channel limits are retained.


C13 proportional observation exports a non-executable `proportional_contract`
from the original stock planner: recipe/profile fingerprints, measured main
flow basis, calibrated common range, declared shared capacity, channel
ratios and current targets. It is not a PLC program or authorization.
The existing local session journal includes explicit session ID, timestamp,
recipe/profile fingerprints and a counter-derived volume record with
calculated product quantities distinguished from measurements. A stop
records the last previously verified observation time and does not imply
that a missing volume has been delivered.


C11 continuity follow-up: timestamped local session samples must be newer
than their previously recorded flow, process and counter timestamps, also
after reopening the journal. Independent counter evidence from a previous
fault/reset/overflow cannot be used to calculate a valid interval; signed
BLE intervals and wired baseline totals are labeled separately. A host-read
timestamp is not the time of physical sensor acquisition. Sequence rollover
without an explicit new verified scope still fails closed. No new hardware
command path.


C11 sequence wrap and fault isolation: the optional profile field
`live_instrumentation.sequence_wrap` defaults to false. Only a declared
timestamped PLC contract can accept exact 65535 to 0 with a strictly
newer acquisition time; other backwards transitions, missing time,
and unproven resets are rejected. This is a sequence rollover, never
a reconstruction of a volume counter overflow. The recipe-independent
wired monitor reports invalid individual sensor blocks without
suppressing independently valid observations. A failed counter conversion
does not invalidate a calibrated instantaneous flow. Signed BLE monitor
display freshness is calculated from usable observations only; rejected
counter evidence is marked partial and never contributes a volume.
An invalid counter at the previous signed frame's acceptance time cannot
be used as the next interval's baseline; other valid channels remain usable. No last-good value is
shown as current. A failed counter or flow block blocks the associated
cumulative delta for that monitoring scope. Transport faults and
deadline failures still stop the entire cycle. The session path remains
strict and observation-only.


C11 local session recovery validates the entire journal, not just its last
line: session/preparation/profile identity, declared maps, finite and
increasing timestamps, sequence transitions, stable counter baseline and
counter evidence against the saved report. New JSONL records have a
canonical SHA-256 digest chained to the previous record; existing records
are structurally reviewed. This detects accidental damage, not malicious
rewrites or rollback of the complete file. An incomplete line or terminal
record blocks resumption and is retained. Opening/reading failures in a
verified local scope are recorded as terminal `observation_interrupted`
events with the last verified observation time, never an inferred volume.
A journal I/O failure cannot be declared durably logged.


C11 signed fault isolation: only an explicit `monitor_diagnostic: true`
request may receive `diagnostic_monitor` when the signed identity and
frame continuity are valid but individual sensor evidence is rejected.
The frame remains rejected, checkpoint absent, no accepted samples,
and no volume delta. The UI stops polling and expires the diagnostic
snapshot. Invalid signature, binding or replay yields no diagnostic.
The next accepted monitor interval cannot bridge a recorded fault or
a skipped frame sequence. This does not change session acceptance.


C10/C11 dependency and BLE audit: the existing release-pinned
cryptography 47.0.0 is also installed by older HortiCalc API test
workflows. BLE uses platform APIs (Android BluetoothGatt/JCA,
iOS CoreBluetooth/CryptoKit, browser Web Bluetooth/Web Crypto),
not a newly introduced cross-platform radio library. The monitor
aborts an in-flight browser transaction and closes a late GATT
connection without reading it. Android permission-dialog pause
does not by itself cancel the permission request; explicit monitor
cancellation and destruction still invalidate it. The software
tests do not establish physical radio compatibility.

C12 software draft: the session review reports calibrated setpoint coverage, fixed-session remaining water and channel budgets, and corrected EC flow balance. The local observation runner checks the existing mailbox encoder and remaining inventory without sending any command. The existing transport transaction has a bounded acknowledgement/readback deadline. A successful review is not permission to actuate; C14 independent PLC safety and commissioning remain gates. Hybrid pH remains monitor-only pending the shared stage 8 contract.

C13 feedback can declare max_channel_skew_s; samples outside that coherence window block the session preview. The shared feedback history counts only newer main/channel observations of the same preparation and session, within the declared gap, and reports observation count and duration (not proof of physical loop stability). Counter timestamp is distinguished from flow timestamp. EC coverage review and candidate review are explicit; local journal includes the setpoint encoding/inventory review. No automatic hardware correction.

C14 software supervision: optional pH and temperature limits supplement pressure/level checks. A declared max_observation_gap_s bounds observation continuity, including after journal reopening; missed deadline latches the local observation session. Explicit interruption records the last verified observations and cannot resume that journal. Safety review distinguishes host stop request from unverified independent PLC stop, watchdog, E-stop, pressure/level and no-flow protection. These controls do not certify or implement the installation's independent safety circuitry. No live dispatch activation.

C12 second source pass: fixed-session candidates derive each remaining channel flow from measured remaining water and remaining measured dose; verify individual/shared calibrated capacities and remaining inventory. Direct transfer counters must agree. Local encoding review also rejects a lease that would exceed the remaining fixed water/dose budget. All modes expose effective (not merely nominal) flow targets and use them for feedback; clear targets on stop. Read-only EC observation mixing delay starts at the first observation, including restored history, rather than resetting every cycle. No applied correction is inferred from an observation.

Fixed-session previews list completed channels and retain zero flow for each exactly completed, stationary channel. Overdelivery or continued measured flow requires a stop. A calibrated stop command is never inferred. EC candidates include estimated ion and element concentrations, differences from the nominal recipe, and recalculated EC at the corrected total flow. Incomplete EC model coverage blocks correction. Trace acknowledgements must arrive within the proposal deadline. The stricter of the trace and session observation deadlines applies.

C12 session previews check all configured flowmeter channels and supplied samples outside the preparation for verified zero flow. An absent, stale, invalid or nonzero reading blocks the preview; ordinary recipe calculation is unaffected. Fixed-session budgets expose delivery_status for completed fertilizer delivery, exhausted water, overdelivery or missing counters. For target-EC and hybrid previews, ec_adjustment.nutrient_bounds_mg_per_l accepts the existing elemental minimum/maximum format. A declared limit requires known water evidence for that element and a corrected concentration inside the declared interval. Rejected corrections expose blocked_nutrients and emit no setpoints. Local mailbox dispatch requires the calibrated unit for every channel.

Injection session feedback records same-direction consecutive flow deviations and observed duration per channel. A change of direction or discontinuity starts a new series. Session volumes may include remaining inventory and shortfall in liters, calculated from declared opening stock and measured cumulative withdrawal. EC review distinguishes the error against the control target from the difference against the nominal recipe. Trace safety checks also latch if supplied process readings regress in time or change at the same timestamp.

C12 fixed-session residual capacity review may proceed when the nominal draft has only nominal flow-range/shared-flow findings. The draft remains review_required; fixed_session_budget.nominal_flow_review_only distinguishes it from the actual remaining-volume target. Residual channel and shared capacities must still pass, and all pressure, inventory, preparation and sensor gates remain mandatory. No hardware command.

C12 mailbox encoding rejects missing, nonnumeric or nonfinite setpoints before transport access. A simulated ACK received at the exact deadline is expired, matching the local dispatcher’s exclusive acknowledgement deadline. Software trace and local register review remain non-authorizing.

C12 EC trace proposals bind the candidate multiplier into their fingerprint. A matching simulated ACK alone advances the simulated multiplier checkpoint; mixing delay starts at receipt of that ACK. Caller observations cannot replace the initial checkpoint or policy. This is simulation, never an applied physical correction.

The declared maximum channel sample skew also applies to valid zero-flow observations of configured channels outside the preparation. A fresh but temporally incoherent idle reading cannot establish that the inactive channel is idle during the current observation cycle.

C13 per-channel deviation duration uses the smaller advancement of the channel and main-flow acquisition timestamps, even when the previous sample was acquired before its host evaluation. The aggregate within-tolerance duration is additionally bounded by the host evaluation interval. Both gaps must meet the configured continuity limit. A changed equipment fingerprint or flow basis breaks the feedback history. Processing latency is not measured stability. A recovered first within-tolerance observation does not establish stability and is not labeled a deviation.

C12 fixed-session residual review may also bypass a nominal-only no_common_calibrated_flow_range finding, but only the residual per-channel and shared limits establish an acceptable diagnostic candidate. Missing shared capacity remains a blocker. When a measured pressure is supplied, a stale or mismatched reading blocks calibrated setpoints and EC correction. No physical pressure validation is inferred from a missing reading. automatic_correction_allowed indicates a new bounded EC candidate, not a hold at the previous multiplier.

C13 CSV/session daily export requires a stable channel scope, finite nonnegative volume with calculated_from_counter status, nonfuture and increasing counter observation time for consecutive numeric values. For legacy counters without independent timestamps, use the flow observation time if available, then the historical evaluation time. Invalid journals produce no output, including the header. UTC dates remain explicit.

C12 mailbox setpoints must be a mapping; percentage encoding and rounded values cannot exceed 100 percent. When max_channel_skew_s is declared, supplied pressure and EC correction evidence must be temporally coherent with the active flow observations. No additional universal skew threshold is assumed; no physical dispatch is authorized.

Direct fixed-session transfer compares both cumulative finished-solution counters even when a channel has reached its target. Contradictory totals stop the preview and expose direct_counter_mismatch rather than reporting completed delivery, unless an overdelivery has priority. The final-flow basis remains mandatory.

Feedback volume records mark invalid communication/profile context explicitly. Trace continuity failures invalidate affected cumulative volume/product evidence rather than treating it as verified delivery. Local feedback continuity uses the smaller of the configured observation gap and sample-age limit. Independent valid counter evidence is preserved for ordinary stop conditions.

EC feedback exposes water_calculation_provisional from the existing core. Provisional water evidence prevents an EC adjustment candidate, but the diagnostic estimate remains visible. The adjustment budget requires cumulative carrier and each stock counter: delivered litres plus remaining nominal dose times the common candidate multiplier cannot exceed opening inventory or the maximum approved full-session dose. Missing counters or exhausted carrier prevent the candidate. The report includes each channel's projected total; this is a projection, not a measured future delivery.

Declared process interlocks must also meet the configured maximum observation skew against the flow observations. No universal equipment limits are inferred. Unexpected local session/output exceptions latch the host observation session. A terminal interruption records its actual wall time separately and flags a clock regression; its ordered journal timestamp is no earlier than the last verified observation. This is a terminal host record, not a physical stop confirmation.

A stopped preview has no active targets or comparisons; diagnostic_targets preserves the blocked draft for inspection. Declared cumulative opening inventory is checked against measured session volume in non-fixed modes, and an inactive channel cannot show cumulative delivery or invalid declared counter evidence. Independent counter timestamps participate in the configured channel skew. Local observation watchdog defaults to the explicitly configured maximum sample age when no separate gap is supplied. The complete read budget is checked before journal publication, and observation age is checked again before recording. No physical stop or dispatch is authorized.

### C16 dual EC diagnostic contract
`ec` continues to mean outlet EC; `ec_inlet` is a distinct PLC process mapping or signed gateway observation. Both use mS/cm compensated to 25 °C, with independent quality, sequence and sample time. `mode_settings.require_dual_ec` enables the new diagnostic interlock in all four modes; explicit inlet/outlet limits and sample skew are required. The local wired review also requires independently timestamped samples. `mode_review.dual_ec` exposes valid readings and a diagnostic-only difference if coherent; it is not nutrient concentration. Legacy previews remain valid without the flag. This is not a physical dispatch authorization or a complete PLC controller.

`mode_settings.industrial_review: true` selects the explicit C16 installation readiness review (the browser has a separate action). Both EC sensors, limits, sample skew, declared flowmeters, pumps, valid counters and the declared timestamped wired instrumentation or signed BLE gateway are checked in the core. It does not allow commands. The legacy diagnostic preview and ordinary preparation are independent. `mode_review.industrial_readiness` reports blocked or diagnostic_review_complete, never execution authorization.


**اصلاحیه مالک C16 — ماژول مشترک چهار سنسور و پیش‌بینی تزریق pH:** EC ورودی/خروجی و pH ورودی/خروجی هر یک نگاشت رجیستر، کیفیت، توالی و زمان مستقل دارند؛ هر چهار در بررسی آمادگی صنعتی لازم‌اند، هیچ فرمان واقعی صادر نشود. دو مسیر اسید و باز از کانال‌های مجزای A–L در پروفایل مشترک قابل رزرو با پمپ، منحنی و فلومتر/شمارنده مستقل؛ کانال رزرو شده در C16 نمی‌تواند تزریق غذایی فعال باشد و جریان یا حجم غیرصفر خارج از برنامه باعث توقف بررسی می‌شود. بدون فرض اینکه ۱۲ کانال کود به علاوه دو کانال اضافه وجود دارد؛ ظرفیت فعلی مجموع ۱۲ است، افزایش ظرفیت نیازمند طراحی و تایید جدا. نقشه الکترونیکی، انتخاب IC/برد و نگاشت واقعی سازنده هنوز تعیین نشده؛ کنترل محاسباتی/اجرایی pH مرحله ۸، هیچ مجوز فرمان اسید/باز. C16.1/3 توسعه کد شد، آزمون کامل باز. CI 47120060138 فقط در Ruff آزمون جدید متوقف شد؛ قالب‌بندی عین لاگ اصلاح شد. C1/C8 بدون تغییر.

`ph_inlet` adds the independently mapped upstream pH sensor; `ph` remains downstream. Industrial readiness requires both EC and both pH readings, not pH correction. Optional `ph_reagent_channels` maps acid/base to distinct calibrated A–L channels reserved for stage 8; no reagent command permission is returned. Existing 12-channel capacity includes the reserved channels.

`horticalc industrial report JOURNAL --process` extends the existing verified observation CSV with separate inlet/outlet EC and pH, timestamps and validity, estimated and target EC and candidate multiplier. Missing evidence is blank; `--daily` remains volume-only. A declared chemistry module and confirmed industrial contract do not prove physical commissioning or authorize PLC writes.


**اصلاحیه مالک C16 — نرم‌افزار مستقل از برند و سخت‌افزار انتخابی:** طراحی برد/IC، انتخاب مدل سخت‌افزار یا تهیه تجهیزات شرط پذیرش نرم‌افزاری نیست. کشاورز/نصاب مشخصات واقعی را دستی اعلام می‌کند؛ مدل/شماره سریال و سازنده پمپ و توان kW، ولتاژ/آمپر/dور/فرکانس در pump_nameplates مستقل از کالیبراسیون دبی و فشار ذخیره می‌شوند. ph_reagents برای کانال رزروشده اسید/باز: HNO3/H2SO4/H3PO4/C6H8O7 یا ماده دیگر نام‌دار، KOH/NaOH برای باز، درصد جرمی واقعی محصول، چگالی و دمای مرجع در صورت موجود بودن، موجودی و مرجع اعلامی. تبدیل درصد به کسر جرمی و در صورت چگالی به g/L؛ بدون مقدار فرضی و بدون تجویز دوز یا محاسبه pH هدف در C16. داده ناموجود مانع آماده‌سازی نسخه نیست و مجوز اسید/باز ایجاد نمی‌کند؛ تغییر پروفایل اثر انگشت قبلی را باطل می‌کند. کنترل pH، محاسبه دوز و سهم غذایی اسید در اولویت ۸. شواهد جدید: کدنویسی و آزمون‌های اعتبارسنجی اولیه، پذیرش باز. اصلاح دقیق Ruff چهار فایل مطابق لاگ CI 47122554958، بدون تضعیف آزمون. طراحی و انتخاب فیزیکی در اختیار مالک/نصاب؛ فرمان واقعی همچنان قفل. بازگشت git revert.

Optional stock settings `water_acid_advice` map active tank IDs (or `direct`) to chemical, concentration_wt_percent, density_g_ml, water_liters, alkalinity_meq_l and residual_meq_l. Results in delivery.manual_ph report estimated product mL for preparation and its estimated elemental mg/L in the finished batch. Estimates do not overwrite a fertilizer dose. The preparation volume guard includes other liquid recipe ingredients in direct as well as stock modes, uses the larger of declared total preparation water and its treated portion, and excludes a matching product only when it is already designated as a pH adjuster being replaced.

In session previews, optional mode_settings.channel_targets supplies every active concentrate channel. Proportional values are L/m³ carrier, fixed_session values are L per irrigation. A fixed final volume is conserved. mode_review.operator_targets reports the implied carrier volume, product delivery, elemental inventory and difference from recipe. Omitting the map preserves recipe-derived delivery.

For the entire irrigation, settings.irrigation_acid accepts chemical (HNO3, H2SO4 or H3PO4), actual concentration_wt_percent, density_g_ml and target_ph. Carrier pH and alkalinity use the existing carrier_temperature.chemistry_evidence and source-water analysis. The target refers to treated source water before fertilizers. delivery.irrigation_acid gives carrier and finished litres, total commercial-product litres, estimated element mg/L in the finished batch, or the reason the estimate is unavailable. At the operator's selection, a matched catalogue acid transfers its delivered mL as a fixed pH adjuster to the solver. Reapplying replaces that product dose. The fixed-dose solver includes the nutrient once. Explicit assay differences require a matching product before transfer.


Optional `settings.irrigation_acid.water_temperature_c` is the declared approximate liquid-water temperature for the closed source-water acid estimate. It uses the existing temperature-dependent equilibrium and water alkalinity balance (model domain 5–45 °C, partial reaction coverage, not a physically verified dose). Otherwise the declared carrier temperature or a disclosed 25 °C assumption is used. `model_temperature_c` and `temperature_assumed` distinguish the basis; out-of-domain values or an acid target above inlet pH return `unavailable`, without blocking the ordinary recipe. No automatic hardware command is authorized.


Optional `settings.acid_targets_mg_l` snapshots the declared elemental nutrient targets for the acid comparison. Candidates use a common treated-water basis and report water-plus-acid lower bounds, unavoidable excess and remaining need when evidence is complete. `water_budget` reports every declared target before adding the candidate acid, including excess from elements not supplied by that acid. Candidate status and preference screen the nutrients supplied by the candidate, not overall recipe feasibility; incomplete positive excess is a lower bound. No alternative commercial product volume, final fertilizer feasibility, or mixture compatibility is inferred; only the selected product has its declared assay and density. The comparison is included in the preparation report and clipboard.

If direct preparation declares both whole-irrigation acid and direct preparation-water acid, the report returns `overlapping_direct_treatment` and does not transfer either estimate; the ordinary recipe remains exportable. Explicitly confirming a matched acid plan replaces previous fixed pH-adjuster entries in the UI while retaining unrelated fertilizer overrides. A verified zero-demand plan clears previous acid doses without registering another product and retains manual treatment settings during the next solve. Unavailable or incomplete treatment evidence cannot authorize clearing those doses.

For the manual whole-irrigation estimate only, density may be omitted: the commercial product mass and nutrient contribution are estimated but product volume and solver transfer remain unavailable. If titrated alkalinity and inorganic carbon are absent, a single declared source with measured pH ≤ 8.1 and numeric bicarbonate but unreported carbonate can use a labelled bicarbonate-only approximation. This is a conservative approximation, not a measurement of total alkalinity, and not enabled in other chemistry paths. For mixed sources or higher pH, require full alkalinity evidence. Basis: USGS Alkalinity Calculator FAQ (https://or.water.usgs.gov/alk/faq.html) notes carbonate equivalence may be present above pH 8.1; UF/IFAS EP616 (https://ask.ifas.ufl.edu/publication/ep616) distinguishes bicarbonate and carbonate contributions.


`POST /fertilizers/acid-products` accepts `{"products": [{"chemical": "HNO3", "concentration_wt_percent": 31.25, "density_g_ml": 1.23}]}` following explicit confirmation. It reuses a matching declared assay or appends a manual-only nominal acid record with a user catalogue ID through the existing persistent fertilizer catalogue. It returns names in input order and catalogue count; repeated declarations do not add duplicates. Missing density is not accepted for liquid catalogue registration. The stock report includes `product_declaration`, and the UI uses returned names to replace fixed pH-adjuster doses in the existing solver. A declaration does not establish independent chemical identity or authorize hardware.


`POST /solve` may include `stock_settings` for a manual acid-adjusted solve. The existing solver result is followed by the same delivery inventory and nutrient-bound review used by `/solve/recommend`. `delivery_plan`, `delivery_checks` and, when relevant, `delivery_error` describe the result. The UI preserves the settings on an applicable recipe, does not auto-apply immediately after acid confirmation, and includes the delivery report when copying an exportable plan. A failed review remains a draft; ordinary solve requests are unchanged.


Manual treatment accounting distinguishes the whole estimated dose from the declared recipe amount. With a known density, the selected carrier acid estimate reserves its own additive liquid volume, retaining the actual current carrier volume separately from `estimated_treated_water_liters`. A confirmed separate pH-adjuster contribution allocated to stock preparation is inside that tank volume, not an additional delivery stream (`stock_water_treatment_ml`, `separate_delivery_ml`). `delivery.acid_accounting` records proposed versus recipe doses and unresolved placement. When an outstanding previous adjuster cannot be reconciled because demand is unavailable or the proposed product is not registered, its expected amount is null, not zero. The history entry records the reviewed delivery, input stock settings and delivered calculation; restoring a history setup also restores those settings, or clears them for old entries without settings. Invalid manual treatment leaves the ordinary recipe exportable; an acid-adjusted solve with unresolved reconciliation remains a draft. Acid neutralization, gas exchange and unknown stock-water ions limit final chemistry and EC interpretation; verify measured final EC and pH.

Manual irrigation acid accepts optional `water_temperature_source` (`approximate` or `measured`) only with `water_temperature_c`. The report records `temperature_source`: explicit estimate/measurement, inherited declared carrier temperature in research-range mode, or reference 25 °C when no manual temperature is available. The fixed-25 chemistry policy is not evidence of a measurement. A manually declared temperature takes precedence over that policy for acid advice. Model domain remains 5–45 °C; out-of-range advice is unavailable without blocking the recipe. No sensor is required and no chemistry equation changes.


Manual carrier acid screening includes citric acid (`C6H8O7`, declared anhydrous/monohydrate/solution form) using the existing citrate equilibrium, and `urea_sulfuric` using a product-specific dose to a matching source-water endpoint, declared urea N and S mass fractions and matching inlet pH/alkalinity/temperature/target. No acid capacity is inferred from N/S. The supplemental estimates are advisory; catalogue transfer is deliberately not enabled, and compatibility is not approved by the comparison. See UMass Extension https://www.umass.edu/agriculture-food-environment/greenhouse-floriculture/fact-sheets/adjusting-alkalinity-with-acids and UC ANR https://ucanr.edu/site/maintenance-microirrigation-systems/groundwater-clogging-problems-6. Existing three mineral acid and stock-water residual-alkalinity paths remain unchanged.

Manual acid reports show remaining nutrient need only where known, the declared product concentration/density and explicit citrate form. Reviewed solver text marks blocked results before any draft doses, retains acid diagnostic warnings, and does not append stock preparation instructions for a blocked delivery. The browser acceptance exercises real controls, API estimate, clipboard and fixed-dose solver transfer; five-acid API round trips check saved recipe rebuild and volume/contribution balance.

Changing the selected acid or citrate product form clears the old commercial concentration and density in the manual UI; the water evidence and target remain. Preparation-water acid inputs use the shared decimal parser and enforce positive volume/density, concentration 0–100% (exclusive zero) and nonnegative residual alkalinity no greater than measured alkalinity. Invalid or incomplete entries do not authorize a dose; ordinary recipe calculation is still available.

Industrial session review exposes `industrial_readiness.acid_handoff` from the existing recipe contribution balance and acid accounting. Unreconciled acid advice requires upstream recipe review; a prepared pH-adjuster inventory is not a new dose and cannot be scaled by the shared EC correction or silently changed by independent channel targets. `mode_review.water_temperature` reports a coherent fresh measured temperature and, within 5–45 °C, the shared inventory EC estimate at that temperature; control readings still require the 25 °C basis. Missing or invalid observations do not produce a temperature-specific estimate. No hardware authorization is created.

Process sensor `temperature_inlet` is independent of existing `temperature` (outlet). Both are accepted by the shared wired and signed BLE acquisition and checkpoint validation; neither implies authority to write a pump command. Existing profiles remain valid without the new optional field.

The optional session mode flag `acid_review` displays a separate read-only acid inventory review. It checks upstream reconciliation, dedicated channel identity, declared product assay, separate carrier stream, metered volume and four sensor observations. It never writes a pump setpoint or authorizes physical dispatch. An ordinary recipe and the existing fertilizer review remain independent.


C16.1: stock-plan delivery exposes `acid_receipt` from upstream inventory, with explicit unknown versus zero, route and placement evidence, and a fingerprint. Optional `acid_receipt_fingerprint` on the same stock-plan request confirms a current reconciled receipt; stale or blocked receipts return 400. The receipt is regenerated from the existing saved recipe, not a second solver. Confirmation is not a hardware authorization. Acid session diagnostic uses `session_preview.acid_receipt_fingerprint`.


C16.2 diagnostic capacity review is nested in `session_preview.mode_review.acid_pump_review.capacity_review`. It reads the reconciled `acid_receipt`, carrier and independent acid counter observations, pressure, the existing equipment profile, pump curve, motor identity and shared capacity. The calculated flow and setpoint are diagnostics only. `session_preview.acid_capacity_fingerprint` can confirm the exact diagnostic proposal; it is not a PLC acknowledgement or hardware authorization. Physical command and independent safety commissioning remain unavailable in this stage.

The C16.2 equipment panel includes an explicit operator-observation form (no JSON required): selected equipment profile, session identity, raw calibrated meter observations, opening/previous/current counters, pressure, sample timing and communication declaration. This uses the same preview endpoint and revalidates the selected profile. It is not a live sensor connection; the returned diagnostic proposal can be confirmed without sending it to a PLC.

C16.2 supports `session_trace.acid_capacity_only: true` with a confirmed initial capacity snapshot and the existing numbered simulation acknowledgement protocol. It does not override the ordinary nutrient session's stop flags or authorize a physical setpoint. The capacity-only trace has its own explicitly scoped diagnostic latch using the same trace watchdog and ACK validation. The UI can run the simulation from its confirmed snapshot; it never claims a real PLC acknowledgement.


C16.3 extends the existing chemistry-module profile with independent inlet/outlet temperature sensor declarations and optional `acid_sensor_max_skew_s`. A configured policy requires identified main/acid meters, calibrated counters and transport-specific mappings. `acid_sensor_evidence` in wired and signed gateway monitoring, and `mode_review.acid_pump_review.sensor_evidence` in preview, report the four sensor identities, calibration ranges, units, freshness, counter evidence and time skew; no hardware authorization is implied. Older profiles remain readable but lack complete C16.3 evidence.

C16.4 optional `session_trace.acid_feedback` policy is restricted to `acid_capacity_only` simulation. It consumes the existing receipt and C16.2/3 evidence, never recalculates chemistry. Policy supplies explicit pH tolerance, approved outlet range, mixing delay, observation interval, and bounded fractions. Each accepted simulation interval is conservatively reserved against the existing remaining dose, and a fresh coherent sample after ACK, interval and mixing delay is required. Feedback reports are non-executable; no physical PLC acknowledgement or nutrient formula modification occurs.

C16.4 has a structured manual simulation panel attached to the confirmed capacity snapshot, independent four-sensor readings and limits, and explicit next observations and simulated ACK. The shared core rejects pending proposals when new evidence no longer supports their flow or interval budget. The browser never synthesizes sensor values. Signed gateway preview additionally requires timestamped counter evidence.

C16.3 monitoring audit: read completeness includes acid evidence; wired observations require PLC timestamps, and timestamped counters require an explicit sequence. Signed out-of-calibration readings are rejected by the existing verifier, with fault-only diagnostics where permitted. The browser hides unverified values in the acid evidence view. TCP loopback and signed gateway API regression tests cover full readings and faults; these are software tests, not physical commissioning.

C16.5 protection is applied before each C16.4 feedback proposal in the same trace. Explicit approved pressure, acid tank level, pH and temperature limits are mandatory. It checks the existing dose and inventory, observed acid flow against the previously accepted finite simulated interval, and unreserved counter delivery. Stop removes pending proposals and the simulated interval; no physical safety is verified. The level reading must represent the dedicated acid tank. A trace is stateless software simulation, not a durable PLC latch; restarting physical equipment remains prohibited.

C16.4 audit: the feedback interval is bounded by the remaining carrier duration from the independent water counter. Pressure and timestamped counters must also be newer than the mixing checkpoint. An outstanding simulated proposal cannot be accepted after a change in nominal flow, pressure, setpoint or available interval budget. The browser revalidates the selected profile and receipt against the initial confirmed snapshot before every trace request.

C16.6: acid-feedback `session_trace` returns `acid_report`, a versioned, fingerprinted read-only report of the supplied observations, independent planned and observed dose, signed difference (observed minus full planned independent dose), flow and volume, four sensor values with sample times and status, simulated ACK and stop reasons. Unknown counter/sensor evidence remains null. Reserved simulation volume is not observed delivery. `upstream_review` carries the discrepancy and preparation identity without applying a new recipe or automatically solving. The browser can save the latest report locally, reopen it as historical data and export CSV or JSON; reopening cannot restore an active control session. No live measurement or hardware authorization is claimed.

C16 integrated review: a confirmed zero independent dose does not establish zero observed delivery when a configured acid meter is invalid or disconnected. Rejected or mixed gateway observations cannot establish valid acid sensor evidence. The simulated feedback waits for a fresh tank-level observation as well as other observations after mixing. Loss of communication or rejected gateway continuity invalidates cumulative acid trace evidence without restoring it on later plausible samples; local report reopening remains read-only and rejects arithmetically inconsistent discrepancies.


### Shared PLC observation profile

A Modbus primary equipment profile may additionally declare an authenticated BLE binding for the same PLC. It must include a declared `plc_id` and Modbus mapping; BLE frames for that profile must carry the matching signed `plc_id` and profile fingerprint. Existing single-path profiles without a PLC ID retain their serialized shape. The monitor explicitly selects one available observation path per session; no blending of counters or silent failover is permitted. Identity is operator-declared for the wired endpoint, not independently verified hardware identity. This is read-only compatibility; BLE requests to change PLC state and physical dispatch remain unavailable.


### PLC panel request preparation (no transport write)

The existing stock-session preview accepts optional `panel_intent` containing
`route` (wired/ble/local), `action` (claim/release/apply_recipe/stop),
`operator_id`, unique `request_id`, and `expected_revision`. A declared
PLC identity and matching equipment profile are required, plus the relevant
path binding. Applying a recipe requires the existing calibrated setpoint
review to succeed. The result `plc_panel_request` contains a bounded,
fingerprinted request or explicit reasons. The HMI displays/copies it as
**prepared, not sent**. Declared identity is not authentication. No route
here writes a physical PLC; an installation-specific authenticated PLC
contract remains necessary for actual transfer/authority and execution.


### Signed BLE diagnostic receipt

An optional `panel_receipt` in the existing signed gateway frame carries the
request ID, request fingerprint, PLC/session identity, revision, receipt time,
and `received` or `rejected` status. The existing gateway verification checks
the entire signature and continuity. Optional `panel_receipt_reference` in the
single-session preview or gateway review contains the complete previous
diagnostic request; its fingerprint is recomputed before correlation; stale, mismatched and unsigned receipts are not
accepted as matching. A receipt without a reference is labeled signed but
unmatched. The UI holds the latest BLE request reference in memory only. This
is not proof of execution, operator authentication or a physical command. No
BLE write operation or commissioning authorization is added by this change.


### Wired software readiness and BLE receipt probe

The existing local runner reports `command_prerequisite_review` separately from
physical dispatch authorization. The same profile, timestamped instrumentation,
counters, mailbox and encoding checks are used by the internal test transaction.
No physical commissioning authorization is granted. A signed BLE binding may
declare a distinct optional `receipt_probe_uuid`. The Web GATT adapter can send a
non-executing receipt probe containing request identity and fingerprint only,
then read a signed correlated receipt on the same connection. No action,
setpoint, lease or recipe is transmitted by this probe. It is not the native
mobile command path, a physical command, or proof of actuator execution.

The existing preview panel exposes the explicitly labeled diagnostic receipt
test only when the optional characteristic is configured. Both signed frames
are reviewed by the existing core; the receipt must match the request. The
button does not authorize or send executable action data. Android and iOS
implement the same probe with their existing native BLE bridges. Both require
explicit gateway selection, a valid signed initial frame, the declared distinct
write characteristic, sufficient write capacity, an unexpired request and a
confirmed write before reading the second signed frame. No raw write method or
retry on uncertain delivery is exposed. Native bridges report diagnostic-write
capability separately from execution authorization.


Windows desktop may use the native WinRT GATT receipt transport through the existing authenticated local API `POST /stock-solutions/gateway/windows-receipt-probe` with `profile` and the complete prepared diagnostic `reference`. Windows must discover the configured GATT service; the operator explicitly selects a device from Windows' matching service list. The same connection reads signed evidence, verifies it in the existing core, performs one confirmed non-executing probe write and reads the signed receipt. No action or setpoint is transmitted, and neither this endpoint nor its successful response authorizes a physical PLC command. It rejects unsupported platforms, unauthenticated requests, expired references, and concurrent transactions. No retry is performed after an uncertain write.


### Full request transfer to an isolated PLC simulator

A separate optional `simulation_request_uuid` is never the observation or receipt-probe characteristic. The existing profile, prepared reference and runtime clock are validated by `POST /stock-solutions/gateway/simulation-request`; it returns the exact full request in an explicitly non-executing envelope. Its SHA-256 reference is retained. Before writing, each BLE adapter requires a signed initial frame declaring `simulation_request_capability` with protocol `agrinest-simulation-request-v1` and the same characteristic UUID. Windows uses the existing local desktop endpoint with `simulation: true`, Web uses Web Bluetooth, and Android/iOS use their existing native bridges. The wire packets are at most 160 bytes: version byte 1, first 16 bytes of the request fingerprint, two-byte big-endian zero-based index, two-byte big-endian packet count, and up to 139 payload bytes. Each packet must be confirmed before the next, without automatic retry. A simulator must reconstruct and validate the entire envelope and request before changing any simulated state. Partial or replayed transfers do not confer execution authority. The signed receipt is reviewed by the existing core and durably accepted against request identity, expiry and continuity. This protocol carries a complete request including action and setpoint estimates only to a declared simulator; it neither specifies a deployable industrial PLC firmware nor authorizes physical commands. The existing read-only monitoring, diagnostic receipt path and physical authorization gates remain unchanged.


### Evidence boundary for installation acceptance

The wired connection probe reports `evidence_scope: register_read_only` and
wired monitoring reports `evidence_scope: instrumentation_observation_only`.
Both explicitly return `physical_approval: false` and
`plc_hardware_identity_verified: false`: an endpoint and unit identifier are
installation declarations, not independently authenticated hardware identity.
The Windows BLE receipt exchange reports
`evidence_scope: signed_non_executing_receipt` and `physical_approval: false`.
Its signed receipt proves only the reviewed diagnostic protocol evidence, not
motor actuation or independent safety. These additive fields do not enable
any write or alter the existing approval and dispatch gates.
