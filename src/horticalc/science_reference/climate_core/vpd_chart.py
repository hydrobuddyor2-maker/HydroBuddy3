"""Manual VPD chart using the existing climate physics, not third-party code."""
from .climate import _svp
from .climate_monitor import climate_reading

def build_vpd_chart(air, rh, leaf=None, target=None):
    # For hypothetical cells, hold the measured leaf-air difference constant.
    offset = None if leaf is None else leaf-air
    temps = sorted({air, *(float(t) for t in range(10, 41, 2))})
    humidities = sorted({rh, *(float(h) for h in range(0, 101, 10))})
    metric = "leaf_vpd_kpa" if leaf is not None else "air_vpd_kpa"
    rows = []
    for t in temps:
        cells = []
        hypothetical_leaf = None if offset is None else (leaf if t == air else t+offset)
        for h in humidities:
            if hypothetical_leaf is not None and not -40 <= hypothetical_leaf <= 70:
                cells.append({"vpd_kpa": None, "state": "unavailable"})
                continue
            ph = climate_reading(t, h, hypothetical_leaf)
            v = ph[metric]
            state = "unclassified"
            if ph["leaf_condensation_possible"]:
                state = "condensation"
            elif target is not None:
                lo, hi = target
                state = "below_target" if v < lo else "above_target" if v > hi else "within_target"
            cells.append({"vpd_kpa": v, "state": state})
        rows.append({"air_temp_c": t, "cells": cells})
    current = climate_reading(air, rh, leaf)
    target_rh = None
    if target is not None:
        lo, hi = target
        # Only evaluate an RH alternative at the measured air and leaf temperatures.
        lower = max(0.0, 100*(_svp(leaf)-hi)/_svp(air))
        upper = min(100.0, 100*(_svp(leaf)-lo)/_svp(air))
        if lower <= upper:
            target_rh = {"min_percent": lower, "max_percent": upper}
    return {"metric": metric, "leaf_air_offset_c": offset,
            "rh_percent": humidities, "rows": rows,
            "current": {"air_temp_c": air, "rh_percent": rh, "vpd_kpa": current[metric]},
            "target_kpa": list(target) if target is not None else None,
            "conditional_target_rh": target_rh,
            "assumption": "hypothetical cells hold leaf-air temperature difference constant; RH alternative holds both measured temperatures fixed",
            "field_use_approved": False, "automatic_actuator_commands": []}
