# Stage 11 UI coverage audit

Read-only diagnostic, not a second application or engine. Generate the actual
FastAPI OpenAPI schema and scan the frontend HTML and JavaScript, API request
field paths (including referenced and nested schemas), dynamic creation
callsites, event listener callsites and existing test-source references.

The workflow exports machine-readable CSV/JSON matrices. A positive token
match is a candidate, not an accepted UI binding; a missing token is a review
candidate, not proof of a defect. No automatic clicking, network calls to
equipment, removal of controls, modification of defaults, or disabling of
safety gates. Every row still needs human/agent review and a real functional
test where applicable.

## Owner acceptance matrix

| Capability | Initial review | Required closure evidence |
| --- | --- | --- |
| Water type/source (well, measured RO, blend, manual) | Existing profile and RO inputs; explicit source-selection UX pending audit | Water raw values and source fractions sent to core and restored |
| Cultivation type | Missing dedicated selector in reviewed profile UI | Soil/hydro filter drives available profiles |
| Substrate | Missing dedicated selector in reviewed profile UI | Only source-supported substrates; no invented mapping |
| Crop | Missing dedicated selector in reviewed profile UI | Crop filter drives real catalogue |
| Growth stage | Missing dedicated selector in reviewed profile UI | Source-supported stages; no inferred stage prescriptions |
| Formula | Existing profile selector | Correct target payload, source, save/load |
| Fertilizer | Existing allowed-product controls | Actual allowed/fixed doses, inventory, price |
| Irrigation acid | Existing dynamic selector in stock_acid_view.js | Correct acid selection, assay and measured endpoint, manual review |
| Strict/manual report | Existing solverStrictReport control | Only eligible manual reporting; no approval/dispatch bypass |
| Direct/A-B/2–12 tanks | Existing stock controls | Actual mode, independent settings and report |
| Mass balance | Existing stock report | Rendering, copy and print with unknown preserved |
| All other fields and controls | Unreviewed | Classify: operator input, computed/read-only, internal/safety, duplicate, or missing; test applicable path |

An API field such as a fingerprint, derived residual, hardware permission
or protocol identity is not automatically an operator setting. A duplicate
label is not automatically a duplicate feature. Use evidence from the original
source and real browser tests, not counts alone. For each actionable item
record source path and line, control ID or selector, serializer, route,
core consumer, output, restoration, locale and acceptance test.

## Browser observations

Run from the HortiCalc repository root. Set `HORTICALC_BROWSER_PATH` to an installed Chromium if the test harness needs it. The optional preload collects trusted control event signatures and API request field paths from the existing isolated smoke tests. It records no input values and changes no application code or request.

```bash
PYTHONPATH=src:. python scripts/ui-coverage-audit/audit.py --output /tmp/horti-inventory
mkdir -p /tmp/horti-observations
HORTICALC_AUDIT_OUTPUT=/tmp/horti-observations \
NODE_OPTIONS="--require=$PWD/scripts/ui-coverage-audit/observe-browser.cjs" \
python scripts/test.py --pytest-only tests/test_frontend_browser_smoke.py
python scripts/ui-coverage-audit/merge_browser_evidence.py \
  --inventory /tmp/horti-inventory --observations /tmp/horti-observations \
  --output /tmp/horti-crosswalk
```

With a source archive, provide its full original SHA with `--archive-commit` to the inventory command. Treat the observed events and requests as leads for acceptance review. Existing scenarios use fixtures for some responses. Validate each required control with its actual asserted UI and engine outcome before marking it accepted.
