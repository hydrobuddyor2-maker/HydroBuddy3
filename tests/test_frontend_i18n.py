from __future__ import annotations

import json
import re
from pathlib import Path

from tests.frontend_assets import frontend_path

LOCALES = ("de", "en", "nl", "es", "zh")


def _catalog(locale: str) -> dict[str, str]:
    if locale == "industrial_ui":
        groups = ("en_fa", "de_es", "nl_zh")
        catalogs = [_catalog(f"industrial_ui_{group}") for group in groups]
        merged = {name: values for catalog in catalogs for name, values in catalog.items()}
        assert len(merged) == sum(map(len, catalogs)), "Duplicate industrial translation locale"
        return merged
    content = frontend_path(f"i18n/{locale}.js").read_text(encoding="utf-8")
    match = re.search(r"export default\s*(\{.*\});", content, re.S)
    assert match, f"catalog export missing for {locale}"
    return json.loads(match.group(1))


def test_i18n_catalogs_have_matching_nonempty_keys() -> None:
    catalogs = {locale: _catalog(locale) for locale in LOCALES}
    base_keys = set(catalogs["en"])

    assert base_keys
    assert all(set(catalog) == base_keys for catalog in catalogs.values())
    assert all(all(value.strip() for value in catalog.values()) for catalog in catalogs.values())


def test_i18n_catalogs_cover_the_supported_themes_and_solver_labels() -> None:
    required_keys = {
        "theme.horticalcDark",
        "theme.horticalcLight",
        "theme.highContrast",
        "theme.soil",
        "theme.gchClassic",
        "theme.vtGreen",
        "theme.blueMatrix",
        "theme.tokyoNight",
        "theme.solarizedLight",
        "theme.dracula",
        "theme.gruvboxDark",
        "theme.catppuccinMocha",
        "theme.monokaiClassic",
        "theme.windows95",
        "theme.amberCrt",
        "solver.config.relativeWeighting",
        "solver.config.overshootPenalty",
        "solver.config.scaleEpsilon",
        "solver.config.underfillMaxIter",
        "solver.config.nTotalGovernor",
        "solver.modelLabel",
        "solver.model.massNnls",
        "solver.model.hierarchical",
        "solver.model.nnlsTuning",
        "solver.modelMassHint",
        "solver.modelHierarchicalHint",
        "solver.modelNnlsTuningHint",
        "solver.priority.legend",
        "solver.priority.under",
        "solver.priority.over",
        "solver.priority.level1",
        "solver.priority.level4",
        "solver.priority.reportOnly",
        "solver.priority.underAria",
        "solver.priority.overAria",
        "solver.priority.underHint",
        "solver.priority.overHint",
        "solver.priority.resultSummary",
        "solver.reportOnlyHint",
        "editor.solverMaxDoseHint",
        "profile.addFavorite",
        "profile.removeFavorite",
        "history.pin",
        "history.unpin",
        "errors.pinSolverHistory",
    }

    for locale in LOCALES:
        assert required_keys <= set(_catalog(locale)), locale


def test_theme_names_are_stable_across_locales() -> None:
    catalogs = {locale: _catalog(locale) for locale in LOCALES}
    theme_keys = [key for key in catalogs["en"] if key.startswith("theme.")]

    for locale in LOCALES:
        assert [catalogs[locale][key] for key in theme_keys] == [catalogs["en"][key] for key in theme_keys], locale


def test_hydroponic_calculator_title_is_a_stable_product_name() -> None:
    catalogs = {locale: _catalog(locale) for locale in LOCALES}

    for locale, catalog in catalogs.items():
        assert catalog["calculator.title"] == "Hydroponic Solution Calculator", locale


def test_nonstandard_solver_models_are_marked_experimental_in_every_locale() -> None:
    markers = {
        "de": "experimentell",
        "en": "experimental",
        "nl": "experimenteel",
        "es": "experimental",
        "zh": "实验性",
    }

    for locale, marker in markers.items():
        catalog = _catalog(locale)
        assert marker in catalog["solver.model.massNnls"].casefold(), locale
        assert marker in catalog["solver.model.hierarchical"].casefold(), locale
        assert marker in catalog["solver.modelMassHint"].casefold(), locale
        assert marker in catalog["solver.modelHierarchicalHint"].casefold(), locale
        assert marker not in catalog["solver.model.nnlsTuning"].casefold(), locale
        assert marker not in catalog["solver.modelNnlsTuningHint"].casefold(), locale


def test_persian_catalog_matches_base_keys_and_tokens() -> None:
    base = _catalog("en")
    persian = _catalog("fa")
    assert set(persian) == set(base)
    assert all(value.strip() for value in persian.values())
    for key, value in base.items():
        assert sorted(re.findall(r"\{\w+\}", persian[key])) == sorted(re.findall(r"\{\w+\}", value)), key
    assert "آزمایشی" in persian["solver.modelMassHint"]
    assert "آزمایشی" in persian["solver.modelHierarchicalHint"]
    assert persian["industrial.review"] != base["industrial.review"]
    base_form = _catalog("industrial_form_en")
    persian_form = _catalog("industrial_form_fa")
    assert set(base_form) == set(persian_form)
    assert all(value.strip() and value != base_form[key] for key, value in persian_form.items())


def test_all_built_in_nutrient_formulas_have_persian_labels() -> None:
    labels = _catalog("fa_formula_names")
    formulas = Path(__file__).resolve().parents[1] / "data" / "nutrient_solutions"
    assert set(labels) == {path.name for path in formulas.glob("*.yml")}
    assert labels["AGR001_Yara2026_p53_Base.yml"] == "فلفل دلمه‌ای | کشت خاکی | فرمول پایه | یارا ۲۰۲۶"


def test_solver_report_translations_have_matching_keys_and_placeholders() -> None:
    reports = _catalog("solver_reports")
    assert set(reports) == {*LOCALES, "fa"}
    base = reports["en"]
    assert len(base) == 6
    for locale, catalog in reports.items():
        assert set(catalog) == set(base), locale
        assert not set(catalog) & set(_catalog(locale)), locale
        for key, value in catalog.items():
            assert value.strip()
            assert sorted(re.findall(r"\{\w+\}", value)) == sorted(re.findall(r"\{\w+\}", base[key]))


def test_industrial_ui_persian_keys_and_parameters_are_preserved() -> None:
    catalogs = _catalog("industrial_ui")
    assert set(catalogs) == {*LOCALES, "fa"}
    assert len(catalogs["en"]) >= 150
    for locale, catalog in catalogs.items():
        assert set(catalog) == set(catalogs["en"]), locale
        for key, value in catalogs["en"].items():
            translated = catalog[key]
            assert translated.strip(), (locale, key)
            assert sorted(re.findall(r"\{\w+\}", value)) == sorted(re.findall(r"\{\w+\}", translated))
    assert catalogs["fa"]["industrial.ui.Invalid gateway frame"] == "فریم درگاه نامعتبر است"


def test_industrial_sensor_payload_quality_is_not_translated() -> None:
    for filename, expected in (("acid_feedback_view.js", 3), ("injection_session_view.js", 4)):
        source = frontend_path(f"app/{filename}").read_text(encoding="utf-8")
        assert source.count('? "good" : "unknown"') >= expected
        assert 'industrialText(t, "good") : industrialText(t, "unknown")' not in source


def test_extended_messages_cover_all_locales_without_overriding_existing_catalogues() -> None:
    messages = _catalog("extended_messages")
    expected = {
        "solver.ratio.nitrogen_potassium",
        "solver.ratio.potassium_magnesium",
        "solver.ratio.nitrogen_sulfur",
        "solver.ratio.nitrogen_phosphorus",
        "stock.wired.scan_timeout_s",
        "stock.wired.scan_timeout_invalid",
        "stock.virtualWired",
        "stock.virtualWiredHint",
        "stock.massBalance",
        "stock.massBalanced",
        "stock.massIncomplete",
        "stock.massVolumeResidual",
        "stock.massElementHeader",
        "stock.massUnknown",
        "stock.massCarrier",
        "stock.massSeparate",
        "pointForm.hint",
        "pointForm.stream",
        "pointForm.solvent",
        "pointForm.addStream",
        "pointForm.removeStream",
        "pointForm.addPoint",
        "pointForm.removePoint",
        "cropFilter.title",
        "cropFilter.cultivation",
        "cropFilter.substrates",
        "cropFilter.crop",
        "cropFilter.stage",
        "cropFilter.all",
        "cropFilter.clear",
        "cropFilter.hint",
        "cropFilter.value.cucumber",
        "cropFilter.value.eggplant",
        "cropFilter.value.melon",
        "cropFilter.value.pepper",
        "cropFilter.value.tomato",
        "cropFilter.value.blueberry",
        "cropFilter.value.strawberry",
        "cropFilter.value.herbs",
        "cropFilter.value.lettuce",
        "cropFilter.value.microgreens",
        "cropFilter.value.alstroemeria",
        "cropFilter.value.anthurium",
        "cropFilter.value.carnation",
        "cropFilter.value.gerbera",
        "cropFilter.value.rose",
        "cropFilter.value.calla",
        "cropFilter.value.bedding",
        "cropFilter.value.poinsettia",
        "cropFilter.value.floweringPlants",
        "cropFilter.value.foliage",
        "cropFilter.value.phalaenopsis",
        "cropFilter.value.orchid",
        "cropFilter.value.general",
        "cropFilter.value.soil",
        "cropFilter.value.hydro",
        "cropFilter.value.coir",
        "cropFilter.value.perlite",
        "cropFilter.value.rockwool",
        "cropFilter.value.nft",
        "cropFilter.value.dwc",
        "cropFilter.value.water",
        "cropFilter.value.bark",
        "cropFilter.value.pineBark",
        "cropFilter.value.organic",
        "cropFilter.value.inert",
        "cropFilter.value.organicDrainage",
        "cropFilter.value.organicEbb",
        "cropFilter.value.base",
        "cropFilter.value.baseAmmonium",
        "cropFilter.value.production",
        "cropFilter.value.beforeFlower",
        "cropFilter.value.afterFlower",
        "cropFilter.value.beforeFruit",
        "cropFilter.value.afterFruit",
        "cropFilter.value.leafy",
        "cropFilter.value.cluster1",
        "cropFilter.value.cluster2",
        "cropFilter.value.cluster3",
        "cropFilter.value.cluster4",
        "cropFilter.value.cluster5",
        "cropFilter.value.flowering",
        "cropFilter.value.vegetative",
        "cropFilter.value.heavy",
        "cropFilter.value.slow",
        "cropFilter.value.standard",
        "cropFilter.value.groups12",
        "cropFilter.value.groups36",
        "contextTools.title",
        "contextTools.tissue",
        "contextTools.soil",
        "contextTools.climate",
        "contextTools.climateMeasurements",
        "contextTools.availability",
    }
    assert set(messages) == {*LOCALES, "fa"}
    reports = _catalog("solver_reports")
    industrial = _catalog("industrial_ui")
    for locale, catalog in messages.items():
        assert set(catalog) == expected
        assert not expected & (set(_catalog(locale)) | set(reports[locale]) | set(industrial.get(locale, {})))
        assert all(value.strip() for value in catalog.values())
        for key, value in catalog.items():
            assert sorted(re.findall(r"\{\w+\}", value)) == sorted(re.findall(r"\{\w+\}", messages["en"][key]))


def test_industrial_form_all_six_locales_preserve_parameters() -> None:
    base = _catalog("industrial_form_en")
    for locale in (*LOCALES, "fa"):
        catalog = _catalog(f"industrial_form_{locale}")
        assert set(catalog) == set(base), locale
        for key, value in catalog.items():
            assert value.strip(), (locale, key)
            assert sorted(re.findall(r"\{\w+\}", value)) == sorted(re.findall(r"\{\w+\}", base[key]))
