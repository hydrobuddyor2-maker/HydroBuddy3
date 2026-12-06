# Using Agrinest NutriLab

Agrinest NutriLab opens as a native desktop application. Calculator, Solver, water
analysis, fertilizer editing and stock preparation share the same batch volume,
water, fertilizer catalogue, units, and saved profiles. At narrow widths the
same workflow menu adapts to a two- or three-column touch layout, and selecting
a view brings its workspace into view. No alternate calculation path is used.

## Calculator

Use **Calculator** when fertilizer doses are already known.

1. Set the batch volume in **Configuration**.
2. Choose a water profile or enter the water analysis.
3. Add fertilizer components and their doses.
4. Select **Calculate**.

The fertilizer field searches the complete catalogue name as you type, so a
product fragment such as `haka`, `313`, or `special` works without knowing the
manufacturer. Select a component row and use minus to remove that exact row;
plus adds and selects a new row.

The result separates fertilizer and water contributions and reports elemental
and oxide concentrations, ions, ion balance, EC, and NPK ratios. Changing a
display unit converts the visible quantity without changing the stored batch or
dose. The sidebar shows nitrate, ammonium and urea shares as **NO3:NH4:UR
(%)**, calculated from their nitrogen contributions.

**Copy to clipboard** always includes nitrate-N, ammonium-N and urea-N below
nitrogen total, even when those columns are collapsed on screen. The export ends
with the ratios shown in the sidebar.

The optional **Analytical uncertainty** panel requests all four explicit error
bounds and displays the actual analytical intervals from the core, including
unknown upper limits. It does not certify pH, EC, precipitation or statistical
confidence. Calculator recipes retain the selected error bounds.

Batch-volume changes scale doses without rounding the stored quantities.
Display formatting does not limit the precision of small trace doses.

Saved calculator recipes contain their batch, fertilizer doses, water profile,
RO-water proportion, urea setting, optional solver configuration, and any stock
preparation settings. The star
beside the recipe selector marks favorites and moves them to the top of the
list without changing their files.

Manufacturer recipes identify their source program, market/version and phase.
Separate entries retain substrate choices and printed dose-range endpoints.
Set your water analysis before using a recipe with the neutral default water.
Sources and remaining imports are described in
[Greenhouse production catalogue](data-formats.md#greenhouse-production-catalogue).

## Stock solutions

Calculate a recipe, then open **Stock solutions** in the main menu directly
below **Calculator**. Without a calculated recipe, preparation shows a prompt
to calculate one first. The **Make stock solutions** action on a
current Solver result transfers its recipe to Calculator and opens preparation.
**Back to recipe** returns to the normal Calculator tables.

Start with the finished volume of each stock and a concentration factor. The
defaults are 1 L and 100×. At 100×, dose **10 mL of each stock per litre of final
nutrient solution**: A and B together contribute 20 mL/L. The displayed batch
doses include every populated stock. Empty containers are omitted.

Choose **Suggest tank assignments** to fill open assignments from the existing
fertilizer composition, or assign products yourself. Suggestions compare
different products; an existing manufacturer blend stays together. They leave
liquids, products without composition and products that do not fit unresolved.
Existing choices are preserved. Add C if useful, or choose a separate addition
to the final batch. At least one container must remain. All ingredients need
an assignment and each populated container must hold enough stock for the batch
before copying. Changed product data require explicit review through
**Assignment reviewed**; recalculating alone leaves the finding visible.
Potential mixing risks remain visible after manual assignment;
absence of a finding does not establish compatibility. Use **Preview separation
of incompatible products** to compare the current and trial tank layouts,
concentrations, injection and nominal nutrient results before explicitly applying
or rejecting a trial. **Preview lower concentration** compares a half-factor,
double-finished-volume trial, retaining the actual entered injector flow and
requiring new preparation-water evidence where necessary. A trial that needs
review cannot be applied automatically. Conditional heating/cooling guidance
appears only when the entered liquid temperature interval has a matched,
qualified, monotonic single-product reference with a checked alternative point.
A lone reference temperature is not a curve; no extrapolation or change to the
saved temperature is made. This guidance is not a mixture approval. **Evaluate mixture chemistry** is a temporary review
setting and does not alter saved assignments or ingredient doses. Explicit local
mixing scenarios remain distinct from the ideal fully mixed result.

Under **Preparation details**, set different volumes or factors per stock.
The ordinary preparation plan uses a fixed 25 °C reference for tanks, carrier
water and final solution. Prepare and dissolve at that temperature and keep
the solution near it; solubility may change during storage. This assumption
does not guarantee that a mixture is physically compatible. The warning is
shown in the preparation plan and copied recipe. Enter pH measured at 25 °C;
other-temperature measurements are not reused. Advanced API research-range
scenarios retain the earlier 5–45 °C conditional screening model. Missing
chemical evidence remains unassessed, not guessed. Local mixing and
independent scientific validation remain pending.
Prepare all stocks with RO/distilled water, modeled as mineral-free. The water
analysis and its RO proportion still describe the final nutrient batch. For a
complete plan, the nutrient display includes the adjusted water contribution:
stocks displace some batch water, using an additive-volume estimate.
Fertilizer doses are unchanged.

Dissolve each product according to its instructions, then make up to the stated
**finished stock volume**. Dose the stocks separately into well-mixed water and
make up to the **final batch volume**. Do not pour concentrates together.
The preparation report and its copy output include stock withdrawal per cubic
metre of final solution and per cubic metre of carrier water, as well as planned
full-tank yield and the limiting stock yield. The on-screen, copied and printed
reports list carrier water, stock volume and separate liquid additions per cubic
metre of final solution from the same calculation. Unknown values remain unknown;
concentrate EC is not estimated by scaling the final EC. Optional manual EC
readings (mS/cm referenced to 25 °C) can be entered after preparation for each
active tank and final solution, and appear in the same report and saved settings.
The core binds them to the preparation and material identity; changed preparation
marks them stale without changing the recipe, calculated EC or control authority.
No line flow or pump is required
for these preparation calculations. A fresh explicit A/B or multi setup starts
at 1000 L per tank, while saved tank volumes remain unchanged. Each tank may
be reserved for explicit micronutrient assignments, an acid, organic or other
single product, or marked inactive. Existing prepared
stock can be declared with withdrawable liters, optional actual liquid inventory
and each product's concentration; the effective factor is derived without changing
the recipe. Unused prepared tanks retain their inventory and can be reactivated
without recreating their mixture. While any prepared stock exists, bulk volume
and factor editing and automatic equalization are disabled; each tank remains
independently configurable. Explicitly clearing prepared stock releases the lock.
In **Water analysis**, enter the well and RO analyses and the RO share. Concentrations
are entered in mg/L by default. For dilute water, mg/L is numerically close to ppm.
Use **Continue to nutrient targets** to leave the same water inputs active while
selecting a formula. Settings includes **فارسی**, which uses a right-to-left layout and
Persian labels for the built-in nutrient formulas.

Role labels alone do not establish chemical compatibility. Once preparation is complete, expand
**Optional injection planning** to enter carrier or final flow, with optional
per-channel equipment operating points. Prepared stock availability is reused
in the pump report without a second inventory entry; known inventory determines
remaining runtime even when equipment is not declared. Direct transfer uses final flow only.
This calculation does not change the prepared recipe, and the independent
draft can be copied without issuing any equipment command. A declared combined
pump capacity enables a shared throughput check. The JSON copy is a versioned
non-executable controller draft, bound to the exact preparation and target
values, not a PLC command. Save the draft locally using the explicit save action.
Restoring it recalculates through the current core and compares both fingerprints;
changed preparation or equipment input cannot restore the old report. One local
archive is retained per browser; saving again replaces it. No hardware permission
or command is restored. The optional equipment profile editor validates JSON using the same API,
saves profiles locally by ID and revision, and lets the operator select a profile. Replacing
calibration requires a higher revision; drafts using replaced profiles cannot be restored.
Pump range/pressure declarations must agree with the selected profile; actual operating pressure
is not inferred. For an authenticated BLE gateway read, provision the documented
service, manifest and chunk characteristic UUIDs, device identifier, and trusted
P-256 public key in the equipment JSON (see [API protocol](api.md)).
The operator explicitly chooses a device using **Read BLE gateway once**.
In a compatible browser, the client uses Web Bluetooth and Web Crypto. In the
packaged Android and iOS apps, a native read-only Bluetooth adapter requests the
required OS permissions, scans the declared service, asks the operator to select
a gateway, reads the manifest and chunks, and disconnects. The signature is
verified by the native OS cryptography provider before the common frame review.
In both cases the frame and exact signed bytes go to the shared core acceptance API.
The result remains read-only diagnostic evidence, not trusted live telemetry.
The runtime checks freshness with its own clock and persists signed continuity
before the browser/native checkpoint is updated. Replayed frames and unexpected
boot changes are rejected. After confirming a gateway restart, explicitly select
**Review restarted gateway (read only)** when offered. A new signed read must
have newer meter times; the prior boot is retired rather than erased. A new
device or key still requires deliberate provisioning. No automatic reconnection,
write, restart, or control is allowed. Clearing all installation/site data or
restoring older data is outside the replay protection guarantee. An unsupported runtime or disabled
radio reports unavailability. Native checkpoint storage survives a WebView
storage reset and normal app relaunch but not necessarily a full app/OS reset
or restore. The native adapters are subject to package acceptance; physical GATT
compatibility with specific commercial devices has not been established. **Industrial session preview** accepts a complete
session-observation JSON, offers the four diagnostic mode choices, and displays the actual core
report including stop reasons, channel deviations and non-executable setpoint estimates. The
operator must supply observations, calibration and fingerprint; the app does not generate them.
The manual observation form includes the main meter, all twelve stock channels
and the direct-transfer channel. Supply valid zero-flow evidence for every
calibrated but inactive channel; leave undeclared channels blank. No idle reading
is synthesized, and the shared core still rejects missing or nonzero idle flow.
Declared EC inlet or outlet limits are enforced in every diagnostic mode even
without dual EC monitoring. The target-EC mode cannot request a target outside
a declared outlet limit. Missing or invalid observations for a declared limit
block the review; no physical execution is authorized.
The report can be copied for review, not executed. Follow
product-specific preparation and storage instructions, particularly for
silicates and chelates. A small trial under the intended storage conditions is
useful; initial clarity does not establish shelf stability.

Check assignments and preparation conditions against the product instructions.
Each tank ingredient shows its temperature, concentration, conservative reference
limit, occupancy, headroom, reference product, documented grade, basis, source,
and reason when unassessed. An empty reference is not a zero limit. Single-product
screens do not confirm mixture solubility or storage stability.

Calculated amounts do not confirm storage stability. **Stock solutions and
fertilizer compatibility** opens the Science in Hydroponics article and the
Frontiers in Agronomy review in the external browser from the desktop app.
When using the UI in a browser, allow popups to open both articles.
Use **Copy to clipboard** for aligned fertilizer tables per stock, with an
explicit concentration factor, dosing rate, yield and doses for the current
batch. Preparation and review notes follow the tables. The stock export omits
the batch-water analysis and RO proportion. Ordinary text selection
over the stock panel copies plain text instead of hidden HTML form options.

Save through the existing recipe controls to keep the stock settings and source
water analysis. A saved stock-bearing recipe restores that water snapshot,
including unsaved analysis edits. Changing the batch volume scales recipe doses
and automatically recalculates an open stock view after the recipe calculation.
Stock volumes and concentration factors stay as configured: doubling the batch
doubles its stock dose, while the amounts for a fixed stock container remain
unchanged. Increase stock volume yourself if the larger batch exceeds its
capacity. Other recipe or preparation edits make the sheet stale; choose
**Update plan** before using or exporting new quantities.
The feature plans preparation; it does not track bottles already mixed.

## Water analysis

Use **Water analysis** to load, edit, and save the water used by Calculator and
Solver. Values describe the source water before reverse-osmosis mixing.

Loaded profiles show their combined phosphorus as P and set PO4 to zero, so
loading or saving a profile does not count the same phosphorus twice. Separately
entered P and PO4 values add together.

A pending load is ignored if a different profile is selected before it finishes.
This also applies to recipe and Solver target-profile loading.

The **RO-water proportion** is the percentage of the final batch supplied
by RO water. Enable **Use measured RO-water analysis** to enter the second
source independently. Leave unmeasured values blank and enter zero only when
the analysis reports zero. A water profile saves the two analyses and the
blend percentage together. With measured RO analysis disabled, Agrinest NutriLab
uses the existing pure-water assumption for the RO fraction.

In Solver, expand **Nutrient limits (mg/L)** to set independent minimum and
maximum concentrations. Leave either side blank to omit that limit. Limits are
sent with Solve and Recommend and restored from Solver history or a profile
saved with Solver setup. The feasibility
report checks the emitted recipe before it can be applied. Declared limits remain active in every solver.
The strict prescription approval checkbox is checked for each new result. Uncheck it only to copy an eligible manual dose report with the actual deviations; otherwise copy a diagnostic report without doses. Neither mode changes the calculated doses, permits automatic application, nor exports unverified stock preparation instructions. Unknown water or non-nutrient delivery blockers cannot be overridden. If simultaneous declared limits are mathematically impossible, the diagnostic fit minimizes normalized limit violations first and relative target errors second, without relaxing physical stock limits.

## Fertilizer editor

Use **Fertilizer editor** to search and edit the effective catalogue. Composition
values are entered as percentages: enter `14` for 14%. CSV and API composition
values remain mass fractions (`0.14` for the same analysis). A liquid product uses
its weight factor as density when converting the displayed volume dose.

Select an editor row and use minus to delete it from the editable list.
The table fills the remaining workspace height at the selected interface scale;
scroll inside it to reach further products while keeping the controls visible.

**Solver max / L** limits the variable dose the Solver may select. An empty
value means unlimited; `0` prevents variable selection while still allowing a
fixed dose. Changes are written as user overrides, so the shipped catalogue is
not modified.

## Solver

Use **Solver** when nutrient targets are known but fertilizer doses are not.

1. Load a target profile or enter elemental targets in `mg/L`.
2. Select the fertilizers the Solver may use.
3. Add fixed amounts for doses that must not change.
4. Choose a solver model and, if needed, its advanced settings.
5. Select **Calculate** and compare target, achieved, and difference values.
6. Apply the result to Calculator or save it as a fertilizer recipe.

`NNLS + tuning (standard)` is the default model. **Mass balance** and
**Prioritized targets** are experimental. Their mathematical behavior is
described in [Solver](solver.md).

A target profile normally stores nutrient targets only. Enable **Save/load
Solver setup** to include batch volume, the current well and RO analyses,
RO-water proportion, allowed fertilizers, fixed doses, urea mode, and solver
settings. The saved analyses are used even if a named water profile is later
edited. Older setups with only a profile name still load that named profile.
Loading with the option disabled changes only the targets. Agrinest NutriLab checks
referenced water and fertilizer names before replacing the current setup.
When a history entry includes a verifiable snapshot, restoring its settings
requires matching fertilizer definitions and dose limits. The recorded
calculation can still be viewed and copied when the current catalogue differs.

The optional **Analytical uncertainty** panel sends the four declared
measurement errors with Solve and Recommend. The result reports analytical
concentration bounds from the same calculation used by Calculator. Profiles
with Solver setup and Solver history retain the error inputs.

Use **Final solution chemistry** in Calculator or Solver to screen the final
batch when solvent mass, temperature and inorganic carbon are known. Supply
measured final pH when available. The report distinguishes measured pH from a
closed-carbon calculation and identifies missing evidence. The setup is saved
with the recipe or Solver settings.

Use **Fertilizer prices and stock** in Solver to enter prices per kilogram in the same
currency. When enabled, Solve uses prices for the allowed products. Recommend
requires prices for all eligible products. Solver shows batch and cubic-meter
costs. Relative minimax preserves its fitting objective and reports its cost
without reoptimizing for price. Declared stock in kilograms caps each batch,
including liquid products after density conversion. Zero excludes the product
from automatic recommendations. Leave an unknown quantity blank. Saved Solver
setups and history retain prices and declared stock.

Changing or scaling targets clears the previous result. Calculate again before
copying, saving, applying, or preparing stocks from the new targets.

The target-profile star is independent of recipe favorites. Delete is available
only for user-saved recipes and target profiles. Deleting a user override of a
shipped profile reveals the shipped profile again.

## Solver history

Successful API Solver runs appear in the collapsible history card. Select a row
to inspect or restore its inputs; restoring does not run the Solver. A star pins
a run above normal history and protects it from retention and the regular clear
action. The history limit counts unpinned runs; setting it to `0` retains pins
but stops normal history recording.

Closing a history dialog or opening another run discards pending responses for
the old dialog. Copy and Restore use the run currently displayed.

## Preferences and languages

Configuration controls volume, solid-dose and liquid-dose display units, theme,
language, UI scale, and Solver-history retention. Use `Ctrl`+`+` and `Ctrl`+`-`
to change the UI scale or `Ctrl`+`0` to return to 100%. `Ctrl` plus the mouse
wheel uses the same scale steps. Agrinest NutriLab provides German, English, Dutch,
Spanish, and Simplified Chinese UI text. Data keys, element symbols, file
formats, and API fields remain unchanged when the language changes.

Changing language preserves the selected water profile and its analysis.
Preference save failures are reported. Appearance and unit changes remain active
for the session; failed history-limit and favorite changes return to their last
confirmed values.

## Files and backups

Agrinest NutriLab keeps shipped defaults in `data/` and `recipes/`. Your edits,
preferences, profiles, recipes, and Solver history are stored below `user/`;
logs are stored below `logs/`. These directories sit beside the executable in
a packaged application and below the repository root in development.

Back up `user/` to preserve your work. To test a clean state, close Agrinest NutriLab,
rename `user/`, and start the application again. Restore the original directory
only while Agrinest NutriLab is closed.

## Startup problems

- **Unknown publisher on Windows:** obtain the installer from the official
  GitHub release and verify it as described in [Releases](../RELEASE.md).
- **Portable ZIP blocked:** if the original ZIP's **Properties** shows
  **Unblock**, select it before extraction. Files already extracted from a
  blocked ZIP must be deleted and extracted again.
- **Missing desktop renderer:** install WebView2 on Windows or GTK/WebKitGTK on
  Linux using the commands in [README.md](../README.md#system-requirements-and-startup-help).
- **Application folder is not writable:** move the complete portable folder to
  a writable location; do not run it inside an archive or protected system Folders.
- **Unexpected startup failure:** inspect `logs/launcher.log` and include the
  relevant excerpt when reporting the issue.

For precipitation, choose screen only, three readily forming risk phases, or simultaneous allocation of all supported mineral phases. The last option is a theoretical equilibrium scenario, not a prediction of precipitation speed. Unknown constants and out-of-domain mixtures remain unqualified.

For ordinary carrier-water chemistry, enter pH measured at 25 °C and titrated
alkalinity (mg/L as CaCO3), or use the existing complete carbonate analysis.
The model infers inorganic carbon and residual charge without adjusting any
lab ion. The report distinguishes a dilute 1 kg/L estimate and incomplete
analyses from verified data. Advanced inputs remain optional.

The fertilizer editor includes a chemical identity report and optional evidence declaration. Open the disclosure in the fertilizer name cell. Use a reference ID or known charge-balanced ion forms and cite the actual supplier evidence. Save the declaration to re-audit the actual assay. Missing or conflicting trace identity does not erase nutritional totals, but prevents unsupported equilibrium predictions.

The shipped greenhouse catalogue contains selected production materials and preserves all 88 original nutrient target profiles, including research and historical profiles. Select targets according to their documented purpose, not merely their availability in the selector. User-added products and recipes remain separate. If an old recipe references a removed product, restore its documented assay in the fertilizer editor or deliberately revise the recipe; the software does not substitute a different fertilizer automatically.

In the fertilizer editor, **Create fertilizer from bag analysis** selects a chemical family and optionally copies a pure-reference or commercial template into an independently named product. Enter the actual bag percentages and source/lot; remove values not declared. Choose elemental or oxide basis per nutrient, and enter nitrate-N, ammonium-N and urea-N separately. Total N alone cannot define the forms. Liquid density must be supplied. Save the product and list to the existing user catalogue; it is available to the same calculator, solver and stock planner. A template is not evidence of the new product's ionic identity or solubility.

### Greenhouse climate

Open **Climate** and enter a zone, an optional station, the local reading time, air temperature and relative humidity. Enter measured leaf temperature to see leaf VPD and leaf condensation evidence. Open the additional measurements and target controls to enter outside conditions, light, root-zone readings or a documented VPD range.

Use **Calculate** for a preview. **Save reading** stores the measured inputs in the local journal. Open **Climate journal** and select a date to view the readings and chart for the current zone and station. Export the entire selected day or the current calculation as JSON. Use a separate station name for separate measurement streams. On desktop, include the `user/` folder in your existing backup.

### Wired equipment connection test

In the existing equipment-profile panel, validate and save a wired profile with the manufacturer's meter register mapping. Enter the explicit TCP address/port or RTU serial device, baud, parity and stop bits, plus unit and timeout. Set the independent maximum scan time (greater than zero, at most 60 seconds; default 15 seconds for the form). It limits the whole read-only scan, not the endpoint transaction timeout, and remains a session input rather than part of the equipment profile. Select **Test wired connection (read only)** in the desktop app. The successful endpoint is saved with that exact profile revision; editing the profile invalidates it. The report indicates readable registers and calibrated flow, not verified sensor quality or permission to operate pumps. Browser/mobile calculations remain available offline; wired OS diagnostics require desktop.

A successfully changed wired endpoint becomes part of a new equipment profile revision. Existing injection drafts referencing the old revision must be recalculated. Copy saved profile JSON or import a JSON file into the existing editor and validate/save it. Import is a declaration, not proof of connection quality or authorization.

The recipe save form includes the current measured source and RO analysis. For equipment edits, an unsaved profile or a changed endpoint blocks draft recalculation until the applicable validation/connection succeeds or the user explicitly selects a saved profile again. Late validation responses cannot replace a newer selection. Profile edits also disable the wired probe until saved or explicitly abandoned by selecting a saved profile. Equipment writes require the runtime's Web Locks support and compare the prior saved fingerprint under an exclusive lock; if locking is unavailable or stored data is damaged, saving is refused and the original data remains intact. A changed stored profile invalidates draft calculation, copying and saving until the current revision is selected. This is local storage, not cloud synchronization. The structured equipment editor covers profile identity, channel pump calibration, flowmeter calibration and explicit Modbus read mapping; advanced declarations such as pump curves remain editable in JSON. Selecting or saving a profile copies its declared pump calibration and shared capacity into the injection form. Operating pressure is not inferred, and changes to a channel's calibration clear its previous operating pressure. The existing API validates all submitted values. Packaged Windows diagnostics exercise TCP loopback and the native serial open-failure path; this does not establish a successful physical RS485 exchange.

After a successful locally signed BLE read, select **Use verified BLE frame in preview** in the existing session panel. Supply the remaining session inputs explicitly and calculate the diagnostic preview. No connection or pump authorization is inferred. Changing the equipment, editing the plan or attempting another read invalidates the previously selected snapshot.


The preparation summary, printable sheet and clipboard report include the independent
planned delivery mass balance returned by the existing core: stream volumes,
product doses, known element concentrations, verified concentrations and residuals.
Missing verified measurements stay explicitly unknown. This is numerical
inventory reconciliation, not physical or precipitation approval.

### Physical installation acceptance (separate from software acceptance)

A successful probe, signed receipt, loopback test, PTY exchange or virtual
PLC simulation is **not** a physical commissioning pass. Only qualified
installation personnel with access to the actual equipment can establish that
evidence. Keep the product's physical dispatch gate closed. Do not test live
actuation through the application. The manufacturer and the qualified
commissioning team remain responsible for independent PLC safety and any
authorized installation tests.

Record the installation identity, PLC make/model and firmware, gateway model
and firmware, manufacturer register-map revision, equipment/profile
fingerprint, application commit and package/platform version, date, operator,
and original evidence for each item:

| Acceptance item | Required independent evidence |
| --- | --- |
| Wired TCP | Read-only response from the declared actual PLC and documented register mapping |
| Wired RTU | Read-only response from the actual serial bus, independently confirmed wiring and electrical suitability |
| BLE | Signed non-executing receipt from the declared actual gateway; device, firmware and platform recorded |
| Meter and sensor interpretation | Independent calibrated reference readings, units, uncertainty and declared tolerances |
| Counter continuity | Independent volume/reference records and quality/time continuity evidence |
| Fail-safe and emergency stop | Qualified commissioning team's independent PLC and electrical protection report |
| Actual pump/actuator operation | Separate approved site commissioning record, not an application or simulated ACK |

For each item record pass, fail or not tested, evidence identifier, deviations
and sign-off. A failed or missing item remains open. Record direct wired
desktop separately from mobile/web; the latter currently have no direct
wired OS transport. Do not infer acceptance across platforms or hardware
models. The application does not turn any of these records into permission
to send physical actuator commands.

### Sensor monitoring (read only)

In the equipment profile's structured editor, explicitly declare PLC
instrumentation, the applicable header layout, meter/counter addresses and
optional process register mappings, then validate and save a new revision.
The **Sensor monitoring — read only** panel in the stock view is outside
the calculation results. Select an already-bound saved wired profile and
enter the polling interval and maximum sample age in seconds. Start reads
only; stop, panel close, hidden app, changed profile or communication error
ends polling and clears displayed values. No automatic restart or PLC
command. Each read retains independent continuity in the local core.
The observed delta begins at the first saved monitoring sample, not an
irrigation recipe. A discontinuous counter is unavailable until deliberately
reviewed; no automatic baseline reset. Legacy host timestamps are labeled.
Direct wired monitoring is desktop-only; mobile/web do not bypass that limit.


The sensor monitor also supports a signed BLE profile. Start explicitly
selects one gateway. Successive bounded read transactions reuse that
selection; each closes the GATT connection and never retries a failure.
A stale sample, rejected signature, boot change, permission or connection
error stops monitoring. The operator must start again; no pump command is
issued. BLE counter delta is the interval between signed samples, not an
irrigation-session total. Native selection tokens are held only in memory.


C11 native BLE monitoring stop requests cancellation of its own monitor
identifier in Android/iOS. Pending permission or active GATT read is
cancelled without cancelling an unrelated single-read operation.
Native build and cancellation regression are required before acceptance.


For optional manual acid advice, enter the measured carrier-water pH and, if available, titrated alkalinity together in the irrigation acid section. The estimate reports the alkalinity used, the dose for the batch and the dose per cubic metre of treated carrier water. The target pH is for the water before adding nutrients. Check the final solution pH separately. A reported bicarbonate or alkalinity in the water analysis can be reused by the existing model within its stated limits. Choose the acid, target water pH and mass percentage; density and approximate temperature are optional. Missing or invalid product fields leave the ordinary recipe calculation available, with an input warning; no invalid acid request is sent. No hardware is required.


### Persian interface typography

The shared frontend uses the bundled Vazirmatn variable font (v33.003, SIL OFL 1.1) when Persian is selected, across themes, form controls and printed stock reports. The font and its license are local assets; no CDN or remote font request is required. Scientific identifiers and stored quantities are unchanged. Other locales retain their existing theme typography.
