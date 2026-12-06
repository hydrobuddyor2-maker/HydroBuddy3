# SPDX-FileCopyrightText: 2026 Flaha. Created by Rafat A. Al Khashan.
# SPDX-License-Identifier: Apache-2.0
# Disclaimer: planning software provided without warranty (Apache-2.0, section 7);
# its results are calculations, not dosing instructions.
"""One dependency-free mass-action solver for the pinned 25 C reaction
set.

Every analytical component and ligand is solved simultaneously in log
activity space. Phase amounts are additional unknowns; an active-set
method enforces nonnegative solid amounts and nonpositive SI for every
allowed absent phase. Redox valences are separate conserved inputs, as
in PHREEQC SOLUTION speciation.
"""

import json
import math
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from functools import lru_cache
from importlib.resources import files
from operator import itemgetter, mul

from .solution_temperature import corrected_beta, davies_a, reaction_enthalpies, temperature_supported


class DeliveryError(ValueError):
    """A delivery-planning input failure with a stable machine-readable
    code.

    ``details`` holds optional machine-readable facts about the failure, for example the stage,
    iteration count and residual of a solver that did not converge (#348).
    """

    def __init__(self, code: str, message: str, **details):
        super().__init__(message)
        self.code = code
        self.details = details


def number(
    value,
    name: str,
    *,
    minimum: float | None = 0.0,
    positive: bool = False,
    maximum: float | None = None,
    code: str | None = None,
    type_code: str = "invalid_value",
) -> float:
    """Return ``value`` as a float, or raise ``DeliveryError``.

    ``minimum`` is inclusive and ``None`` allows any finite value;
    ``positive`` additionally excludes zero; ``maximum`` is inclusive.
    ``code`` replaces every failure code (a domain's own code); without
    it a missing value is ``missing_field``, a wrong type is
    ``type_code``, a non-finite value is ``invalid_value`` and a value
    outside its bounds is ``out_of_range``.
    """
    if value is None:
        raise DeliveryError(code or "missing_field", f"{name} is required")
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise DeliveryError(code or type_code, f"{name} must be a number")
    try:
        value = float(value)
    except OverflowError as exc:
        raise DeliveryError(code or "invalid_value", f"{name} must be finite") from exc
    if not math.isfinite(value):
        raise DeliveryError(code or "invalid_value", f"{name} must be finite")
    if (
        (minimum is not None and value < minimum)
        or (positive and value <= 0)
        or (maximum is not None and value > maximum)
    ):
        raise DeliveryError(code or "out_of_range", f"{name} is outside its permitted range")
    return float(value)


def _compensated_sum(iterable, start=0):
    """The built-in ``sum`` of Python 3.12 and later, in pure Python."""
    items = iter(iterable)
    result = start
    if type(result) is int:
        for item in items:
            if type(item) is int or type(item) is bool:
                result += item
            else:
                result = result + item
                break
        else:
            return result
    if type(result) is float:
        compensation = 0.0
        for item in items:
            if type(item) is float:
                total = result + item
                if abs(result) >= abs(item):
                    compensation += (result - total) + item
                else:
                    compensation += (item - total) + result
                result = total
            elif isinstance(item, int) and -(2**63) <= item < 2**63:
                result += float(item)
            else:
                if compensation and math.isfinite(compensation):
                    result += compensation
                result = result + item
                break
        else:
            if compensation and math.isfinite(compensation):
                result += compensation
            return result
    for item in items:
        result = result + item
    return result


float_sum = sum if sys.version_info >= (3, 12) else _compensated_sum

LN10 = math.log(10.0)
# Continued-fraction sweeps before Newton when the cold start does not
# converge (#52).
PRESOLVE_SWEEPS = 200


@lru_cache(maxsize=1)
def chemistry():
    """The packaged 25 °C thermodynamic data
    (``data/chemistry_25c.json``), loaded once.
    """
    return json.loads(files(__package__).joinpath("chemistry_25c.json").read_text(encoding="utf-8"))


_derived = [None, {}]


def _memo(data, key, build):
    """Derived values for one chemistry dataset. The packaged data is
    loaded once; a substituted dataset (model-qualification tests)
    starts a fresh store, so nothing derived from another dataset is
    reused.
    """
    if _derived[0] is not data:
        _derived[0], _derived[1] = data, {}
    store = _derived[1]
    value = store.get(key)
    if value is None:
        value = store[key] = build()
    return value


@dataclass(frozen=True)
class AqueousResult:
    """A solved solution: totals, pH, ionic strength, species,
    activities, saturation indices, precipitated phases, residuals
    and charge balance.

    model_limitations identifies omitted positive ligand/metal
    competition and selected profile assumptions. model_domain states
    the numerical/chemical conventions; a converged result does not
    establish physical applicability.
    """

    totals: dict
    ph: float
    ionic_strength: float
    species: dict
    activities: dict
    saturation_indices: dict
    precipitated: dict
    residuals: dict
    iterations: int
    charge_balance: float
    water_activity: float
    model_limitations: tuple = ()
    model_domain: dict = field(default_factory=dict)
    numerical_diagnostics: dict = field(default_factory=dict)


def model_qualification(totals):
    """Scope of the pinned equations, not a claim of experimentally
    verified accuracy.

    Positive ligand/metal pairs without a complex in the selected
    reaction set are explicit limitations. A zero input does not
    activate competition. The list concerns these selected chelators and
    metals, not every possible omitted reaction. Numerical convergence
    cannot remove a model-coverage limitation.
    """
    ligands = ("Edta-4", "Citrate-3", "Dtp-5", "Edd-4")
    metals = ("Ca+2", "Mg+2", "Fe+2", "Fe+3", "Mn+2", "Zn+2", "Cu+2")
    present = tuple(totals.get(k, 0) > 0 for k in ligands + metals)
    limitations, domain = _memo(chemistry(), ("qualification", present), lambda: _qualification(present))
    return tuple(dict(item) for item in limitations), dict(domain)


def _qualification(present):
    """The qualification for one pattern of positive ligands and metals
    (it depends on nothing else); callers receive copies.
    """
    ligand_flags, metal_flags = present[:4], present[4:]
    totals = {
        **dict(zip(("Edta-4", "Citrate-3", "Dtp-5", "Edd-4"), ligand_flags, strict=False)),
        **dict(zip(("Ca+2", "Mg+2", "Fe+2", "Fe+3", "Mn+2", "Zn+2", "Cu+2"), metal_flags, strict=False)),
    }
    data = chemistry()
    limitations = []
    for ligand in ("Edta-4", "Citrate-3", "Dtp-5", "Edd-4"):
        if totals.get(ligand, 0) <= 0:
            continue
        for metal in ("Ca+2", "Mg+2", "Fe+2", "Fe+3", "Mn+2", "Zn+2", "Cu+2"):
            if totals.get(metal, 0) > 0 and not any(
                r["powers"].get(ligand, 0) > 0 and r["powers"].get(metal, 0) > 0 for r in data["aqueous"]
            ):
                limitations.append(
                    {
                        "code": "omitted_competition",
                        "components": (ligand, metal),
                        "reason": "No complex for this positive ligand/metal pair exists in the "
                        "selected reaction set; calculated partitioning is conditional "
                        "on its omission.",
                    }
                )
    if any(totals.get(ligand, 0) > 0 for ligand in ("Dtp-5", "Edd-4")):
        limitations.append(
            {
                "code": "selected_chelate_profile",
                "components": tuple(k for k in ("Dtp-5", "Edd-4") if totals.get(k, 0) > 0),
                "reason": "Selected project-profile constants; electrolyte/isomer and "
                "concentration-to-activity transfer are not independently requalified.",
            }
        )
    domain = {
        "temperature_c": data["temperature_c"],
        "ionic_strength_max_mol_per_kg_water": 0.1,
        "numerical_ph_interval": (0, 14),
        "concentration_basis": "mol/kg water",
        "standard_state": "dimensionless molal activities; unit activity of pure solids",
        "activity_model": "Davies charged species; neutral log10(gamma)=0.1 I",
        "water_activity": "max(0.9, 1 - sum(aqueous molalities)/55.5084)",
        "valence_policy": "fixed analytical oxidation states; no electron/redox equilibration",
        "carbon_boundary": "closed analytical carbon; no imposed gas reservoir",
        "database_sha256": data["database_sha256"],
        "qualification": "equations of the selected model only; numerical bounds are not "
        "experimental applicability or a physical-validation claim",
    }
    return tuple(limitations), domain


def nonconvergent(text, **details):
    """A ``nonconvergent`` DeliveryError whose message and ``details`` name the stage,
    the iteration counts and the residual where the solver gave up (#348).
    """
    shown = ", ".join(
        f"{name.replace('_', ' ')} {value:g}" if isinstance(value, float) else f"{name.replace('_', ' ')} {value}"
        for name, value in details.items()
    )
    return DeliveryError("nonconvergent", f"{text} ({shown})" if shown else text, **details)


def linear(a, b):
    """Row-equilibrated elimination; zero pivots fail without an
    absolute floor.

    Row scaling preserves the system while avoiding a unit-dependent
    singularity decision. A small backward residual is checked
    separately by the nonlinear iteration; this solve alone does not
    certify forward accuracy or conditioning.
    """
    rows = []
    for index, (row, value) in enumerate(zip(a, b, strict=False)):
        scale = max(map(abs, row), default=0.0)
        if scale == 0 or not math.isfinite(scale):
            raise nonconvergent(
                "singular or nonfinite equilibrium Jacobian",
                stage="linear solve",
                zero_or_nonfinite_row=index,
                size=len(b),
            )
        rows.append([v / scale for v in row] + [value / scale])
    a = rows
    n = len(b)
    for k in range(n):
        # First row with the largest pivot magnitude, as max() chooses.
        p, best = k, abs(a[k][k])
        for i in range(k + 1, n):
            size = abs(a[i][k])
            if size > best:
                p, best = i, size
        a[k], a[p] = a[p], a[k]
        pivot_row = a[k]
        pivot = pivot_row[k]
        if pivot == 0:
            raise nonconvergent(
                "singular equilibrium Jacobian",
                stage="linear solve",
                zero_pivot_column=k,
                size=n,
            )
        tail = pivot_row[k + 1 :]
        for i in range(k + 1, n):
            row = a[i]
            f = row[k] / pivot
            row[k + 1 :] = [v - f * w for v, w in zip(row[k + 1 :], tail, strict=False)]
    x = [0.0] * n
    for i in range(n - 1, -1, -1):
        row = a[i]
        x[i] = (row[n] - float_sum(map(mul, row[i + 1 : n], x[i + 1 : n]))) / row[i]
    if not all(map(math.isfinite, x)):
        raise nonconvergent("nonfinite equilibrium linear solution", stage="linear solve", size=n)
    return x


def _damped_step(evaluate, x, residual, matrix):
    """Levenberg-Marquardt step that lowers the squared residual, or
    None.
    """
    m = len(residual)
    normal = [[float_sum(matrix[r][i] * matrix[r][j] for r in range(m)) for j in range(m)] for i in range(m)]
    gradient = [float_sum(matrix[r][i] * residual[r] for r in range(m)) for i in range(m)]
    scale = [max(normal[i][i], 1e-300) for i in range(m)]
    merit = float_sum(v * v for v in residual)
    damping = 1e-3
    for _ in range(40):
        system = [[normal[i][j] + (damping * scale[i] if i == j else 0.0) for j in range(m)] for i in range(m)]
        try:
            step = linear(system, [-g for g in gradient])
        except DeliveryError:
            step = None
        if step is not None:
            trial = [v + d for v, d in zip(x, step, strict=False)]
            got = evaluate(trial)
            if got and float_sum(v * v for v in got[0]) < merit:
                return trial
        damping *= 10
    return None


def _continued_fraction(
    logs, totals, bases, records, sparse, ph, strength, sweeps=PRESOLVE_SWEEPS, *, activity_a=0.509
):
    """Mass-balance pre-iteration (Wigley 1977 continued fraction):
    rescale each free activity by total/sum, damped by its largest
    stoichiometric coefficient.
    """
    root = math.sqrt(strength)

    def lgamma(z):
        return -activity_a * z * z * (root / (1 + root) - 0.3 * strength) if z else 0.1 * strength

    offsets = [r["beta"] - ph * r["powers"].get("H+", 0) - lgamma(r["charge"]) for r in records]
    power = [max([abs(v) for nz in sparse for j, v in nz if j == k] + [1.0]) for k in range(len(bases))]
    logs = list(logs)
    for _ in range(sweeps):
        sums = [0.0] * len(bases)
        for o, nz in zip(offsets, sparse, strict=False):
            a = 10.0 ** max(-300, min(100, o + float_sum(v * logs[j] for j, v in nz)))
            for j, v in nz:
                sums[j] += a * v
        worst = 0.0
        for k, b in enumerate(bases):
            if sums[k] <= 0:
                continue
            change = (math.log10(totals[b]) - math.log10(sums[k])) / power[k]
            logs[k] += change
            worst = max(worst, abs(change))
        if worst < 1e-3:
            break
    return logs


def solve(totals, ph, *, phases=(), ionic_strength=None, temperature_c=25.0, start=None):
    """Equilibrium at fixed pH. ``start`` (an AqueousResult of a nearby
    state, such as the previous step of a dose or pH search) only
    seeds the iteration; the converged state is the same within
    solver tolerance, and a failed warm start falls back to the cold
    start below.
    """
    attempts = []
    if start is not None:
        try:
            return _solve(
                totals,
                ph,
                phases=phases,
                ionic_strength=ionic_strength,
                temperature_c=temperature_c,
                start=start,
            )
        except DeliveryError as exc:
            if exc.code != "nonconvergent":
                raise
            attempts.append(f"warm start: {exc}")
    try:
        return _solve(totals, ph, phases=phases, ionic_strength=ionic_strength, temperature_c=temperature_c)
    except DeliveryError as exc:
        if exc.code != "nonconvergent":
            raise
        attempts.append(f"cold start: {exc}")
    # The cold start (every free activity at total/1000) can leave
    # Newton crawling far from strongly complexed free ions (#52);
    # restart from a continued-fraction estimate.
    try:
        return _solve(
            totals,
            ph,
            phases=phases,
            ionic_strength=ionic_strength,
            temperature_c=temperature_c,
            presolve=True,
        )
    except DeliveryError as exc:
        if exc.code == "nonconvergent":
            # The last failure is raised; the earlier attempts stay readable (#348).
            exc.details["pH"] = ph
            exc.details["earlier_attempts"] = attempts
        raise


def _phase_table():
    """Pinned phases by name (read-only)."""
    data = chemistry()
    return _memo(data, "phases", lambda: {r["name"]: r for r in data["phases"]})


def _single(j):
    return lambda x: (x[j],)


def _basis(bases):
    """Reaction records and sparse stoichiometry for one ordered
    component set; derived data only, shared between solves and never
    modified.
    """
    data = chemistry()
    return _memo(data, ("basis", bases), lambda: _build_basis(bases, data))


def _build_basis(bases, data):
    permitted = frozenset(bases) | {"H+", "H2O"}
    records = [r for r in data["aqueous"] if r["name"] != "H2O" and set(r["powers"]) <= permitted]
    stoich = [[r["powers"].get(b, 0.0) for b in bases] for r in records]
    # Each species involves few components; iterate only its non-zero
    # stoichiometry.
    sparse = [[(j, v) for j, v in enumerate(s) if v] for s in stoich]
    getters = []
    for nz in sparse:
        if not nz:
            getters.append(lambda x: ())
        elif len(nz) == 1:
            getters.append(_single(nz[0][0]))
        else:
            getters.append(itemgetter(*[j for j, _ in nz]))
    coefficients = [tuple(v for _, v in nz) for nz in sparse]
    return permitted, records, stoich, sparse, getters, coefficients


def _solve(totals, ph, *, phases=(), ionic_strength=None, temperature_c=25.0, presolve=False, start=None):
    if not temperature_supported(temperature_c):
        raise DeliveryError("temperature_out_of_range", "temperature outside the 5 to 45 C screening domain")
    number(ph, "pH", maximum=14, code="out_of_range")
    if not isinstance(totals, dict):
        raise DeliveryError("invalid_totals", "totals must be a map of component to mol/kg")
    for name, value in totals.items():
        if name not in chemistry()["bases"]:
            raise DeliveryError("invalid_totals", f"invalid analytical component {name}: {value}")
        number(value, f"component {name}", code="invalid_totals")
    if ionic_strength is not None:
        number(
            ionic_strength,
            "ionic strength",
            maximum=0.1,
            code="activity_model_out_of_range",
        )
    # A saved JSON round trip or a set-derived inventory can reorder
    # identical components. Fix the Newton basis (and initial strength
    # sum) before doing arithmetic so replay retains exact scientific
    # evidence and identity (#272).
    totals = {n: totals[n] for n in sorted(totals) if totals[n] > 0}
    bases = list(totals)
    n = len(bases)
    permitted, records, stoich, sparse, getters, coefficients = _basis(tuple(bases))
    all_phases = _phase_table()
    phases = [chemistry()["aliases"].get(p, p) for p in phases]
    if any(p not in all_phases for p in phases):
        raise DeliveryError("unknown_phase", "phase not in the pinned reaction set")
    temperature_limits = []
    activity_a = davies_a(temperature_c)
    if temperature_c != 25:
        evidence = reaction_enthalpies()
        unavailable = []
        zero_records = set()
        adjusted = []
        for record in records:
            entry = evidence["aqueous"].get(record["name"], {})
            enthalpy = entry.get("delta_h_kj_per_mol")
            if enthalpy is None:
                unavailable.append(record["name"])
                continue
            zero_records.update(entry["zero_enthalpy_records"])
            adjusted.append({**record, "beta": corrected_beta(record["beta"], enthalpy, temperature_c)})
        if unavailable:
            raise DeliveryError(
                "temperature_reaction_evidence_missing",
                f"Missing temperature data for active aqueous species: {', '.join(sorted(unavailable))}",
            )
        records = adjusted
        adjusted_phases = {}
        missing_phases = []
        for name, record in all_phases.items():
            entry = evidence["phases"].get(name, {})
            enthalpy = entry.get("delta_h_kj_per_mol")
            applicable = set(record["powers"]) <= permitted
            if enthalpy is None:
                if applicable:
                    missing_phases.append(name)
                if name in phases and applicable:
                    raise DeliveryError(
                        "temperature_reaction_evidence_missing", f"Missing temperature data for phase: {name}"
                    )
                continue
            if applicable:
                zero_records.update(entry["zero_enthalpy_records"])
            adjusted_phases[name] = {**record, "beta": corrected_beta(record["beta"], enthalpy, temperature_c)}
        all_phases = adjusted_phases
        if missing_phases:
            temperature_limits.append({"code": "temperature_phases_not_screened", "phases": sorted(missing_phases)})
        if zero_records:
            temperature_limits.append(
                {"code": "database_zero_enthalpy_not_independently_verified", "reactions": sorted(zero_records)}
            )
    candidates = {p: all_phases[p] for p in phases if p in all_phases and set(all_phases[p]["powers"]) <= permitted}
    beta = [r["beta"] for r in records]
    h_power = [r["powers"].get("H+", 0) for r in records]
    water_power = [r["powers"].get("H2O", 0) for r in records]
    charges = [r["charge"] for r in records]
    total_list = [totals[b] for b in bases]
    # Phase stoichiometry as vectors over the Newton basis, built once.
    phase_vectors = {}
    strength = ionic_strength if ionic_strength is not None else min(0.05, max(1e-8, float_sum(totals.values())))
    logs = [math.log10(totals[b]) - 3 for b in bases]
    if presolve:
        logs = _continued_fraction(logs, totals, bases, records, sparse, ph, strength, activity_a=activity_a)
    active = []
    solids = {}
    water = 1.0
    if start is not None:
        logs = [
            math.log10(start.activities[b]) if start.activities.get(b, 0) > 0 else v
            for b, v in zip(bases, logs, strict=False)
        ]
        if ionic_strength is None:
            strength = min(0.1, max(1e-8, start.ionic_strength))
        water = start.water_activity
        active = [p for p, v in start.precipitated.items() if v > 0 and p in candidates]
        solids = {p: start.precipitated[p] for p in active}
    count = 0
    previous = None

    def lgamma(z):
        root = math.sqrt(strength)
        return -activity_a * z * z * (root / (1 + root) - 0.3 * strength) if z else 0.1 * strength

    def phase_vector(p):
        vector = phase_vectors.get(p)
        if vector is None:
            powers = all_phases[p]["powers"]
            vector = phase_vectors[p] = tuple(powers.get(b, 0.0) for b in bases)
        return vector

    for outer in range(100):
        log_water = math.log10(water)
        gammas = {z: lgamma(z) for z in set(charges)}
        offsets = [
            b - ph * h + log_water * w - gammas[z]
            for b, h, w, z in zip(beta, h_power, water_power, charges, strict=False)
        ]

        def evaluate(x, jacobian=False, offsets=offsets, log_water=log_water):
            # 10 ** clamp(e, -300, 100); a NaN exponent clamps to 100 as
            # max(-300, min(100, e)) does.
            amounts = [
                10.0 ** (-300 if e < -300 else (e if e <= 100 else 100))
                for e in [
                    o + float_sum(map(mul, vs, get(x)))
                    for o, vs, get in zip(offsets, coefficients, getters, strict=False)
                ]
            ]
            sums = [0.0] * n
            for a, nz in zip(amounts, sparse, strict=False):
                for j, v in nz:
                    sums[j] += a * v
            for k, p in enumerate(active):
                vector = phase_vector(p)
                for j in range(n):
                    sums[j] += x[n + k] * vector[j]
            for v in sums:
                if v <= 0:
                    return None
            residual = [math.log10(v / t) for v, t in zip(sums, total_list, strict=False)]
            for p in active:
                r = all_phases[p]
                residual.append(
                    float_sum(r["powers"].get(b, 0) * x[j] for j, b in enumerate(bases))
                    - ph * r["powers"].get("H+", 0)
                    + log_water * r["powers"].get("H2O", 0)
                    - r["beta"]
                )
            if not jacobian:
                return residual, amounts
            moments = [[0.0] * n for _ in range(n)]
            for a, nz in zip(amounts, sparse, strict=False):
                for j, vj in nz:
                    weighted = a * vj
                    row = moments[j]
                    for k, vk in nz:
                        row[k] += weighted * vk
            matrix = []
            for j, _b in enumerate(bases):
                row = [value / sums[j] for value in moments[j]]
                row += [phase_vector(p)[j] / (sums[j] * LN10) for p in active]
                matrix.append(row)
            for p in active:
                matrix.append(list(phase_vector(p)) + [0.0] * len(active))
            return residual, amounts, matrix

        for phase_step in range(80):
            x = logs + [solids.get(p, 0.0) for p in active]
            for iteration in range(150):
                count += 1
                evaluated = evaluate(x, True)
                if evaluated is None or not all(map(math.isfinite, evaluated[0])):
                    raise nonconvergent("invalid equilibrium iterate", stage="newton", iteration=iteration + 1)
                residual, amounts, matrix = evaluated
                norm = max(map(abs, residual), default=0.0)
                # A warm start can begin inside the tolerance with the
                # previous state's residual; one Newton step restores
                # the cold path's quadratic finish (#61).
                if norm < 2e-10 and (iteration or start is None or norm < 1e-14):
                    break
                step = linear(matrix, [-r for r in residual])
                alpha = min(1.0, 4 / max([abs(v) for v in step[:n]] + [4.0]))
                for _ in range(50):
                    trial = [v + alpha * d for v, d in zip(x, step, strict=False)]
                    got = evaluate(trial)
                    if got and max(map(abs, got[0]), default=0.0) < norm:
                        x = trial
                        break
                    alpha *= 0.5
                else:
                    # A near-singular Jacobian can give a useless Newton
                    # direction (seen after a cold start with a strong
                    # chelate); take a damped least-squares step
                    # instead. Paths that converge today are unchanged.
                    x = _damped_step(evaluate, x, residual, matrix)
                    if x is None:
                        raise nonconvergent(
                            "equilibrium line search stalled",
                            stage="newton line search",
                            iteration=iteration + 1,
                            residual=norm,
                            phase_step=phase_step,
                            ionic_strength_pass=outer + 1,
                            newton_evaluations=count,
                        )
            else:
                raise nonconvergent(
                    "aqueous Newton iteration limit",
                    stage="newton",
                    iterations=iteration + 1,
                    residual=norm,
                    phase_step=phase_step,
                    ionic_strength_pass=outer + 1,
                    newton_evaluations=count,
                )
            logs = x[:n]
            solids = dict(zip(active, x[n:], strict=False))
            negative = [p for p in active if solids[p] < -1e-13]
            if negative:
                active.remove(min(negative, key=solids.get))
                continue
            loga = dict(zip(bases, logs, strict=False)) | {"H+": -ph, "H2O": math.log10(water)}
            saturation = {
                p: float_sum(v * loga[b] for b, v in r["powers"].items()) - r["beta"]
                for p, r in all_phases.items()
                if set(r["powers"]) <= permitted
            }
            excess = [p for p in candidates if p not in active and saturation[p] > 1e-8]
            if not excess:
                break
            active.append(max(excess, key=saturation.get))
        else:
            raise nonconvergent(
                "phase active set iteration limit",
                stage="phase active set",
                phase_steps=phase_step + 1,
                ionic_strength_pass=outer + 1,
                active_phases=",".join(sorted(active)) or "none",
                newton_evaluations=count,
            )
        species = {r["name"]: a for r, a in zip(records, amounts, strict=False)}
        updated = 0.5 * float_sum(a * r["charge"] ** 2 for a, r in zip(amounts, records, strict=False))
        next_water = max(0.9, 1 - float_sum(amounts) / 55.5084)
        if updated > 0.1:
            raise DeliveryError("activity_model_out_of_range", f"Davies ionic strength {updated:g} exceeds 0.1")
        strength_gap = abs(updated - strength)
        water_gap = abs(next_water - water)
        if (ionic_strength is not None or strength_gap < 1e-12) and abs(next_water - water) < 1e-12:
            activities = {r["name"]: species[r["name"]] * 10 ** lgamma(r["charge"]) for r in records}
            activities["H2O"] = water
            residuals = {
                b: float_sum(a * s[j] for a, s in zip(amounts, stoich, strict=False))
                + float_sum(max(0, v) * all_phases[p]["powers"].get(b, 0.0) for p, v in solids.items())
                - totals[b]
                for j, b in enumerate(bases)
            }
            limitations, domain = model_qualification(totals)
            if temperature_c != 25:
                domain = {
                    **domain,
                    "temperature_c": temperature_c,
                    "temperature_range_c": [5, 45],
                    "temperature_basis": reaction_enthalpies()["source"],
                    "activity_model": "Temperature-scaled Davies; unchanged neutral coefficient and water approximation",
                    "temperature_qualification": "Van't Hoff screening estimate; independent validation pending",
                }
                limitations = (*limitations, *temperature_limits)
            return AqueousResult(
                totals,
                ph,
                strength,
                species,
                activities,
                saturation,
                {p: max(0, v) for p, v in solids.items()},
                residuals,
                count,
                float_sum(a * r["charge"] for a, r in zip(amounts, records, strict=False)),
                water,
                limitations,
                domain,
                {
                    "mass_action_log_residual": norm,
                    "maximum_relative_balance": max((abs(v) / totals[b] for b, v in residuals.items()), default=0.0),
                    "ionic_strength_update": abs(updated - strength),
                    "fixed_ionic_strength": ionic_strength is not None,
                    "water_activity_update": abs(next_water - water),
                    "log_residual_limit": 2e-10,
                    "ionic_strength_update_limit": 1e-12,
                    "water_activity_update_limit": 1e-12,
                    "qualification": "iteration residuals; forward/physical accuracy not certified",
                },
            )
        if ionic_strength is None:
            # Secant step on g(I) = I(speciation at I) - I, which
            # converges superlinearly whether ion pairing makes g's
            # slope positive or negative; the plain average (linear, ~35
            # passes to 1e-12, #61) remains the fallback.
            gap = updated - strength
            step = (strength + updated) / 2
            if previous is not None and gap != previous[1]:
                secant = strength - gap * (strength - previous[0]) / (gap - previous[1])
                if 0 < secant <= 0.1:
                    step = secant
            previous = (strength, gap)
            strength = step
        # Water activity depends only weakly on itself (through
        # H2O-bearing species).
        water = next_water
    raise nonconvergent(
        "ionic strength/water iteration limit",
        stage="ionic strength and water activity",
        passes=outer + 1,
        ionic_strength_gap=strength_gap,
        water_activity_gap=water_gap,
        newton_evaluations=count,
    )


def calculate_equilibrium_ph(totals, *, phases, temperature_c=25.0, carbon_boundary="closed", residual_charge=0.0):
    """Return AqueousResult at the net charge ``residual_charge`` within
    the Davies domain.

    ``residual_charge`` (eq/kg water) is the charge the measured water
    carried that no ion accounts for: the solve reproduces it instead of
    forcing zero, so a measured imbalance is neither hidden nor
    corrected with an invented ion (decision G11). Zero means a balanced
    solution. A nutrient table alone gives no carbon: the caller
    supplies the carbon inventory (``CO3-2``, zero for measured
    carbon-free water). Charge adjustment changes only pH.
    """
    if carbon_boundary != "closed":
        raise DeliveryError(
            "unsupported_carbon_boundary",
            "calculated pH requires closed analytical inorganic carbon",
        )
    if not isinstance(totals, Mapping):
        raise DeliveryError("invalid_totals", "analytical totals must be a mapping")
    if not temperature_supported(temperature_c):
        raise DeliveryError("temperature_out_of_range", "temperature outside the 5 to 45 C screening domain")
    residual_charge = number(residual_charge, "residual_charge", minimum=None, code="invalid_value")
    if isinstance(phases, (str, bytes)) or not isinstance(phases, Sequence):
        raise DeliveryError("invalid_type", "supply an explicit phase sequence, or [] for aqueous-only")
    phases = tuple(phases)
    totals = {name: number(value, "analytical total", code="invalid_totals") for name, value in totals.items()}

    last = []

    def at(ph):
        # Warm-start from the previous pH step (#61); the bracket
        # sequence is unchanged.
        last[:] = [
            solve(
                dict(totals),
                ph,
                phases=phases,
                temperature_c=temperature_c,
                start=last[0] if last else None,
            )
        ]
        return last[0]

    # Start near neutral to avoid unnecessarily evaluating extreme
    # acidic/basic states outside the Davies range. No out-of-domain
    # solve is extrapolated.
    def off(result):
        return result.charge_balance - residual_charge

    middle = at(7.0)
    if off(middle) == 0:
        return middle
    direction = 1 if off(middle) > 0 else -1
    previous = middle
    bracket = None
    for index in range(1, 15):
        ph = 7.0 + direction * 0.5 * index
        current = at(ph)
        if off(current) == 0:
            return current
        if (off(previous) > 0) != (off(current) > 0):
            bracket = sorted((previous, current), key=lambda result: result.ph)
            break
        previous = current
    if bracket is None:
        raise DeliveryError(
            "ph_not_bracketed",
            "no charge-balanced pH in the supported [0,14] interval "
            f"(stage pH bracketing, last pH {current.ph:g}, charge imbalance {off(current):g})",
            stage="pH bracketing",
            last_ph=current.ph,
            residual=off(current),
        )
    low, high = bracket
    for _ in range(60):
        current = at((low.ph + high.ph) / 2)
        if abs(off(current)) <= 1e-12 and high.ph - low.ph <= 1e-7:
            return current
        if (off(current) > 0) == (off(low) > 0):
            low = current
        else:
            high = current
    raise DeliveryError(
        "nonconvergent",
        "calculated pH did not close charge balance (stage pH bisection, steps 60, bracket "
        f"[{low.ph:g}, {high.ph:g}], charge residual {abs(off(current)):g})",
        stage="pH bisection",
        steps=60,
        low=low.ph,
        high=high.ph,
        residual=abs(off(current)),
    )


SCREEN_PHASES = ("Calcite", "Gypsum", "CaHPO4:2H2O")


def assess_solution(
    totals, *, temperature_c, measured_ph=None, residual_charge=0.0, allocate_solids=False, phase_scope="selected"
):
    """Screen before allocating selected or all supported phases simultaneously."""
    if phase_scope not in ("selected", "all_supported"):
        raise DeliveryError("invalid_phase_scope", "phase scope must be selected or all_supported")
    if measured_ph is None:
        result = calculate_equilibrium_ph(
            totals, phases=(), temperature_c=temperature_c, residual_charge=residual_charge
        )
    else:
        result = solve(totals, measured_ph, temperature_c=temperature_c)
    phases = {
        name: {
            "saturation_index": result.saturation_indices.get(name),
            "status": (
                "not_applicable"
                if name not in result.saturation_indices
                else "supersaturated"
                if result.saturation_indices[name] > 1e-7
                else "not_supersaturated"
            ),
        }
        for name in SCREEN_PHASES
    }
    table = _phase_table()
    # Source: FlahaX mixed_equilibrium.from_basis and saturation_policy (Apache-2.0).
    # Non-risk phases are informational before allocation, not kinetic predictions.
    all_indices = {name: si for name, si in result.saturation_indices.items() if math.isfinite(si)}
    present = {name for name, value in totals.items() if value > 0} | {"H+", "H2O"}
    applicable = {name for name, record in table.items() if set(record["powers"]) <= present}
    unassessed = sorted(applicable - all_indices.keys())
    report = {
        "status": "screened",
        "all_phase_saturation_indices": all_indices,
        "phase_coverage": {
            "catalogue_count": len(table),
            "applicable": sorted(applicable),
            "unassessed": unassessed,
            "not_applicable": sorted(table.keys() - applicable),
        },
        "advisories": (
            ["Iron(II) is held at a fixed oxidation state; in an aerated tank it oxidizes."]
            if totals.get("Fe+2", 0) > 0
            else []
        ),
        "ph": result.ph,
        "ph_basis": "measured_final_solution" if measured_ph is not None else "closed_carbon_charge_balance",
        "ionic_strength_mol_per_kg_water": result.ionic_strength,
        "charge_balance_eq_per_kg_water": result.charge_balance,
        "phases": phases,
        "additional_supersaturation": {
            name: {
                "saturation_index": si,
                "basis": (
                    "unmeasured constant (Plummer et al. 1976 program data)"
                    if name == "MnHPO4"
                    else "database constant (minteq.v4), not individually reviewed"
                ),
            }
            for name, si in sorted(result.saturation_indices.items())
            if name not in SCREEN_PHASES and math.isfinite(si) and si > 1e-7
        },
        "species_mol_per_kg_water": result.species,
        "model_domain": result.model_domain,
        "model_limitations": result.model_limitations,
        "numerical_diagnostics": result.numerical_diagnostics,
    }
    if allocate_solids:
        enabled = tuple(all_indices) if phase_scope == "all_supported" else SCREEN_PHASES
        try:
            if measured_ph is None:
                settled = calculate_equilibrium_ph(
                    totals, phases=enabled, temperature_c=temperature_c, residual_charge=residual_charge
                )
            else:
                settled = solve(totals, measured_ph, phases=enabled, temperature_c=temperature_c)
        except DeliveryError as exc:
            report["solid_equilibrium"] = {
                "status": "not_computed",
                "reason": exc.code,
                "details": str(exc),
                "phase_scope": phase_scope,
            }
        else:
            dissolved = {
                key: max(
                    0.0,
                    value
                    - math.fsum(
                        amount * table[name]["powers"].get(key, 0.0) for name, amount in settled.precipitated.items()
                    ),
                )
                for key, value in totals.items()
            }
            report["solid_equilibrium"] = {
                "status": "computed",
                "ph": settled.ph,
                "ph_basis": "fixed_measured_ph" if measured_ph is not None else "closed_carbon_charge_balance",
                "phase_scope": phase_scope,
                "phases_enabled": list(enabled),
                "unassessed_applicable_phases": unassessed,
                "solid_mol_per_kg_water": settled.precipitated,
                "allocated_solid_risk": sorted(name for name, amount in settled.precipitated.items() if amount > 0),
                "dissolved_components_mol_per_kg_water": dissolved,
                "post_equilibrium_saturation_indices": {name: settled.saturation_indices.get(name) for name in enabled},
                "component_balance_residuals_mol_per_kg_water": settled.residuals,
                "basis": (
                    "simultaneous_supported_phases_no_kinetics"
                    if phase_scope == "all_supported"
                    else "equilibrium_with_selected_phases_no_kinetics"
                ),
            }
    return report
