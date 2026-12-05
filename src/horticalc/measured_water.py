# SPDX-FileCopyrightText: 2026 Flaha. Created by Rafat A. Al Khashan.
# SPDX-License-Identifier: Apache-2.0
"""Source-water proton accounting adapted from FlahaX 0.7.1 (25 C default).

Use the shared Horticalc solver. Never adjust the measured ion inventory.
The measured_water.py and root_finding.py references are in the pinned HydroBuddy2 archive.
"""

import math

from .solution_equilibrium import DeliveryError, chemistry, number, solve


def shrink_bracket(g, lo, g_lo, hi, g_hi, *, width=0.0, relative=0.0, accept=None, max_steps=200):
    """Narrow a sign bracket until hi - lo <= width + relative *
    abs(hi).

    ``g_lo`` and ``g_hi`` are g(lo) and g(hi) with opposite signs
    (either may be zero). ``accept(x, g_x, lo, hi)`` may end the search
    early at an evaluated point. Returns the final (lo, hi); both equal
    x when g(x) is exactly zero or the caller"s accept predicate
    succeeds. Nonfinite/invalid inputs fail; an exhausted budget or
    unattainable width raises nonconvergent. Function continuity and the
    accuracy of supplied endpoint values remain caller duties.
    """
    if not all(math.isfinite(v) for v in (lo, hi, g_lo, g_hi, width, relative)):
        raise ValueError("root bracket and tolerances must be finite")
    if lo > hi or width < 0 or relative < 0 or type(max_steps) is not int or max_steps < 1:
        raise ValueError("invalid root bracket, tolerance or step budget")
    if g_lo == 0:
        return lo, lo
    if g_hi == 0:
        return hi, hi
    if (g_lo > 0) == (g_hi > 0):
        raise ValueError("root endpoints must have opposite signs")
    side = 0
    widths = [hi - lo]
    low_positive = g_lo > 0
    iteration = 0
    while True:
        allowance = width + relative * abs(hi)
        if not math.isfinite(allowance):
            raise ValueError("root width allowance overflowed")
        if hi - lo <= allowance:
            return lo, hi
        if iteration == max_steps:
            raise DeliveryError(
                "nonconvergent",
                f"root search exhausted its step budget (steps {max_steps}, bracket "
                f"[{lo:g}, {hi:g}], width {hi - lo:g}, allowance {allowance:g})",
                stage="root search",
                steps=max_steps,
                low=lo,
                high=hi,
                width=hi - lo,
                allowance=allowance,
            )
        iteration += 1
        scale = max(abs(g_lo), abs(g_hi))
        fraction = (abs(g_lo) / scale) / (abs(g_lo) / scale + abs(g_hi) / scale)
        x = lo * (1 - fraction) + hi * fraction
        # Guarantee progress: bisect when two steps have not halved the
        # bracket.
        if not lo < x < hi or (len(widths) >= 3 and widths[-1] > widths[-3] / 2):
            x = lo / 2 + hi / 2
        if not lo < x < hi:
            raise DeliveryError("nonconvergent", "root width is below floating-point resolution")
        g_x = g(x)
        if not math.isfinite(g_x):
            raise DeliveryError("nonconvergent", "root evaluation is nonfinite")
        if g_x == 0:
            return x, x
        if (g_x > 0) == low_positive:
            lo, g_lo = x, g_x
            if side == -1:
                g_hi /= 2
            side = -1
        else:
            hi, g_hi = x, g_x
            if side == 1:
                g_lo /= 2
            side = 1
        widths.append(hi - lo)
        if accept is not None and accept(x, g_x, lo, hi):
            return x, x


def carbonate_alkalinity(state):
    """Carbonate alkalinity (eq/kg water) of a solved state.

    Each carbon species counts 2 x carbon - H+ relative to H2CO3; OH-
    and H+ count +1 and -1. Phosphate, borate and organic bases are not
    included.
    """
    total = 0.0
    for record in chemistry()["aqueous"]:
        name = record["name"]
        if name not in state.species:
            continue
        powers = record["powers"]
        carbon = powers.get("CO3-2", 0.0)
        protons = powers.get("H+", 0.0)
        if carbon:
            total += state.species[name] * (2 * carbon - protons)
        elif set(powers) <= {"H+", "H2O"}:
            total -= state.species[name] * protons
    return total


# Proton zero levels: H2CO3, H2PO4-, H3BO3, NH4+, SO4-2 and unhydrolysed
# major ions. See NOAA/OCADS co2rprt.html (Dickson total-alkalinity
# definition). This is a supported subset, not an assumption that
# omitted acid/base systems vanish.
ALKALINITY_PROTON_REFERENCE = {
    "CO3-2": 2,
    "PO4-3": 2,
    "H3BO3": 0,
    "NH4+": 0,
    "SO4-2": 0,
    "Ca+2": 0,
    "Mg+2": 0,
    "K+": 0,
    "Na+": 0,
    "Cl-": 0,
    "NO3-": 0,
    "H+": -1,
    "H2O": 0,
}


def total_alkalinity(state):
    """Supported inorganic proton balance in eq/kg solvent water.

    Includes carbonate, phosphate relative to H2PO4-, borate, ammonia,
    sulfate protonation, water and complexes of supported major ions.
    Active species with an unqualified proton reference (including
    organic ligands and trace metals) are rejected. No seawater
    constants or salinity assumptions are used.
    """
    records = {r["name"]: r for r in chemistry()["aqueous"]}
    total = 0.0
    for name, amount in state.species.items():
        if isinstance(amount, bool) or not isinstance(amount, (int, float)) or not math.isfinite(amount) or amount < 0:
            raise DeliveryError("invalid_alkalinity", "species amounts must be finite nonnegative molalities")
        if amount == 0:
            continue
        record = records.get(name)
        if record is None or set(record["powers"]) - ALKALINITY_PROTON_REFERENCE.keys():
            raise DeliveryError("unsupported_alkalinity", f"no qualified alkalinity proton reference for {name}")
        equivalents = math.fsum(ALKALINITY_PROTON_REFERENCE[b] * n for b, n in record["powers"].items())
        total += amount * equivalents
    return total


def _total_charge(state):
    charges = {r["name"]: r["charge"] for r in chemistry()["aqueous"]}
    return math.fsum(abs(charges.get(name, 0)) * amount for name, amount in state.species.items())


def _imbalance_percent(state):
    positive = negative = 0.0
    charges = {r["name"]: r["charge"] for r in chemistry()["aqueous"]}
    for name, amount in state.species.items():
        charge = charges.get(name, 0)
        if charge > 0:
            positive += charge * amount
        elif charge < 0:
            negative -= charge * amount
    total = positive + negative
    return 0.0 if total == 0 else 100 * (positive - negative) / total


def _carbon_for_alkalinity(totals, ph, alkalinity, phases, *, carbonate_only=False, temperature_c=25.0):
    """Infer missing inorganic carbon from supported total alkalinity at
    stated pH.
    """
    if "CO3-2" in totals:
        raise DeliveryError(
            "ambiguous_carbon",
            "carbon is already reported, including zero; do not infer it from alkalinity",
        )
    measure = carbonate_alkalinity if carbonate_only else total_alkalinity
    last = [solve({k: v for k, v in totals.items() if k != "CO3-2"}, ph, phases=phases, temperature_c=temperature_c)]

    def alk(carbon):
        last[0] = solve(totals | {"CO3-2": carbon}, ph, phases=phases, temperature_c=temperature_c, start=last[0])
        return measure(last[0])

    base = measure(last[0])
    # Same eq/kg numerical closure scale used below for charge balance.
    # This is a solver equality check, not laboratory measurement
    # uncertainty.
    if abs(alkalinity - base) <= 1e-12:
        return 0.0
    if alkalinity < base:
        raise DeliveryError(
            "alkalinity_out_of_range",
            "measured alkalinity is below the supported carbon-free alkalinity at the measured pH",
        )
    low, g_low, high = 0.0, base - alkalinity, 1e-6
    while (g_high := alk(high) - alkalinity) < 0:
        low, g_low = high, g_high
        high *= 4
        if high > 0.1:
            raise DeliveryError(
                "alkalinity_out_of_range",
                "alkalinity requires more carbon than the Davies domain allows",
            )
    low, high = shrink_bracket(lambda carbon: alk(carbon) - alkalinity, low, g_low, high, g_high, relative=1e-12)
    return (low + high) / 2


def balance_water_analysis(totals, *, measured_ph, alkalinity_eq_per_kg=None, carbonate_only=False, temperature_c=25.0):
    """Return the measured-pH source inventory plus the inferred inorganic carbon."""
    measured_ph = number(measured_ph, "measured_ph", maximum=14)
    if set(totals) - set(chemistry()["bases"]):
        raise DeliveryError("invalid_totals", "Unknown analytical component")
    analytical = {name: number(value, name) for name, value in totals.items()}
    working = dict(analytical)
    if alkalinity_eq_per_kg is not None:
        alkalinity = number(alkalinity_eq_per_kg, "alkalinity", minimum=None)
        working["CO3-2"] = _carbon_for_alkalinity(
            working, measured_ph, alkalinity, (), carbonate_only=carbonate_only, temperature_c=temperature_c
        )
        carbon_source = "carbonate_alkalinity" if carbonate_only else "alkalinity"
    elif "CO3-2" in working:
        carbon_source = "inorganic_carbon"
    else:
        raise DeliveryError("missing_carbon", "Supply inorganic carbon or alkalinity")
    state = solve(working, measured_ph, temperature_c=temperature_c)
    return {
        "status": "calculated",
        "temperature_c": temperature_c,
        "measured_ph": measured_ph,
        "analytical_totals_mol_per_kg_water": analytical,
        "model_totals_mol_per_kg_water": working,
        "carbon_source": carbon_source,
        "inorganic_carbon_molal": working["CO3-2"],
        "residual_charge_eq": state.charge_balance,
        "imbalance_percent": _imbalance_percent(state),
        "balance_adjustment_molal": 0.0,
        "reconciliation": (
            "unchanged" if abs(state.charge_balance) <= 1e-6 * _total_charge(state) else "imbalance_reported"
        ),
    }
