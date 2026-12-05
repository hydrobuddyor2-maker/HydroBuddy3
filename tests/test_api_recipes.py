import pytest
from fastapi.testclient import TestClient

import api.app as api_app
from horticalc.core import run_recipe
from horticalc.solver_config import SOLVER_CONFIG_DEFINITIONS


def test_yaml_filename_normalizes_route_input() -> None:
    assert api_app._yaml_filename("../secret.yml") == "secret.yml"
    assert api_app._yaml_filename("My Recipe") == "My_Recipe.yml"


def test_recipes_lists_only_shipped_reference_recipes(api_client: TestClient) -> None:
    response = api_client.get("/recipes")

    assert response.status_code == 200

    filenames = {entry["filename"] for entry in response.json()}
    assert filenames == {
        "reference_calcinit_1g_per_l.yml",
        "reference_calcinit_epso_top_1g_per_l_each.yml",
    }
    assert (
        not {
            "golden.yml",
            "green_go_12_12_36.yml",
            "mg_so4_focus.yml",
            "silicate_k_boost.yml",
            "trace_silicon_mix.yml",
            "urea_n_mix.yml",
        }
        & filenames
    )
    assert not any(name.startswith("solve_") for name in filenames)


def test_solver_target_catalog_does_not_include_recipe_or_roundtrip_files(api_client: TestClient) -> None:
    target_filenames = {entry["filename"] for entry in api_client.get("/nutrient-solutions").json()}

    assert (
        not {
            "reference_agrolution_313_1g_per_l.yml",
            "reference_calcinit_1g_per_l.yml",
            "reference_calcinit_epso_top_1g_per_l_each.yml",
        }
        & target_filenames
    )
    assert not any("roundtrip" in name.casefold() for name in target_filenames)


def test_recipe_payload_persists_fertilizers_allowed(api_client: TestClient) -> None:
    payload = {
        "name": "api_recipe_allowed_roundtrip",
        "liters": 10,
        "fertilizers": [{"name": "Calcinit", "grams": 1.5}],
        "fertilizers_allowed": ["Calcinit", "Hakaphos Rot"],
        "urea_as_nh4": False,
    }

    save_response = api_client.post("/recipes", json=payload)
    assert save_response.status_code == 200

    get_response = api_client.get("/recipes/api_recipe_allowed_roundtrip")
    assert get_response.status_code == 200
    recipe = get_response.json()
    assert recipe.get("fertilizers_allowed") == ["Calcinit", "Hakaphos Rot"]


def test_recipe_payload_persists_solver_config(api_client: TestClient) -> None:
    payload = {
        "name": "api_recipe_solver_config_roundtrip",
        "liters": 30,
        "fertilizers": [{"name": "Calcinit", "grams": 4.5}],
        "solver_config": {
            "solver_model": "hierarchical",
            "target_priorities": {
                "N_total": {"under": 1, "over": 1},
                "Ca": {"under": 2, "over": 3},
            },
            "relative_weighting": True,
            "overshoot_penalty": 1.5,
            "n_total_governor_enabled": True,
            "n_total_governor_weight": 0.05,
            "n_form_priority_weights": {"N_NO3": 3.0},
        },
    }

    save_response = api_client.post("/recipes", json=payload)
    assert save_response.status_code == 200

    get_response = api_client.get("/recipes/api_recipe_solver_config_roundtrip")
    assert get_response.status_code == 200
    recipe = get_response.json()
    assert recipe.get("solver_config") == payload["solver_config"]


def test_solver_config_schema_matches_backend_definitions(api_client: TestClient) -> None:
    response = api_client.get("/schema/solver-config")

    assert response.status_code == 200
    assert response.json() == {"definitions": list(SOLVER_CONFIG_DEFINITIONS)}


def test_recipe_save_rejects_invalid_solver_config(api_client: TestClient) -> None:
    response = api_client.post(
        "/recipes",
        json={
            "name": "invalid_solver_config",
            "solver_config": {"relative_weighting": "false"},
        },
    )

    assert response.status_code == 400
    assert response.json()["detail"] == "Invalid solver config value: relative_weighting"


def test_recipe_save_rejects_duplicate_fertilizers_allowed(api_client: TestClient) -> None:
    response = api_client.post(
        "/recipes",
        json={
            "name": "invalid_duplicate_recipe",
            "fertilizers_allowed": ["Calcinit", "Calcinit"],
        },
    )

    assert response.status_code == 400
    assert response.json()["detail"] == "fertilizers_allowed must not contain duplicates: ['Calcinit']"


def test_industrial_prepared_stock_recipe_roundtrip(api_client: TestClient) -> None:
    recipe = {"liters": 1000, "fertilizers": [{"name": "KNO₃", "grams": 100}]}
    settings = {
        "mode": "multi",
        "tanks": {
            "A": {
                "liters": 1000,
                "factor": 100,
                "prepared": {"actual_liters": 80, "available_liters": 50, "amounts_per_l": {"KNO₃": 20}},
            },
            "B": {"liters": 750, "factor": 160, "role": "micronutrient"},
        },
        "assignments": {"KNO₃": "A"},
    }
    planned = api_client.post("/stock-solutions/plan", json={"recipe": recipe, "settings": settings})
    assert planned.status_code == 200, planned.text
    original = planned.json()
    saved = api_client.post(
        "/recipes", json={"name": "industrial_prepared_roundtrip", **recipe, "stock_solution": original["settings"]}
    )
    assert saved.status_code == 200, saved.text
    loaded = api_client.get("/recipes/industrial_prepared_roundtrip")
    assert loaded.status_code == 200, loaded.text
    loaded_recipe = loaded.json()
    assert loaded_recipe["stock_solution"] == original["settings"]
    replanned = api_client.post(
        "/stock-solutions/plan", json={"recipe": recipe, "settings": loaded_recipe["stock_solution"]}
    )
    assert replanned.status_code == 200, replanned.text
    assert replanned.json()["tanks"] == original["tanks"]


@pytest.mark.parametrize("mode,count", [("direct", 0), ("ab", 2), ("multi", 12)])
def test_inline_water_recipe_preserves_injection_identity(api_client, mode, count):
    recipe = {
        "liters": 1000,
        "fertilizers": [{"name": "KNO₃", "grams": 100}],
        "water_mg_l": {"Ca": 30, "NH4": "Trace", "Mn": "<0.01"},
        "osmosis_percent": 0,
    }
    settings = {
        "schema_version": 2,
        "mode": mode,
        "tanks": {key: {"liters": 10, "factor": 100} for key in "ABCDEFGHIJKL"[:count]},
        "assignments": {"KNO₃": "A"} if count else {},
    }
    injection = {"flow_basis": "final", "flow_l_per_h": 1000}
    original = api_client.post(
        "/stock-solutions/plan", json={"recipe": recipe, "settings": settings, "injection": injection}
    )
    assert original.status_code == 200, original.text
    plan = original.json()
    saved = api_client.post(
        "/recipes", json={"name": "inline_water_" + mode, **recipe, "stock_solution": plan["settings"]}
    )
    assert saved.status_code == 200, saved.text
    loaded = api_client.get("/recipes/" + saved.json()["filename"])
    assert loaded.status_code == 200, loaded.text
    reopened = loaded.json()
    assert reopened["water_mg_l"] == recipe["water_mg_l"]
    restored = api_client.post(
        "/stock-solutions/plan",
        json={"recipe": reopened, "settings": reopened["stock_solution"], "injection": injection},
    )
    assert restored.status_code == 200, restored.text
    assert restored.json()["injection_plan"]["controller_draft"] == plan["injection_plan"]["controller_draft"]
    assert restored.json()["final_solution"] == plan["final_solution"]


def test_recipe_inline_ro_analysis_roundtrip(api_client):
    recipe = {
        "name": "inline_ro_water",
        "water_mg_l": {"Ca": 30},
        "ro_mg_per_l": {"Ca": 3},
        "osmosis_percent": 25,
    }
    saved = api_client.post("/recipes", json=recipe)
    assert saved.status_code == 200, saved.text
    loaded = api_client.get("/recipes/" + saved.json()["filename"]).json()
    for key in ("water_mg_l", "ro_mg_per_l", "osmosis_percent"):
        assert loaded[key] == recipe[key]


def test_recipe_rejects_mixed_water_sources(api_client):
    response = api_client.post(
        "/recipes", json={"name": "ambiguous_water", "water_profile": "default", "water_mg_l": {"Ca": 30}}
    )
    assert response.status_code == 400


def test_named_water_recipe_direct_api_replay(api_client):
    water = {"name": "c8_named_water", "mg_per_l": {"Ca": 37, "Mn": "<0.01"}, "osmosis_percent": 0}
    saved_water = api_client.post("/water-profiles", json=water)
    assert saved_water.status_code == 200, saved_water.text
    recipe = {"liters": 1000, "fertilizers": [{"name": "KNO₃", "grams": 100}]}
    settings = {"schema_version": 2, "mode": "direct"}
    injection = {"flow_basis": "final", "flow_l_per_h": 1000}
    url = "/stock-solutions/plan"
    original = api_client.post(
        url,
        json={"recipe": {**recipe, "water_profile_name": water["name"]}, "settings": settings, "injection": injection},
    )
    assert original.status_code == 200, original.text
    saved = api_client.post("/recipes", json={"name": "c8_named_recipe", **recipe, "water_profile": water["name"]})
    assert saved.status_code == 200, saved.text
    reopened = api_client.get("/recipes/" + saved.json()["filename"]).json()
    replay = api_client.post(url, json={"recipe": reopened, "settings": settings, "injection": injection})
    assert replay.status_code == 200, replay.text
    assert replay.json()["final_solution"] == original.json()["final_solution"]
    assert replay.json()["final_solution"]["water_elements_mg_per_l"]["Ca"] == pytest.approx(37)
    assert replay.json()["injection_plan"]["controller_draft"] == original.json()["injection_plan"]["controller_draft"]
    for extra in ({"water_profile_name": "other"}, {"water_mg_l": {"Ca": 99}}):
        response = api_client.post("/calculate", json={**reopened, **extra})
        assert response.status_code == 400


def test_named_ro_override_and_frozen_stock_water(api_client):
    water = {"name": "c8_ro", "mg_per_l": {"Ca": 40}, "osmosis_percent": 0}
    assert api_client.post("/water-profiles", json=water).status_code == 200
    recipe = {"liters": 1000, "water_profile": "c8_ro", "osmosis_percent": 50}
    settings = {"schema_version": 2, "mode": "direct"}
    original = api_client.post("/stock-solutions/plan", json={"recipe": recipe, "settings": settings})
    assert original.status_code == 200, original.text
    plan = original.json()
    assert plan["final_solution"]["water_elements_mg_per_l"]["Ca"] == pytest.approx(20)
    frozen = {"name": "c8_frozen", **recipe, "stock_solution": plan["settings"]}
    saved = api_client.post("/recipes", json=frozen)
    assert saved.status_code == 200, saved.text
    reopened = api_client.get("/recipes/" + saved.json()["filename"]).json()
    assert reopened["stock_solution"]["source_water"]["osmosis_percent"] == 50
    # Delete or edit the source reference cannot change an explicitly frozen recipe.
    reopened["water_profile"] = "missing_original_source"
    replay = api_client.post(
        "/stock-solutions/plan",
        json={"recipe": reopened, "settings": reopened["stock_solution"]},
    )
    assert replay.status_code == 200, replay.text
    assert replay.json()["final_solution"] == plan["final_solution"]


def test_cli_reads_saved_inline_water(tmp_path):
    import yaml

    path = tmp_path / "c8_inline.yml"
    path.write_text(
        yaml.safe_dump(
            {
                "liters": 1000,
                "fertilizers": [],
                "water_mg_l": {"Ca": 40},
                "ro_mg_per_l": {"Ca": 8},
                "osmosis_percent": 25,
            }
        ),
        encoding="utf-8",
    )
    assert run_recipe(path)["water_elements_mg_per_l"]["Ca"] == pytest.approx(32)
