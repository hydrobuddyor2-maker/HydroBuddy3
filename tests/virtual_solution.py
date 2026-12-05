"""Closed, dilute, isothermal virtual mixing chamber, isolated from distribution.

One litre represents one kg of solvent. Streams have additive volumes and
explicit analytical inventories (mol/kg water). No gas exchange, solids or
kinetic reactions. Only analytical amounts are transported. Equilibrium
and conductivity are evaluated by the application at 25 °C.
"""

import math
import re

from horticalc.ec import compute_ec
from horticalc.solution_equilibrium import calculate_equilibrium_ph, chemistry


def _quantity(value):
    if isinstance(value, bool) or not isinstance(value, (float, int)) or not math.isfinite(value) or value < 0:
        raise ValueError("Expected a finite nonnegative quantity")
    return value


class VirtualMixer:
    def __init__(self, liters, streams):
        if not _quantity(liters) or "main" not in streams:
            raise ValueError("Positive chamber volume and a carrier analysis are required")
        self.liters = liters
        self.streams = {}
        for key, analysis in streams.items():
            if "CO3-2" not in analysis:
                raise ValueError("Declare inorganic carbon explicitly, including a known zero")
            self.streams[key] = {name: _quantity(value) for name, value in analysis.items()}
        names = set().union(*self.streams.values())
        self.initial = {k: liters * self.streams["main"].get(k, 0.0) for k in names}
        if not all(math.isfinite(value) for value in self.initial.values()):
            raise ValueError("Non-finite initial analytical inventory")
        self.inventory = self.initial.copy()
        self.introduced = dict.fromkeys(names, 0.0)
        self.discharged = dict.fromkeys(names, 0.0)
        self.throughput = 0.0

    def advance(self, volumes):
        """Exact well-mixed constant-volume balance over a piecewise steady interval."""
        active = {key: v for key, v in volumes.items() if _quantity(v)}
        if not active.keys() <= self.streams.keys():
            raise ValueError("Missing analytical inventory for a flowing stream")
        try:
            volume = math.fsum(active.values())
        except OverflowError as exc:
            raise ValueError("Non-finite total flow volume") from exc
        if not math.isfinite(volume) or not math.isfinite(self.throughput + volume):
            raise ValueError("Non-finite total flow volume")
        if not volume:
            return
        exchange = -math.expm1(-volume / self.liters)
        # Calculate all species before committing any counters or inventories.
        # A failed numerical interval must not leave a partially dosed plant.
        updates = {}
        for name, previous in self.inventory.items():
            try:
                incoming = math.fsum(v * self.streams[key].get(name, 0.0) for key, v in active.items())
                retained = previous * (1 - exchange) + (incoming / volume) * (self.liters * exchange)
                discharged = math.fsum((previous, incoming, -retained))
                introduced_total = math.fsum((self.introduced[name], incoming))
                discharged_total = math.fsum((self.discharged[name], discharged))
            except (OverflowError, ValueError) as exc:
                raise ValueError("Non-finite virtual mixing inventory") from exc
            if not all(math.isfinite(value) for value in (retained, introduced_total, discharged_total)):
                raise ValueError("Non-finite virtual mixing inventory")
            updates[name] = retained, introduced_total, discharged_total
        for name, (retained, introduced_total, discharged_total) in updates.items():
            self.inventory[name] = retained
            self.introduced[name] = introduced_total
            self.discharged[name] = discharged_total
        self.throughput += volume

    def estimate(self):
        totals = {name: amount / self.liters for name, amount in self.inventory.items()}
        state = calculate_equilibrium_ph(totals, phases=(), temperature_c=25.0)
        charges = {row["name"]: row["charge"] for row in chemistry()["aqueous"]}
        ions = {}
        for name, molal in state.species.items():
            if not molal or not charges[name]:
                continue
            # Convert equilibrium suffixes such as Ca+2 and SO4-2 to EC notation.
            key = re.sub(r"([+-])(\d+)$", r"^\2\1", name)
            ions[key] = ions.get(key, 0.0) + 1000 * molal
        ec = compute_ec(ions, temps_c=(25.0,))
        return {
            "source": "virtual_equilibrium",
            "measured": False,
            "temperature_c": 25.0,
            "ph": state.ph,
            "ec_estimate_mS_cm": ec["ec_mS_per_cm"]["25.0"],
            "coverage": ec["coverage"],
            "warnings": ec["warnings"],
            "limitations": state.model_limitations,
            "domain": state.model_domain,
            "charge_residual": state.charge_balance,
        }
