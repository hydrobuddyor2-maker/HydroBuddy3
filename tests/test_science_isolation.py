"""Guard the independent scientific tools against inter-module coupling."""

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_plant_tissue_has_only_opt_in_read_only_context():
    ui = (ROOT / "frontend/app/plant_tissue.js").read_text(encoding="utf-8")
    main = (ROOT / "frontend/app/main.js").read_text(encoding="utf-8")
    html = (ROOT / "frontend/index.html").read_text(encoding="utf-8")
    assert "tissueApply" not in ui + html
    assert "onApply" not in ui
    assert "mountPlantTissue({ api, i18n, onNutritionContext: solver.setTissueContext });" in main
    assert "linkEnabled.checked = false" in ui
    assert 'id="tissueNutritionEnabled" type="checkbox"' in html
    assert 'id="tissueNutritionEnabled" type="checkbox" checked' not in html
    assert "applyNutrientSolution" not in ui
    assert "runSolve" not in ui
    assert "/solve" not in ui
    assert "/soil-test" not in ui
    assert "/climate/" not in ui


def test_soil_has_only_opt_in_read_only_context():
    ui = (ROOT / "frontend/app/science_modules.js").read_text(encoding="utf-8")
    main = (ROOT / "frontend/app/main.js").read_text(encoding="utf-8")
    html = (ROOT / "frontend/index.html").read_text(encoding="utf-8")
    assert "mountScienceModules({ api, i18n, onNutritionContext: solver.setSoilContext });" in main
    assert "linkEnabled.checked = false" in ui
    assert 'id="soilNutritionEnabled" type="checkbox"' in html
    assert 'id="soilNutritionEnabled" type="checkbox" checked' not in html
    assert "/solve" not in ui
    assert "applyNutrientSolution" not in ui
    assert "runSolve" not in ui
    for panel in ("plantTissueDialog", "soilTestDialog"):
        assert html.count(f'id="{panel}"') == 1
        assert f'<dialog id="{panel}"' not in html


def test_import_boundaries():
    folders = ROOT / "src/horticalc/science_reference"
    sources = {
        "soil": list(folders.glob("soil_*.py")),
        "climate": list((folders / "climate_core").glob("*.py")),
        "tissue": [
            ROOT / "src/horticalc" / name for name in ("plant_tissue.py", "tissue_diagnosis.py", "tissue_balance.py")
        ],
    }
    blocked = {
        "soil": (
            "climate_core",
            "plant_tissue",
            "tissue_diagnosis",
            "tissue_balance",
            "horticalc.core",
            "horticalc.solver",
        ),
        "climate": (
            "soil_",
            "plant_tissue",
            "tissue_diagnosis",
            "tissue_balance",
            "horticalc.core",
            "horticalc.solver",
        ),
        "tissue": ("soil_", "climate_core", "horticalc.core", "horticalc.solver"),
    }
    for domain, paths in sources.items():
        assert paths
        for path in paths:
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                imports = []
                if isinstance(node, ast.Import):
                    imports = [alias.name for alias in node.names]
                elif isinstance(node, ast.ImportFrom):
                    imports = [node.module or ""]
                assert not any(token in name for name in imports for token in blocked[domain]), path
