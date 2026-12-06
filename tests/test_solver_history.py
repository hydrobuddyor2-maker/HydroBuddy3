from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import api.app as api_app
from horticalc import paths
from horticalc.solver_history import (
    SOLVER_HISTORY_SCHEMA_VERSION,
    SolverHistoryReadError,
    accept_solver_snapshot,
    append_solver_history,
    clear_solver_history,
    load_solver_history,
    set_solver_history_pinned,
    solver_history_entry,
    solver_history_summaries,
    trim_solver_history,
)


def _entry(entry_id: str, created_at: str) -> dict:
    return {
        "schema_version": SOLVER_HISTORY_SCHEMA_VERSION,
        "id": entry_id,
        "created_at": created_at,
        "setup": {"liters": 10},
        "result": {
            "liters": 10,
            "solver_model": "mass_nnls",
            "targets_mg_per_l": {"N_total": 100, "P": 20, "K": 150},
            "fertilizers": [{"name": "A", "grams": 1}],
        },
    }


def test_history_retention_order_detail_and_clear(tmp_path: Path) -> None:
    history_path = tmp_path / "solver_history.jsonl"
    append_solver_history(history_path, _entry("first", "2026-01-01T00:00:00+00:00"), 2)
    append_solver_history(history_path, _entry("second", "2026-01-02T00:00:00+00:00"), 2)
    append_solver_history(history_path, _entry("third", "2026-01-03T00:00:00+00:00"), 2)

    assert [entry["id"] for entry in load_solver_history(history_path)] == ["second", "third"]
    assert [entry["id"] for entry in solver_history_summaries(history_path)] == ["third", "second"]
    assert solver_history_entry(history_path, "second")["created_at"] == "2026-01-02T00:00:00+00:00"
    assert solver_history_entry(history_path, "missing") is None

    clear_solver_history(history_path)
    assert load_solver_history(history_path) == []
    assert not history_path.exists()


def test_history_reads_valid_lines_but_refuses_to_rewrite_corrupt_history(tmp_path: Path, caplog) -> None:
    history_path = tmp_path / "solver_history.jsonl"
    history_path.write_text(
        json.dumps(_entry("valid", "2026-01-01T00:00:00+00:00")) + "\n{broken\n{}\n",
        encoding="utf-8",
    )

    assert [entry["id"] for entry in load_solver_history(history_path)] == ["valid"]
    assert "Skipping invalid solver history" in caplog.text
    original = history_path.read_bytes()
    operations = [
        lambda: trim_solver_history(history_path, 0),
        lambda: append_solver_history(history_path, _entry("new", "2026-01-02T00:00:00+00:00"), 2),
        lambda: clear_solver_history(history_path),
        lambda: set_solver_history_pinned(history_path, "valid", True, 2),
        lambda: accept_solver_snapshot(history_path, "valid", "x", "review", "now"),
    ]
    for operation in operations:
        with pytest.raises(SolverHistoryReadError, match="original file preserved"):
            operation()
        assert history_path.read_bytes() == original


def test_history_read_failure_does_not_replace_existing_file(tmp_path: Path, monkeypatch) -> None:
    history_path = tmp_path / "solver_history.jsonl"
    append_solver_history(history_path, _entry("valid", "2026-01-01T00:00:00+00:00"), 2)
    original = history_path.read_bytes()

    def fail_read(*_args, **_kwargs):
        raise PermissionError("temporarily unavailable")

    with monkeypatch.context() as patch:
        patch.setattr(Path, "read_text", fail_read)
        with pytest.raises(SolverHistoryReadError, match="original file preserved"):
            append_solver_history(history_path, _entry("new", "2026-01-02T00:00:00+00:00"), 2)
        with pytest.raises(SolverHistoryReadError, match="original file preserved"):
            clear_solver_history(history_path)
    assert history_path.read_bytes() == original


def test_pinned_history_is_sorted_first_and_excluded_from_retention(tmp_path: Path) -> None:
    history_path = tmp_path / "solver_history.jsonl"
    append_solver_history(history_path, _entry("first", "2026-01-01T00:00:00+00:00"), 2)
    append_solver_history(history_path, _entry("second", "2026-01-02T00:00:00+00:00"), 2)
    assert set_solver_history_pinned(history_path, "first", True, 2)

    append_solver_history(history_path, _entry("third", "2026-01-03T00:00:00+00:00"), 2)

    assert [entry["id"] for entry in load_solver_history(history_path)] == ["first", "second", "third"]
    summaries = solver_history_summaries(history_path)
    assert [entry["id"] for entry in summaries] == ["first", "third", "second"]
    assert summaries[0]["pinned"] is True
    assert all(entry["pinned"] is False for entry in summaries[1:])

    assert trim_solver_history(history_path, 1) == 2
    assert [entry["id"] for entry in load_solver_history(history_path)] == ["first", "third"]
    assert clear_solver_history(history_path) == 1
    assert [entry["id"] for entry in load_solver_history(history_path)] == ["first"]
    assert trim_solver_history(history_path, 0) == 1
    append_solver_history(history_path, _entry("ignored", "2026-01-04T00:00:00+00:00"), 0)
    assert [entry["id"] for entry in load_solver_history(history_path)] == ["first"]
    assert set_solver_history_pinned(history_path, "first", False, 0)
    assert not history_path.exists()


def test_setting_pin_rejects_unknown_history_entry(tmp_path: Path) -> None:
    history_path = tmp_path / "solver_history.jsonl"
    append_solver_history(history_path, _entry("known", "2026-01-01T00:00:00+00:00"), 2)

    assert not set_solver_history_pinned(history_path, "missing", True, 2)


@pytest.mark.parametrize(
    ("client_fixture", "fertilizer_name"),
    [("legacy_api_client", "Compo Basfoliar Top-N SL"), ("api_client", "KNO₃")],
    ids=["historical", "active"],
)
def test_solver_history_api_records_success_and_exposes_routes(
    request, client_fixture, fertilizer_name, monkeypatch, tmp_path: Path
) -> None:
    api_client = request.getfixturevalue(client_fixture)
    api_app._ensure_initialized()
    layout = api_app._portable_layout()
    monkeypatch.setattr(paths, "app_root", lambda: tmp_path)
    monkeypatch.setattr(api_app, "PORTABLE_LAYOUT", replace(layout, root=tmp_path, user=tmp_path / "user"))
    assert api_client.put("/preferences", json={"solver_history_limit": 1000}).status_code == 200

    uncertainty = {
        "solid_weighing_error_g": 0.1,
        "liquid_dosing_error_ml": 0,
        "volume_error_liters": 0.25,
        "water_relative_error": 0.05,
    }
    failed = api_client.post("/solve", json={"targets": {"INVALID": 1}})
    successful = api_client.post(
        "/solve",
        json={
            "liters": 10,
            "targets": {"N_total": 20},
            "water_profile": {"mg_per_l": {"Ca": 5}, "osmosis_percent": 10},
            "fertilizers_allowed": [fertilizer_name],
            "solver_config": {"solver_model": "mass_nnls"},
            "inventory_uncertainty": uncertainty,
        },
    )

    assert failed.status_code == 400
    assert successful.status_code == 200
    listing = api_client.get("/solver-history")
    assert listing.status_code == 200
    assert listing.json()["limit"] == 1000
    assert len(listing.json()["entries"]) == 1
    assert listing.json()["entries"][0]["pinned"] is False

    entry_id = listing.json()["entries"][0]["id"]
    detail = api_client.get(f"/solver-history/{entry_id}")
    assert detail.status_code == 200
    assert detail.json()["setup"]["water_profile"]["mg_per_l"] == {"Ca": 5.0}
    assert detail.json()["setup"]["inventory_uncertainty"] == uncertainty
    assert detail.json()["result"] == successful.json()
    assert "inventory_uncertainty" in successful.json()["nutrient_diagnostics"]
    assert detail.json()["calculation"]["ec"]
    assert detail.json()["pinned"] is False

    archive_name = detail.json()["setup"]["fertilizers_allowed"][0]
    assert detail.json()["restore_evidence"] == {"status": "matched", "materials": []}
    original = api_app.FERTILIZERS[archive_name]
    monkeypatch.setitem(
        api_app.FERTILIZERS, archive_name, replace(original, weight_factor=original.weight_factor * 1.1)
    )
    after = api_client.get(f"/solver-history/{entry_id}")
    assert after.status_code == 200
    assert after.json()["restore_evidence"] == {"status": "changed", "materials": [archive_name]}
    assert after.json()["snapshot"] == detail.json()["snapshot"]

    assert api_client.delete("/solver-history").status_code == 200
    assert api_client.get("/solver-history").json()["entries"] == []


def test_solver_history_api_pins_and_preserves_entry_on_clear(
    api_client: TestClient, monkeypatch, tmp_path: Path
) -> None:
    api_app._ensure_initialized()
    layout = api_app._portable_layout()
    monkeypatch.setattr(paths, "app_root", lambda: tmp_path)
    monkeypatch.setattr(api_app, "PORTABLE_LAYOUT", replace(layout, root=tmp_path, user=tmp_path / "user"))
    history_path = api_app._solver_history_path()
    append_solver_history(history_path, _entry("keep", "2026-01-01T00:00:00+00:00"), 1000)
    append_solver_history(history_path, _entry("remove", "2026-01-02T00:00:00+00:00"), 1000)
    pinned = api_client.put("/solver-history/keep", json={"pinned": True})

    assert pinned.status_code == 200
    assert pinned.json() == {"status": "ok", "pinned": True}
    assert api_client.put("/solver-history/missing", json={"pinned": True}).status_code == 404
    assert api_client.get("/solver-history/keep").json()["pinned"] is True
    assert api_client.delete("/solver-history").status_code == 200
    assert [entry["id"] for entry in api_client.get("/solver-history").json()["entries"]] == ["keep"]


def test_history_limit_preference_trims_immediately(api_client: TestClient, monkeypatch, tmp_path: Path) -> None:
    api_app._ensure_initialized()
    layout = api_app._portable_layout()
    monkeypatch.setattr(paths, "app_root", lambda: tmp_path)
    monkeypatch.setattr(api_app, "PORTABLE_LAYOUT", replace(layout, root=tmp_path, user=tmp_path / "user"))
    history_path = api_app._solver_history_path()
    append_solver_history(history_path, _entry("first", "2026-01-01T00:00:00+00:00"), 1000)
    append_solver_history(history_path, _entry("second", "2026-01-02T00:00:00+00:00"), 1000)

    assert api_client.put("/preferences", json={"solver_history_limit": 1}).status_code == 200
    assert [entry["id"] for entry in load_solver_history(history_path)] == ["second"]
    assert api_client.put("/preferences", json={"solver_history_limit": 0}).status_code == 200
    assert not history_path.exists()
    assert api_client.put("/preferences", json={"solver_history_limit": 10001}).status_code == 422


@pytest.mark.parametrize(
    ("client_fixture", "fertilizer_name"),
    [("legacy_api_client", "Compo Basfoliar Top-N SL"), ("api_client", "KNO₃")],
    ids=["historical", "active"],
)
def test_history_write_failure_does_not_fail_successful_solve(
    request, client_fixture, fertilizer_name, monkeypatch
) -> None:
    api_client = request.getfixturevalue(client_fixture)
    api_app._ensure_initialized()

    def fail_write(*_args, **_kwargs):
        raise OSError("disk unavailable")

    monkeypatch.setattr(api_app, "_effective_solver_history_limit", lambda *_args, **_kwargs: 1000)
    monkeypatch.setattr(api_app, "append_solver_history", fail_write)
    response = api_client.post(
        "/solve",
        json={
            "targets": {"N_total": 20},
            "water_profile": {"mg_per_l": {}, "osmosis_percent": 0},
            "fertilizers_allowed": [fertilizer_name],
            "solver_config": {"solver_model": "mass_nnls"},
        },
    )

    assert response.status_code == 200
    assert response.json()["solver_model"] == "mass_nnls"


def test_solver_versions_bind_review_to_exact_doses_and_compare_inputs(api_client):
    payload = {
        "liters": 1000,
        "targets": {"K": 100, "Ca": 50, "Mg": 25},
        "water_profile": {"mg_per_l": {"K": 2, "Ca": 30, "Mg": 14.4}},
        "fertilizers_allowed": ["Yara Tera CALCINIT", "KNO₃", "MgSO₄·7H₂O"],
    }
    first = api_client.post("/solve", json=payload)
    second = api_client.post("/solve", json={**payload, "targets": {**payload["targets"], "K": 110}})
    assert first.status_code == second.status_code == 200, (first.text, second.text)
    diagnostics = first.json()["nutrient_diagnostics"]
    assert diagnostics["nutrient_ratios"]["calcium_magnesium"]["target"] == 2
    assert diagnostics["nutrient_ratios"]["nitrate_ammonium"]["final"] is None
    after, before = api_client.get("/solver-history").json()["entries"]
    endpoint = f"/solver-history/{before['id']}"
    assert (
        api_client.post(
            endpoint + "/accept", json={"fingerprint": after["fingerprint"], "reason": "Reviewed"}
        ).status_code
        == 409
    )
    accepted = api_client.post(endpoint + "/accept", json={"fingerprint": before["fingerprint"], "reason": "Reviewed"})
    assert accepted.status_code == 200, accepted.text
    saved = api_client.get(endpoint).json()
    assert saved["acceptance"]["fingerprint"] == before["fingerprint"]
    assert saved["snapshot"]["fertilizer_assays"]["KNO₃"]["comp"]
    compared = api_client.get(endpoint + "/compare/" + after["id"]).json()
    assert {"path": ["setup", "targets", "K"], "before": 100, "after": 110} in compared["changes"]


def test_history_preserves_manual_acid_review_and_rebuilds_same_settings(api_client, monkeypatch, tmp_path):
    api_app._ensure_initialized()
    layout = api_app._portable_layout()
    monkeypatch.setattr(paths, "app_root", lambda: tmp_path)
    monkeypatch.setattr(api_app, "PORTABLE_LAYOUT", replace(layout, root=tmp_path, user=tmp_path / "user"))
    assert api_client.put("/preferences", json={"solver_history_limit": 1000}).status_code == 200
    settings = {
        "mode": "direct",
        "carrier_temperature": {
            "chemistry_evidence": {"measured_ph": 7.5, "alkalinity_mg_l_as_caco3": 120},
        },
        "irrigation_acid": {
            "chemical": "HNO3",
            "concentration_wt_percent": 38,
            "density_g_ml": 1.2335,
            "target_ph": 7.5,
        },
    }
    request = {
        "liters": 1000,
        "targets": {"K": 100},
        "water_profile": {"mg_per_l": {"K": 0, "NO3": 0, "NH4": 0, "CaCO3": 120}},
        "fertilizers_allowed": ["KNO₃"],
        "stock_settings": settings,
    }
    solved = api_client.post("/solve", json=request)
    assert solved.status_code == 200, solved.text
    entry_id = api_client.get("/solver-history").json()["entries"][0]["id"]
    saved = api_client.get(f"/solver-history/{entry_id}").json()
    assert saved["setup"]["stock_settings"]["irrigation_acid"]["target_ph"] == 7.5
    assert saved["snapshot"]["setup"]["stock_settings"] == saved["setup"]["stock_settings"]
    assert saved["result"]["delivery_plan"] == solved.json()["delivery_plan"]
    assert saved["result"]["delivery_checks"] == solved.json()["delivery_checks"]
    rebuilt = api_client.post("/solve", json=saved["setup"])
    assert rebuilt.status_code == 200, rebuilt.text
    assert rebuilt.json()["delivery_plan"] == solved.json()["delivery_plan"]
