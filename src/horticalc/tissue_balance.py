"""Reference-based DRIS (Beaufils) and CND (centered log ratios).

DRIS norms: doi:10.3390/agronomy11050837, table 2.
Function: doi:10.3390/horticulturae10060561, 1000/CV variant.
CND norms: doi:10.56369/tsaes.1091, preliminary reference.
Indices are relative imbalance, not absolute deficiency or toxicity diagnoses.
"""

from math import isfinite, log

from horticalc.plant_tissue import MACRO


def balance_dris(composition, norms):
    pairs = norms["ratios"]
    keys = sorted({key for pair in pairs for key in pair.split("/")})
    unavailable = {"available": False, "reason": "positiveAssaysRequired", "required": keys}
    if any(composition.get(key) is None or composition[key] <= 0 for key in keys):
        return unavailable
    contributions = {key: [] for key in keys}
    for pair, (mean, cv) in pairs.items():
        a, b = pair.split("/")
        ratio = composition[a] / composition[b]
        if not isfinite(ratio) or ratio <= 0:
            return unavailable
        relative = ratio / mean
        if not isfinite(relative) or relative <= 0:
            return unavailable
        score = (relative - 1 if relative >= 1 else 1 - 1 / relative) * 1000 / cv
        if not isfinite(score):
            return unavailable
        contributions[a].append(score)
        contributions[b].append(-score)
    # The published complete pair set gives each nutrient the same number of terms.
    indices = {key: sum(value / len(values) for value in values) for key, values in contributions.items()}
    nbi = sum(abs(value) for value in indices.values())
    if not isfinite(nbi):
        return unavailable
    return {
        "available": True,
        "indices": indices,
        "nbi": nbi,
        "ranking": sorted(indices, key=indices.get),
        "source": norms["source"],
        "method": norms["method"],
    }


def balance_cnd(composition, norms):
    keys = [key for key in norms["norms"] if key != "R"]
    unavailable = {"available": False, "reason": "positiveAssaysRequired", "required": keys}
    if any(composition.get(key) is None or composition[key] <= 0 for key in keys):
        return unavailable
    values = {key: composition[key] / (1 if key in MACRO else 10_000) for key in keys}
    values["R"] = 100 - sum(values.values())
    if any(value <= 0 for value in values.values()):
        return unavailable
    center = sum(log(value) for value in values.values()) / len(values)
    indices = {key: (log(values[key]) - center - mean) / sd for key, (mean, sd) in norms["norms"].items()}
    return {
        "available": True,
        "indices": indices,
        "distance_squared": sum(value**2 for value in indices.values()),
        "ranking": sorted(keys, key=indices.get),
        "source": norms["source"],
        "method": norms["method"],
        "preliminary": True,
    }
