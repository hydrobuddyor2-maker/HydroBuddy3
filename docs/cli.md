# Command-line interface

The CLI runs calculator and Solver recipe files through the same core as the
desktop application and writes JSON to standard output. It is available after
the source installation in [Contributing](../CONTRIBUTING.md).

Activate that environment before using the examples:

Linux:

```bash
source .venv/bin/activate
```

Windows PowerShell:

```powershell
.\.venv\Scripts\Activate.ps1
```

If local policy prevents PowerShell activation, replace `python` below with
`.\.venv\Scripts\python.exe`. The remaining examples are single-line commands
that work in Bash and PowerShell after activation.

## Calculate a recipe

```bash
python -m horticalc recipes/reference_calcinit_1g_per_l.yml --pretty
```

The recipe may be positional or supplied with `--load-recipe`. Use
`--load-water` to override its water profile.

```bash
python -m horticalc --load-recipe recipes/reference_calcinit_1g_per_l.yml --load-water data/water_profiles/default.yml --out user/exports/result.json --pretty
```

## Solve targets

Solver recipes use the `solve` subcommand:

```bash
python -m horticalc solve user/recipes/example.yml --pretty
```

Override simple settings with their generated flags or any setting with a
repeatable `--solver-config KEY=VALUE` argument:

```bash
python -m horticalc solve user/recipes/example.yml --solver-model hierarchical --solver-config 'target_priorities={"N_total":{"under":1,"over":1}}' --pretty
```

`--solver-config-json JSON` merges a complete JSON object before explicit
`KEY=VALUE` overrides. Run `python -m horticalc solve --help` for the current
generated flags and [Solver](solver.md) for their meaning.

## Common options

| Option | Behavior |
| --- | --- |
| `--version` | Print the package version and exit. |
| `--load-recipe FILE` | Use this recipe instead of the positional path. |
| `--load-water FILE` | Override the water profile. |
| `--out FILE` | Write the same JSON result to a file. |
| `--pretty` | Indent JSON output. |

Input and output use the canonical units and keys in
[Data formats](data-formats.md). Success returns exit code `0`. Argument,
recipe-domain, and Solver-configuration errors return exit code `2`, write the
error to standard error, and do not write a JSON result.

The parser and option definitions are owned by `src/horticalc/__main__.py` and
`src/horticalc/solver_config.py`.

## Local industrial session (TCP/RTU observation)

`python -m horticalc industrial installation.json` reads a bounded sequence of mapped local PLC measurements. Both TCP and RTU are observation-only; `--dispatch` is rejected until independent PLC safety acceptance. The installation JSON is validated by `LocalRunConfig` and contains the endpoint matching the profile's bound `wired_endpoint`, stock preparation request, session settings, preparation fingerprint, instrumentation, mailbox, journal, interval and maximum steps. The existing stock application service rebuilds the preparation. No raw register-write request or automatic restart is accepted. A complete scan has a deadline in addition to each transaction timeout.

### Local wired connection probe

`python -m horticalc industrial probe connection.json` reads only the declared FC03/04 meter registers and validates the endpoint transport and unit. The JSON has `schema_version: 1`, `profile`, exactly one `tcp` (host, port, unit_id, timeout_s) or `rtu` (device, baud_rate, parity, stop_bits, unit_id, timeout_s), and optional `scan_timeout_s` (default 15, maximum 60). A successful change of endpoint returns a new bound equipment revision. The probe and session share the installation's connection lock. Plain register samples have unknown sensor quality. RTU opens an explicit Windows COM port or Linux character device using desktop-only pySerial 3.5, checks unexpected buffered bytes before requests and a quiet gap after responses. Physical bus timing, electrical validation and independent PLC protection remain separate; no physical or mobile serial validation is claimed.

The normal recipe and solver CLI accept saved inline water analysis and a frozen stock source-water snapshot through the shared recipe-water resolver. An explicit CLI water-profile override remains supported. Local observation sessions validate all declared transport endpoint settings, not just the Modbus unit. Serial inter-byte timeout checks are host-observed and do not certify physical bus timing.

Export a local irrigation journal with `horticalc industrial report SESSION.jsonl > session.csv`. Add `--daily` for per-channel totals or `--day YYYY-MM-DD` to select a UTC date. The report checks the journal's recorded fingerprint chain through the end before writing any CSV. Daily totals use differences of cumulative meter readings. Intervals crossing midnight or missing a reading are counted as unallocated. A blank total means there was no measured interval attributable to that day. Each export covers one session journal.


### Wired command software regression

The existing wired transaction is exercised by a test-only PLC peer on the
loopback interface. The public industrial session remains observation-only;
no simulator flag authorizes physical writes. A prepared command transaction
requires independent timestamped counter/measurement evidence and disjoint
mailbox addresses. Its journal records a pending request before a write and a
verified acknowledgement separately; CSV exports distinguish an unknown
outcome from protocol acknowledgement, which is not physical actuator proof.
A journal containing command attempts cannot be resumed automatically.
