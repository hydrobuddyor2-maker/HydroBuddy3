from math import log

import pytest

from horticalc.tissue_diagnosis import DiagnosisRequest, diagnose


def request(reference_id, composition, **kwargs):
    return DiagnosisRequest(
        reference_id=reference_id,
        composition=composition,
        sample_matches_reference=True,
        possible_spray_contamination=False,
        **kwargs,
    )


def test_signed_deviation_and_toxicity_priority():
    out = diagnose(request("cucumber_flower", {"N": 1.0, "K": 5.5, "P": 0.5, "B": 101.0}))
    rows = {row["element"]: row for row in out["rows"]}
    assert rows["N"]["deviation_percent"] == pytest.approx(-60)
    assert rows["K"]["deviation_percent"] == pytest.approx(37.5)
    assert rows["P"]["deviation_percent"] == 0
    assert rows["Fe"]["deviation_percent"] is None
    assert out["priorities"][0] == "B"
    assert rows["B"]["action"] == "reviewExcess"
    assert rows["K"]["priority"] > rows["N"]["priority"]


@pytest.mark.parametrize("reference_id", ["spain_fl", "spain_ft", "spain_fd", "spain_hv"])
def test_dris_is_relative_and_scale_invariant(reference_id):
    values = {"N": 4.0, "P": 0.3, "K": 4.0, "Ca": 1.5, "Mg": 0.6}
    first = diagnose(request(reference_id, values))["dris"]
    second = diagnose(request(reference_id, {key: value * 2 for key, value in values.items()}))["dris"]
    assert first["available"]
    assert sum(first["indices"].values()) == pytest.approx(0, abs=1e-10)
    assert first["indices"] == pytest.approx(second["indices"])
    assert first["nbi"] == pytest.approx(sum(abs(value) for value in first["indices"].values()))
    assert not diagnose(request(reference_id, {"N": 4.0}))["dris"]["available"]


def test_cnd_context_and_units():
    values = {"N": 4.588, "P": 0.416, "K": 4.969, "Ca": 1.998, "Mg": 0.659, "Fe": 90.0, "Cu": 10.0, "Mn": 160.0}
    out = diagnose(request("triple4_fl", values, cultivar="Triple 4"))
    assert out["cnd"]["available"] and out["cnd"]["preliminary"]
    parts = [4.588, 0.416, 4.969, 1.998, 0.659, 0.009, 0.001, 0.016]
    parts.append(100 - sum(parts))
    center = sum(log(value) for value in parts) / 9
    assert out["cnd"]["indices"]["N"] == pytest.approx((log(parts[0]) - center - 2.51) / 0.17)
    assert out["cnd"]["distance_squared"] >= 0
    with pytest.raises(ValueError, match="Cultivar"):
        diagnose(request("triple4_fl", values, cultivar="other"))
    with pytest.raises(ValueError, match="organ"):
        diagnose(request("triple4_fl", values, cultivar="Triple 4", organ="petiole"))
    assert not diagnose(request("triple4_fl", {"N": 4.0}, cultivar="Triple 4"))["cnd"]["available"]
