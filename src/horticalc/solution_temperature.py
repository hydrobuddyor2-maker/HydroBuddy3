"""Temperature corrections for the existing FlahaX aqueous reaction set."""

import json
import math
from functools import lru_cache
from importlib.resources import files

TEMPERATURE_MIN_C = 5.0
TEMPERATURE_MAX_C = 45.0


@lru_cache(maxsize=1)
def reaction_enthalpies():
    return json.loads(files(__package__).joinpath("chemistry_temperature.json").read_text(encoding="utf-8"))


def temperature_supported(temperature_c):
    return (
        isinstance(temperature_c, (int, float))
        and not isinstance(temperature_c, bool)
        and TEMPERATURE_MIN_C <= temperature_c <= TEMPERATURE_MAX_C
    )


def corrected_beta(beta_25, delta_h_kj_per_mol, temperature_c):
    """Constant-enthalpy Van't Hoff expression (USGS PHREEQC input conventions)."""
    return beta_25 + (
        1000 * delta_h_kj_per_mol / (8.314462618 * math.log(10)) * (1 / 298.15 - 1 / (temperature_c + 273.15))
    )


def davies_a(temperature_c):
    """Relative temperature scaling from the water osmotic limiting slope.

    J. Chem. Soc., Faraday Trans. 1, 1980, 76, 1911, DOI: 10.1039/F19807601911.
    The osmotic and activity limiting slopes are proportional; normalize at
    the existing model's 0.509 at 25 C, preserving the pinned baseline.
    This is a low ionic-strength approximation, not a Pitzer model.
    """

    def osmotic_slope(kelvin):
        ratio = kelvin / 100
        return -16.39023 + 261.3371 / kelvin + 3.3689633 * math.log(kelvin) - 1.437167 * ratio + 0.111995 * ratio**2

    if temperature_c == 25:
        return 0.509
    return 0.509 * osmotic_slope(temperature_c + 273.15) / osmotic_slope(298.15)
