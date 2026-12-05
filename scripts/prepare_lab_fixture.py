"""Shared analytical fixtures for independent P53 comparisons and platform tests."""

import argparse
import csv
import json
from pathlib import Path

parser = argparse.ArgumentParser()
parser.add_argument("--lab", choices=("21666", "20885"), default="21666")
lab = parser.parse_args().lab
ROOT = Path(__file__).resolve().parents[1]
profile = json.loads((ROOT / "data/nutrient_solutions/AGR001_Yara2026_p53_Base.yml").read_text())
targets = profile["targets_mg_per_l"]
# Elemental basis identical to Horticalc lab run. HCO3 and CO3 are
# metadata outside FlahaX recommend's nutrient-only input contract.
water = {
    "Ca": 30,
    "Mg": 14.4,
    "Na": 57.5,
    "Cl": 46.2,
    "S": 125 * 32.065 / 96.0626,
    "N_NO3": 3.9,
    "P": 0.01,
    "K": 2.3,
    "Fe": 0.012,
    "Zn": 0.017,
    "Cu": 0.003,
    "B": 0.60,
}
names = [
    "Yara Tera CALCINIT",
    "Kaliumnitrat Multi-K RECI 13,5 - 0 - 46,5",
    "Haifa Monokaliumphosphat MKP",
    "Haifa MAG Magnesiumnitrat 11-0-0+16MgO",
    "K+S EPSO Top Bittersalz 16-39",
    "Haifa SOP Bio Kaliumsulfat wasserlöslich 0-0-52",
    "Biolchim Eisenchelat Fe EDTA 13%",
    "MnSO₄·H₂O",
    "ZnSO₄·7H₂O",
    "CuSO₄·5H₂O",
    "H₃BO₃",
    "Yara Tera KRISTA MAP",
]
if lab == "20885":
    # Existing owner-supplied 20885 fixture from the old comparison workflow.
    # NH4 was not quantified in that input; do not borrow 21666's trace label.
    water = {
        "Ca": 60,
        "Mg": 31.2,
        "Na": 131,
        "Cl": 188,
        "S": 202 * 32.065 / 96.0626,
        "N_NO3": 0.28,
        "P": 0.002,
        "K": 3.4,
        "Fe": 0.120,
        "Zn": 0.059,
        "Mn": 0.004,
        "Cu": 0.009,
        "B": 0.49,
    }
    names.append("NH₄NO₃")  # MAP is already present exactly once.
conversion = {
    "NO3": ("N_NO3", 1),
    "NH4": ("N_NH4", 1),
    "UREA": ("N_UREA", 1),
    "P2O5": ("P", 2 * 30.973762 / 141.9445),
    "K2O": ("K", 2 * 39.0983 / 94.196),
    "CaO": ("Ca", 40.078 / 56.0774),
    "MgO": ("Mg", 24.305 / 40.3044),
    "Na2O": ("Na", 2 * 22.98976928 / 61.97894),
    "SO4": ("S", 32.065 / 96.0626),
    **{e: (e, 1) for e in ("Fe", "Mn", "Zn", "Cu", "B", "Mo", "Cl")},
}
with (ROOT / "data/fertilizers.csv").open(encoding="utf-8-sig", newline="") as f:
    bank = {r["Düngername"]: r for r in csv.DictReader(f)}
products = []
for i, name in enumerate(names):
    row = bank[name]
    assert float(row["Liquid"] or 0) == 0 and float(row["Gewicht"] or 1) == 1
    elements = {
        sym: float(row[col]) * 100 * ratio for col, (sym, ratio) in conversion.items() if float(row[col] or 0) > 0
    }
    # Assay-only records, not invented chemical identities. The exact same
    # percentages as the prior test; chemistry/counterion inference not claimed.
    products.append(
        {
            "id": f"comparison-{i}",
            "name": name,
            "formula": "",
            "elements": elements,
            "analysisBasis": "Horticalc CSV assay",
        }
    )
assert len(products) == (13 if lab == "20885" else 12)
assert len({p["name"] for p in products}) == len(products)
water_raw = {k: v for k, v in water.items() if k not in {"S", "N_NO3"}}
if lab == "20885":
    water_raw.update(SO4=202.0, NO3=0.28 * 62.0049 / 14.0067, HCO3=73.2, CO3=0.0)
    metadata = {
        "lab": "20885",
        "pH": 7.15,
        "EC": 0.97,
        "HCO3": 73.2,
        "CO3": 0,
        "Mn": 0.004,
        "osmosis_percent": 0,
        "reference_water_policy": "known elemental inventory only; unquantified NH4 omitted",
    }
else:
    water_raw.update(SO4=125.0, NO3=3.9 * 62.0049 / 14.0067, HCO3=73.2, CO3=0.0, NH4="Trace", Mn="<0.01")
    metadata = {
        "pH": 6,
        "EC": 0.48,
        "HCO3": 73.2,
        "CO3": 0,
        "NH3-N": "trace",
        "Mn": "<0.01",
        "osmosis_percent": 0,
        "reference_water_policy": "known elemental inventory only; unquantified NH4/Mn omitted, not measured zero",
    }
print(
    json.dumps(
        {
            "profile": profile,
            "water": water,
            "water_raw": water_raw,
            "products": products,
            "liters": 1000,
            "metadata": metadata,
        },
        ensure_ascii=False,
    )
)
