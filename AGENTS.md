# AGENTS — current owner rules

Read the [single current master roadmap and audit](AGRINEST-MASTER-ARCHITECTURE-FA.md) before changing anything. Explicit owner instructions and current source supersede historical plans.

## Authority and change control

The authoritative upstream is hydrobuddyor2-maker/HydroBuddy3, main. Work from the authorized main source. The owner has authorized the initial HydroBuddy3 source publication. Obtain separate authorization for releases. Do not fork another runtime, engine, database, solver, UI or scientific orchestration layer. In GitHub use reversible scoped commits, compare expected head, never force push. In Work use a single working tree, checkpoint archives and a real changelog. Do not publish, tag releases, commission equipment, or expand scope without explicit owner approval.

One product core: src/horticalc; API and UI are adapters, not competing scientific engines. Read all relevant source and nested instructions, reproduce defects, fix root causes, independently re-audit, then run focused and full regression. Preserve all tests, tolerances, scientific equations, safety gates and accepted features. No mock success, fake values, runtime simulator, hidden fallbacks, test bypasses or crop/lab-specific patches. Test-only instruments must not ship. A passed test or source presence alone is not feature acceptance; report failures, skips, limits and genuine blockers. Continue through authorized criteria; do not mark a package complete until all required evidence is available.

## Scientific and safety invariants

- Preserve original and user-added target profiles, including all 88 previously audited targets; source values, units, provenance and purpose must remain unchanged unless explicitly approved. Do not conflate fertilizer grade pruning with nutrient target retirement.
- Stable chemical identity, declared full assay, N forms, oxide/element basis, hydrate and physical state are primary. Optional trade labels and migration records remain supported; never merge by brand or NPK alone. Preserve user records and explicit migration with numerical equivalence. The audited migration map is in [historical migration map](https://github.com/hydrobuddyor2-maker/HydroBuddy2/tree/archive/pre-cleanup-1405-09-15/docs/project/history/AGRINEST-FERTILIZER-NAME-MIGRATION-FA.md).
- Standard documented nominal composition suffices for ordinary nutrition software. COA, new laboratory samples and physical commissioning are not prerequisites for software acceptance. Unknown evidence, solubility, model limits and mixture compatibility must remain explicit. Do not treat unknown or Trace as measured zero.
- Manual nutritional advisory limits may warn without altering the manual dose; hard constraints, automatic approval and industrial safety remain strict. Preserve independent dose reconstruction, mass and charge checks, model applicability, feasibility diagnostics and published evidence. Do not alter targets or tolerances to obtain green tests.
- One shared PLC architecture, explicit simulated/read-only/physical states, no physical commands or unlocked dispatch without independent commissioning and qualified safety approval. No automatic restart after stop; preserve interlocks, watchdog, timestamps, identity, replay and acknowledgements. Existing test-only virtual PLC can establish software behavior, not hardware acceptance.
- The original FlahaX and NPKTools projects, advanced climate resources and earlier reports are preserved in the [HydroBuddy2 archive](https://github.com/hydrobuddyor2-maker/HydroBuddy2/tree/archive/pre-cleanup-1405-09-15). Product provenance, licenses and acceptance fixtures remain in HydroBuddy3.

## Engineering and documents

Plan → Edit → Verify. Source of truth: src/horticalc/, api/, frontend/, data/, recipes/, scripts/, tests/ and .github/. Use existing utilities and patterns; no additional dependencies, scientific algorithm changes, architecture redesign or features outside approved scope. Migrate persisted records explicitly when necessary; no silent compatibility shims. Use shared formatting, units, clipboard and translation services; keep user inputs and scientific identifiers unchanged by locale.

Current user instructions and API/data contracts belong in README.md, CONTRIBUTING.md, RELEASE.md, SECURITY.md and docs/. The single master roadmap is the only active development plan. Do not accumulate separate handoffs, historical reports or copies inside the source. Keep current verified status in that roadmap and actual change evidence in commits and CI: baseline, affected file/function, root cause, commands, counts, exact SHA, result and limits. Never imply a skipped job passed.

Run the canonical test entrypoint:
```bash
python scripts/test.py
```
See [Contributing](CONTRIBUTING.md) and [release instructions](RELEASE.md). Run real UI/API/core/persistence/print acceptance and cross-platform checks for affected changes. Do not declare an APK, installer, AAB, iOS package, release or physical installation ready unless the corresponding artifact and tests actually exist.
