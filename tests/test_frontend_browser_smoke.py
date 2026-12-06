from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import time
from pathlib import Path
from urllib.request import urlopen

import pytest

ROOT = Path(__file__).resolve().parents[1]
SESSION_TOKEN = "t" * 43


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _wait_for_server(url: str) -> None:
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        try:
            with urlopen(f"{url}/health", timeout=1) as response:
                if response.status == 200:
                    return
        except OSError:
            time.sleep(0.1)
    raise AssertionError("Timed out waiting for the frontend test server")


@pytest.mark.skipif(shutil.which("node") is None, reason="Node.js is required")
@pytest.mark.parametrize(
    "smoke_script,legacy",
    [
        ("frontend_smoke.cjs", True),
        ("state_smoke.cjs", True),
        ("greenhouse_catalogue_smoke.cjs", False),
        ("science_workspace_smoke.cjs", False),
        ("manual_acid_smoke.cjs", False),
        ("step07_lab_smoke.cjs", False),
        ("browser_catalogue_migration_smoke.cjs", False),
    ],
)
def test_frontend_workflows_execute_without_browser_errors(
    isolated_app_root: Path, smoke_script: str, legacy: bool, request: pytest.FixtureRequest
) -> None:
    if legacy:
        request.getfixturevalue("legacy_catalogue")
    assert (ROOT / "node_modules" / "playwright").exists() or os.environ.get("NODE_PATH"), (
        "Run npm ci to install the Playwright browser test dependency"
    )

    port = _free_port()
    shutil.copytree(ROOT / "frontend", isolated_app_root / "frontend")
    url = f"http://127.0.0.1:{port}"
    server_environment = {
        **os.environ,
        "HORTICALC_TEST_DISABLE_SOLVER_HISTORY": "1",
        "HORTICALC_SESSION_TOKEN": SESSION_TOKEN,
    }
    server = subprocess.Popen(
        [
            os.fspath(Path(os.sys.executable)),
            "-c",
            "import sys; from pathlib import Path; from horticalc import paths; "
            "paths.app_root = lambda: Path(sys.argv[1]); import uvicorn; "
            "uvicorn.run('api.app:app', host='127.0.0.1', port=int(sys.argv[2]))",
            str(isolated_app_root),
            str(port),
        ],
        cwd=ROOT,
        env=server_environment,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    wired_recipe = isolated_app_root.parent / "browser-wired-recipe.json"
    try:
        _wait_for_server(url)
        environment = {**os.environ, "HORTICALC_TEST_URL": f"{url}/?session={SESSION_TOKEN}"}
        if smoke_script == "step07_lab_smoke.cjs":
            from tests.test_agrinest_yara_soil import PROFILE, WATER

            environment["HORTICALC_TEST_WIRED_RECIPE"] = str(wired_recipe)
            environment["HORTICALC_TEST_LAB"] = json.dumps(
                {"water": {**WATER, "NH4": "Trace", "Mn": "<0.01"}, "profile": PROFILE}
            )
        result = subprocess.run(
            ["node", os.fspath(ROOT / "scripts" / smoke_script)], cwd=ROOT, env=environment, check=False, timeout=120
        )
        assert result.returncode == 0
    finally:
        server.terminate()
        server.wait(timeout=5)

    if smoke_script == "step07_lab_smoke.cjs":
        from tests.test_wired_plc_simulation import assert_browser_recipe_reaches_virtual_plc

        assert_browser_recipe_reaches_virtual_plc(
            request.getfixturevalue("api_client"),
            wired_recipe.parent,
            json.loads(wired_recipe.read_text(encoding="utf-8")),
        )
