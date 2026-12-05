"""Verify that listing profiles does not repeatedly reload the same bank."""

from horticalc import data_io, paths


def test_target_only_profile_needs_no_fertilizer_bank(isolated_app_root, monkeypatch):
    path = paths.user_nutrient_solutions_dir(isolated_app_root) / "target.yml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("name: Pure target\ntargets_mg_per_l: {K: 100}\n", encoding="utf-8")

    def unexpected_read(_root):
        raise AssertionError("Target-only profile has no fertilizer references")

    monkeypatch.setattr(data_io, "_load_resource_catalogue", unexpected_read)
    assert data_io.load_nutrient_solution_data(path)["targets_mg_per_l"] == {"K": 100}


def test_resource_listing_validates_bank_once_and_reloads_next_request(api_client, isolated_app_root, monkeypatch):
    directory = paths.user_nutrient_solutions_dir(isolated_app_root)
    for index in range(3):
        (directory / f"migration-{index}.yml").write_text(
            f"name: Migration {index}\ntargets_mg_per_l: {{K: 100}}\nfertilizers_allowed: [KNO₃]\n",
            encoding="utf-8",
        )
    bank_path = paths.shipped_fertilizers_path(isolated_app_root)
    original = data_io._load_fertilizer_csv
    reads = []

    def counted(path, **kwargs):
        if path == bank_path:
            reads.append(path)
        return original(path, **kwargs)

    monkeypatch.setattr(data_io, "_load_fertilizer_csv", counted)
    for expected_reads in (1, 2):
        response = api_client.get("/nutrient-solutions")
        assert response.status_code == 200, response.text
        assert {f"migration-{index}.yml" for index in range(3)} <= {row["filename"] for row in response.json()}
        assert len(reads) == expected_reads
    identifier = original(bank_path)["KNO₃"].catalogue_id
    assert identifier is not None
    for index in range(3):
        path = directory / f"migration-{index}.yml"
        assert data_io.safe_load_yaml(path.read_text(encoding="utf-8"))["fertilizers_allowed"] == [identifier]
        assert path.with_suffix(".yml.legacy-backup").exists()
        assert data_io.load_nutrient_solution_data(path)["fertilizers_allowed"] == ["KNO₃"]


def test_legacy_listing_also_reads_bank_once(legacy_api_client, isolated_app_root, monkeypatch):
    directory = paths.user_nutrient_solutions_dir(isolated_app_root)
    for index in range(3):
        (directory / f"legacy-{index}.yml").write_text(
            f"name: Legacy {index}\ntargets_mg_per_l: {{K: 100}}\nfertilizers_allowed: [KNO₃]\n",
            encoding="utf-8",
        )
    bank_path = paths.shipped_fertilizers_path(isolated_app_root)
    original = data_io._load_fertilizer_csv
    reads = []

    def counted(path, **kwargs):
        if path == bank_path:
            reads.append(path)
        return original(path, **kwargs)

    monkeypatch.setattr(data_io, "_load_fertilizer_csv", counted)
    response = legacy_api_client.get("/nutrient-solutions")
    assert response.status_code == 200, response.text
    assert len(reads) == 1
    assert {f"legacy-{index}.yml" for index in range(3)} <= {row["filename"] for row in response.json()}
    for index in range(3):
        path = directory / f"legacy-{index}.yml"
        assert data_io.safe_load_yaml(path.read_text(encoding="utf-8"))["fertilizers_allowed"] == ["KNO₃"]
        assert not path.with_suffix(".yml.legacy-backup").exists()
