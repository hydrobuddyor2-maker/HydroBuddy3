from __future__ import annotations

import csv
import io
import json
import logging
import math
import os
import re
import struct
import tempfile
import threading
from contextlib import suppress
from dataclasses import dataclass, replace
from functools import lru_cache
from hashlib import sha256
from importlib.resources import files
from pathlib import Path
from typing import Any, Callable, Dict

import yaml

from . import paths
from .chemistry import COMP_COLS
from .nutrient_profiles import normalize_nutrient_solution_data
from .validation import finite_float as _finite_float
from .validation import percentage_float as _percentage_float
from .validation import positive_float as _positive_float
from .water_evidence import WaterValue, validate_water_values

logger = logging.getLogger(__name__)
# Windows readers may hold a handle that prevents atomic replacement of preferences.
_preferences_file_lock = threading.RLock()

MAX_YAML_BYTES = 1_048_576
MAX_YAML_DEPTH = 64
MAX_YAML_NODES = 10_000


class BoundedSafeLoader(yaml.SafeLoader):
    def __init__(self, stream: Any) -> None:
        super().__init__(stream)
        self._depth = 0
        self._nodes = 0

    def compose_node(self, parent: Any, index: Any) -> yaml.Node:
        if self.check_event(yaml.AliasEvent):
            raise yaml.YAMLError("YAML aliases are not supported")
        self._depth += 1
        self._nodes += 1
        try:
            if self._depth > MAX_YAML_DEPTH:
                raise yaml.YAMLError("YAML nesting is too deep")
            if self._nodes > MAX_YAML_NODES:
                raise yaml.YAMLError("YAML document is too large")
            return super().compose_node(parent, index)
        finally:
            self._depth -= 1


def safe_load_yaml(stream: Any) -> Any:
    loader = BoundedSafeLoader(stream)
    try:
        return loader.get_single_data()
    finally:
        loader.dispose()


@dataclass(frozen=True)
class Fertilizer:
    name: str
    liquid: bool
    weight_factor: float
    # composition fractions (mass fraction, e.g. 0.14 = 14%)
    comp: Dict[str, float]
    solver_max_dose_per_l: float | None = None
    chemistry_identity: dict[str, Any] | None = None
    family_id: str | None = None
    label_source: str | None = None
    catalogue_id: str | None = None
    catalogue_aliases: tuple[str, ...] = ()


FERTILIZER_NAME_FIELDS = ("Düngername", "Duengername")
FERTILIZER_BASE_FIELDS = ["Düngername", "Liquid", "Gewicht"]
FERTILIZER_SOLVER_MAX_FIELD = "SolverMaxDosePerL"
FERTILIZER_CHEMISTRY_IDENTITY_FIELD = "ChemistryIdentity"
FERTILIZER_FAMILY_FIELD = "MaterialFamily"
FERTILIZER_LABEL_SOURCE_FIELD = "LabelSource"
FERTILIZER_CATALOGUE_ID_FIELD = "CatalogueId"
FERTILIZER_CATALOGUE_ALIASES_FIELD = "CatalogueAliases"
REPLACED_ROW_PATTERN = re.compile(r'replace existing row\s+"([^"]+)"', re.IGNORECASE)


def fertilizer_name_key(name: str) -> str:
    return " ".join(str(name).split()).casefold()


def _fertilizer_key(fertilizer: Fertilizer) -> str:
    from .material_quality import fertilizer_catalogue_id

    identifier = fertilizer_catalogue_id(fertilizer)
    return identifier or fertilizer_name_key(fertilizer.name)


def _is_number_field(field: str | None) -> bool:
    if field is None:
        return False
    return field.strip().rstrip(".").casefold() == "nr"


def _is_base_fertilizer_field(field: str | None) -> bool:
    if field is None:
        return False
    return _is_number_field(field) or field in (
        *FERTILIZER_NAME_FIELDS,
        "Form",
        "Liquid",
        "Gewicht",
        FERTILIZER_SOLVER_MAX_FIELD,
        FERTILIZER_CHEMISTRY_IDENTITY_FIELD,
        FERTILIZER_FAMILY_FIELD,
        FERTILIZER_LABEL_SOURCE_FIELD,
        FERTILIZER_CATALOGUE_ID_FIELD,
        FERTILIZER_CATALOGUE_ALIASES_FIELD,
    )


def _fertilizer_is_liquid(row: dict[str, str | None]) -> bool:
    liquid = str(row.get("Liquid") or "").strip().casefold()
    if liquid == "1":
        return True
    if liquid == "0":
        return False
    raise ValueError(f"Liquid must be 0 or 1: {row.get('Liquid')}")


def _legacy_fertilizer_is_liquid(row: dict[str, str | None]) -> bool:
    if "Liquid" in row:
        return _fertilizer_is_liquid(row)
    form = str(row.get("Form") or "").strip().casefold()
    return form in {"flüssig", "fluessig", "liquid"}


def _fertilizer_name_from_row(row: dict[str, str | None]) -> str:
    for field in FERTILIZER_NAME_FIELDS:
        value = row.get(field)
        if value and value.strip():
            return value.strip()
    return ""


def _require_finite_numbers(value: Any, location: str, *, _depth: int = 0, _nodes: list[int] | None = None) -> None:
    if _depth > MAX_YAML_DEPTH:
        raise ValueError(f"{location} is nested too deeply")
    if _nodes is None:
        _nodes = [0]
    _nodes[0] += 1
    if _nodes[0] > MAX_YAML_NODES:
        raise ValueError(f"{location} contains too many values")
    if isinstance(value, float) and not math.isfinite(value):
        raise ValueError(f"{location} must contain only finite numbers")
    if isinstance(value, dict):
        for key, item in value.items():
            _require_finite_numbers(item, f"{location}.{key}", _depth=_depth + 1, _nodes=_nodes)
    elif isinstance(value, (list, tuple)):
        for index, item in enumerate(value):
            _require_finite_numbers(item, f"{location}[{index}]", _depth=_depth + 1, _nodes=_nodes)


def _load_yaml(path: Path) -> dict:
    if path.stat().st_size > MAX_YAML_BYTES:
        raise ValueError(f"{path} exceeds the {MAX_YAML_BYTES}-byte YAML limit")
    with path.open("r", encoding="utf-8") as f:
        payload = safe_load_yaml(f)
    if payload is None:
        return {}
    if not isinstance(payload, dict):
        raise ValueError(f"{path} must contain a YAML mapping")
    _require_finite_numbers(payload, str(path))
    return payload


def _atomic_write_text(path: Path, content: str, *, newline: str | None = None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            newline=newline,
            delete=False,
            dir=path.parent,
            prefix=f".{path.name}.tmp-",
        ) as temp_file:
            temp_path = Path(temp_file.name)
            temp_file.write(content)
            temp_file.flush()
            os.fsync(temp_file.fileno())
        os.replace(temp_path, path)
    finally:
        if temp_path is not None:
            with suppress(OSError):
                temp_path.unlink(missing_ok=True)


def _save_yaml(path: Path, payload: dict) -> None:
    _require_finite_numbers(payload, str(path))
    content = yaml.safe_dump(payload, sort_keys=True, allow_unicode=True)
    _atomic_write_text(path, content)


def load_user_preferences() -> dict[str, Any]:
    with _preferences_file_lock:
        return _load_user_preferences_unlocked()


def _load_user_preferences_unlocked() -> dict[str, Any]:
    preference_path = paths.user_preferences_path()
    if not preference_path.exists():
        return {}
    try:
        payload = json.loads(preference_path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError) as exc:
        logger.warning("Ignoring invalid preferences file %s: %s", preference_path, exc)
        return {}
    if not isinstance(payload, dict):
        logger.warning("Ignoring invalid preferences file %s: expected a JSON object", preference_path)
        return {}
    try:
        _require_finite_numbers(payload, str(preference_path))
    except ValueError as exc:
        logger.warning("Ignoring invalid preferences file %s: %s", preference_path, exc)
        return {}
    return {str(key): value for key, value in payload.items()}


def save_user_preferences(payload: dict[str, Any]) -> None:
    preference_path = paths.user_preferences_path()
    if not isinstance(payload, dict):
        raise ValueError("Preferences must be a JSON object")
    _require_finite_numbers(payload, str(preference_path))
    with _preferences_file_lock:
        _atomic_write_text(
            preference_path,
            json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
        )


def _float_mapping(
    data: dict,
    location: str,
    validate_value: Callable[[Any, str], float] = _finite_float,
) -> Dict[str, float]:
    if not isinstance(data, dict):
        raise ValueError(f"{location} must be a mapping")
    return {str(key): validate_value(value, f"{location}.{key}") for key, value in data.items()}


def _load_fertilizer_csv(
    csv_path: Path,
    *,
    allow_legacy_schema: bool = False,
) -> Dict[str, Fertilizer]:
    ferts: Dict[str, Fertilizer] = {}
    seen_names: set[str] = set()
    seen_ids: set[str] = set()
    molar_masses = None
    with csv_path.open("r", encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        fields = set(reader.fieldnames or [])
        if not fields.intersection(FERTILIZER_NAME_FIELDS):
            raise ValueError("Fertilizer CSV requires Düngername or Duengername")
        required_fields = ("Gewicht",) if allow_legacy_schema else ("Liquid", "Gewicht")
        for required_field in required_fields:
            if required_field not in fields:
                raise ValueError(f"Fertilizer CSV requires {required_field}")
        for row in reader:
            name = _fertilizer_name_from_row(row)
            if not name:
                continue
            name_key = fertilizer_name_key(name)
            if name_key in seen_names:
                raise ValueError(f"{csv_path}: duplicate fertilizer name: {name}")
            seen_names.add(name_key)
            liquid = _legacy_fertilizer_is_liquid(row) if allow_legacy_schema else _fertilizer_is_liquid(row)
            weight = _positive_float(
                row.get("Gewicht") or 1.0,
                f"{csv_path}: Gewicht for {name}",
            )
            raw_solver_max = row.get(FERTILIZER_SOLVER_MAX_FIELD)
            solver_max = None
            if raw_solver_max is not None and str(raw_solver_max).strip() != "":
                solver_max = _finite_float(
                    raw_solver_max,
                    f"{csv_path}: {FERTILIZER_SOLVER_MAX_FIELD} for {name}",
                )
                if solver_max < 0.0:
                    raise ValueError(f"{csv_path}: {FERTILIZER_SOLVER_MAX_FIELD} for {name} must be >= 0")
            comp: Dict[str, float] = {}
            for k, v in row.items():
                if _is_base_fertilizer_field(k):
                    continue
                if v is None or str(v).strip() == "":
                    continue
                try:
                    value = float(v)
                except ValueError as exc:
                    if k in COMP_COLS:
                        raise ValueError(f"{csv_path}: {k} for {name} must be numeric") from exc
                    # Preserve the existing treatment of non-assay metadata columns.
                    continue
                if not math.isfinite(value):
                    raise ValueError(f"{csv_path}: {k} for {name} must be finite")
                if k in COMP_COLS and value < 0:
                    raise ValueError(f"{csv_path}: {k} for {name} must be nonnegative")
                if value == 0 and not row.get(FERTILIZER_LABEL_SOURCE_FIELD):
                    continue
                comp[k] = value

            identity_text = row.get(FERTILIZER_CHEMISTRY_IDENTITY_FIELD)
            identity = json.loads(identity_text) if identity_text and identity_text.strip() else None
            if identity is not None:
                from .material_quality import validate_identity_declaration

                validate_identity_declaration(identity)
            family_id = row.get(FERTILIZER_FAMILY_FIELD) or None
            label_source = row.get(FERTILIZER_LABEL_SOURCE_FIELD) or None
            catalogue_id = row.get(FERTILIZER_CATALOGUE_ID_FIELD) or None
            from .material_quality import validate_catalogue_aliases, validate_catalogue_id, validate_label_metadata

            validate_catalogue_id(catalogue_id)
            aliases_text = row.get(FERTILIZER_CATALOGUE_ALIASES_FIELD)
            aliases = json.loads(aliases_text) if aliases_text else []
            validate_catalogue_aliases(catalogue_id, aliases)
            if catalogue_id is not None:
                if catalogue_id in seen_ids:
                    raise ValueError(f"{csv_path}: duplicate fertilizer identifier: {catalogue_id}")
                seen_ids.add(catalogue_id)

            validate_label_metadata(family_id, label_source)
            molar_masses = _validate_persisted_assay(comp, molar_masses)
            ferts[name] = Fertilizer(
                name=name,
                liquid=liquid,
                weight_factor=weight,
                comp=comp,
                solver_max_dose_per_l=solver_max,
                chemistry_identity=identity,
                family_id=family_id,
                label_source=label_source,
                catalogue_id=catalogue_id,
                catalogue_aliases=tuple(aliases),
            )

    return ferts


def _shipped_fertilizer_catalog_keys(csv_path: Path) -> set[str]:
    keys: set[str] = set()
    with csv_path.open("r", encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        for row in reader:
            name = _fertilizer_name_from_row(row)
            if name:
                keys.add(fertilizer_name_key(name))
            for value in row.values():
                if not value:
                    continue
                keys.update(fertilizer_name_key(match) for match in REPLACED_ROW_PATTERN.findall(value))
    return keys


def validate_catalogue_namespace(materials: Dict[str, Fertilizer]) -> None:
    """Reject ambiguous historical names; never transfer an alias to another grade."""
    from .material_quality import _chemical_catalogue_ids, fertilizer_catalogue_id, is_custom_catalogue_id

    owners = {fertilizer_name_key(name): identifier for name, identifier in _chemical_catalogue_ids().items()}
    for material in materials.values():
        identifier = fertilizer_catalogue_id(material)
        if not is_custom_catalogue_id(identifier):
            continue
        for name in (material.name, *material.catalogue_aliases):
            key = fertilizer_name_key(name)
            if key in owners and owners[key] != identifier:
                raise ValueError(f"Fertilizer catalogue alias collision: {name}")
            owners[key] = identifier
    for material in materials.values():
        identifier = fertilizer_catalogue_id(material)
        key = fertilizer_name_key(material.name)
        if key in owners and owners[key] != identifier:
            raise ValueError(f"Fertilizer catalogue alias collision: {material.name}")


def _merge_fertilizer_maps(*maps: Dict[str, Fertilizer]) -> Dict[str, Fertilizer]:
    merged_by_key: dict[str, Fertilizer] = {}
    for fertilizers in maps:
        for fertilizer in fertilizers.values():
            merged_by_key[_fertilizer_key(fertilizer)] = fertilizer
    merged = {fertilizer.name: fertilizer for fertilizer in merged_by_key.values()}
    if len(merged) != len(merged_by_key):
        raise ValueError("Duplicate fertilizer display name across catalogue identifiers")
    validate_catalogue_namespace(merged)
    return merged


def _sorted_fertilizer_map(fertilizers: Dict[str, Fertilizer]) -> Dict[str, Fertilizer]:
    return dict(sorted(fertilizers.items(), key=lambda item: fertilizer_name_key(item[0])))


def _disabled_fertilizer_keys(path: Path) -> set[str]:
    if not path.exists():
        return set()
    return {
        fertilizer_name_key(line)
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    }


def _fertilizers_equal(left: Fertilizer, right: Fertilizer) -> bool:
    if left.liquid != right.liquid or left.name != right.name:
        return False
    if left.catalogue_aliases != right.catalogue_aliases:
        return False
    if abs(float(left.weight_factor) - float(right.weight_factor)) > 1e-12:
        return False
    if left.solver_max_dose_per_l != right.solver_max_dose_per_l:
        return False
    if left.chemistry_identity != right.chemistry_identity:
        return False
    if left.family_id != right.family_id or left.label_source != right.label_source:
        return False
    if set(left.comp) != set(right.comp):
        return False
    return all(abs(float(left.comp[key]) - float(right.comp[key])) <= 1e-12 for key in left.comp)


def _backup_path(path: Path) -> Path:
    candidate = path.with_suffix(f"{path.suffix}.legacy-backup")
    if not candidate.exists():
        return candidate
    index = 2
    while True:
        candidate = path.with_suffix(f"{path.suffix}.legacy-backup-{index}")
        if not candidate.exists():
            return candidate
        index += 1


def _write_disabled_fertilizers(names: list[str], path: Path) -> None:
    if not names:
        path.unlink(missing_ok=True)
        return
    content = "\n".join(sorted(names, key=str.casefold)) + "\n"
    _atomic_write_text(path, content)


def _restore_text_file(path: Path, previous_content: str | None) -> None:
    if previous_content is None:
        path.unlink(missing_ok=True)
    else:
        _atomic_write_text(path, previous_content, newline="")


def _legacy_factory_assay_digest(material: Fertilizer) -> str:
    """Compare exact historical factory assays, without shipping the retired bank."""
    comp = sorted((key, struct.pack("!d", value).hex()) for key, value in material.comp.items() if value)
    solver_max = material.solver_max_dose_per_l
    values = [
        material.liquid,
        struct.pack("!d", material.weight_factor).hex(),
        comp,
        None if solver_max is None else struct.pack("!d", solver_max).hex(),
    ]
    return sha256(json.dumps(values, separators=(",", ":"), ensure_ascii=False).encode("utf-8")).hexdigest()


def _migrate_legacy_user_fertilizers(root: Path) -> None:
    legacy_path = paths.user_fertilizers_path(root)
    overrides_path = paths.user_fertilizer_overrides_path(root)
    disabled_path = paths.user_disabled_fertilizers_path(root)
    if not legacy_path.exists() or overrides_path.exists() or disabled_path.exists():
        return

    legacy_fertilizers = _load_fertilizer_csv(legacy_path, allow_legacy_schema=True)
    shipped_path = paths.shipped_fertilizers_path(root)
    shipped_keys = _shipped_fertilizer_catalog_keys(shipped_path) if shipped_path.exists() else set()
    retired = json.loads(files(__package__).joinpath("retired_factory_assays.json").read_text(encoding="utf-8"))[
        "assay_sha256"
    ]
    custom_fertilizers = {
        name: fertilizer
        for name, fertilizer in legacy_fertilizers.items()
        if fertilizer_name_key(name) not in shipped_keys
        and not (
            fertilizer.chemistry_identity is None and _legacy_factory_assay_digest(fertilizer) in retired.get(name, [])
        )
    }
    if custom_fertilizers:
        _write_fertilizer_csv(custom_fertilizers, overrides_path)
    legacy_path.replace(_backup_path(legacy_path))


def _migrate_user_catalogue_overlays(root: Path, shipped, overrides):
    """Migrate old override/disable files in place with exact original backups."""
    if not shipped or not all(material.catalogue_id for material in shipped.values()):
        return overrides
    from .material_quality import fertilizer_catalogue_id, new_custom_catalogue_id

    migrated = {
        name: replace(material, catalogue_id=fertilizer_catalogue_id(material) or new_custom_catalogue_id())
        for name, material in overrides.items()
    }
    _merge_fertilizer_maps(shipped, migrated)
    if any(migrated[name].catalogue_id != material.catalogue_id for name, material in overrides.items()):
        path = paths.user_fertilizer_overrides_path(root)
        original = path.read_text(encoding="utf-8")
        reader = csv.DictReader(io.StringIO(original))
        header = list(reader.fieldnames or [])
        if FERTILIZER_CATALOGUE_ID_FIELD not in header:
            header.append(FERTILIZER_CATALOGUE_ID_FIELD)
        output = io.StringIO(newline="")
        writer = csv.DictWriter(output, fieldnames=header)
        writer.writeheader()
        for row in reader:
            name = _fertilizer_name_from_row(row)
            if name in migrated:
                row[FERTILIZER_CATALOGUE_ID_FIELD] = migrated[name].catalogue_id or ""
            writer.writerow(row)
        _atomic_write_text(_backup_path(path), original)
        _atomic_write_text(path, output.getvalue(), newline="")
    disabled_path = paths.user_disabled_fertilizers_path(root)
    if disabled_path.exists():
        original = disabled_path.read_text(encoding="utf-8")
        names = {fertilizer_name_key(name): material.catalogue_id for name, material in shipped.items()}
        lines = [
            names.get(fertilizer_name_key(line), line) if line.strip() and not line.lstrip().startswith("#") else line
            for line in original.splitlines()
        ]
        converted = "\n".join(lines) + "\n"
        if converted != original:
            _atomic_write_text(_backup_path(disabled_path), original)
            _atomic_write_text(disabled_path, converted)
    return migrated


def _resource_catalogue(path: Path, *, catalogue_loader=None):
    """Use the installed catalogue only for resources in that installation."""
    root = paths.app_root()
    if not any(
        path.resolve().is_relative_to(folder.resolve())
        for folder in (
            paths.user_recipes_dir(root),
            paths.user_nutrient_solutions_dir(root),
            paths.shipped_recipes_dir(root),
            paths.shipped_nutrient_solutions_dir(root),
        )
    ):
        return {}
    return (catalogue_loader or _load_resource_catalogue)(root)


def _load_resource_catalogue(root: Path):
    shipped_path = paths.shipped_fertilizers_path(root)
    shipped = _load_fertilizer_csv(shipped_path) if shipped_path.exists() else {}
    if not shipped or not all(material.catalogue_id for material in shipped.values()):
        return {}
    override_path = paths.user_fertilizer_overrides_path(root)
    overrides = _load_fertilizer_csv(override_path) if override_path.exists() else {}
    overrides = _migrate_user_catalogue_overlays(root, shipped, overrides)
    return _merge_fertilizer_maps(shipped, overrides)


def _resource_has_fertilizer_references(payload: dict) -> bool:
    return any(
        payload.get(field) is not None
        for field in (
            "fertilizers",
            "fertilizers_allowed",
            "ph_adjuster_names",
            "fixed_grams",
            "fertilizer_prices_per_kg",
            "stock_solution",
        )
    )


def resource_listing_loader(loader):
    """Share a lazily loaded bank only within one resource listing.

    No cache survives a request, so edits to the bank are seen on the next
    listing. Individual reads and writes still read the current installation.
    """

    @lru_cache(maxsize=1)
    def catalogue_loader(root: Path):
        return _load_resource_catalogue(root)

    def read(path: Path):
        return loader(path, catalogue_loader=catalogue_loader)

    return read


def _convert_resource_references(path: Path, payload: dict, *, restore=False) -> dict:
    from .fertilizer_migration import convert_catalogue_references

    if not _resource_has_fertilizer_references(payload):
        return payload
    bank = _resource_catalogue(path)
    return convert_catalogue_references(payload, bank, restore=restore) if bank else payload


def _migrate_resource_references_on_read(path: Path, payload: dict, *, catalogue_loader=None) -> dict:
    from .fertilizer_migration import convert_catalogue_references

    if not _resource_has_fertilizer_references(payload):
        return payload
    bank = _resource_catalogue(path, catalogue_loader=catalogue_loader)
    if not bank:
        return payload
    stable = convert_catalogue_references(payload, bank)
    if stable != payload and path.resolve().is_relative_to(paths.user_dir().resolve()):
        _atomic_write_text(_backup_path(path), path.read_text(encoding="utf-8"))
        _save_yaml(path, stable)
    return convert_catalogue_references(stable, bank, restore=True)


def load_fertilizers(csv_path: Path | None = None) -> Dict[str, Fertilizer]:
    if csv_path is not None:
        return _sorted_fertilizer_map(_load_fertilizer_csv(csv_path))

    layout = paths.ensure_portable_layout()
    _migrate_legacy_user_fertilizers(layout.root)

    shipped_path = paths.shipped_fertilizers_path(layout.root)
    shipped = _load_fertilizer_csv(shipped_path) if shipped_path.exists() else {}
    overrides_path = paths.user_fertilizer_overrides_path(layout.root)
    overrides = _load_fertilizer_csv(overrides_path) if overrides_path.exists() else {}
    overrides = _migrate_user_catalogue_overlays(layout.root, shipped, overrides)
    merged = _merge_fertilizer_maps(shipped, overrides)

    disabled_keys = _disabled_fertilizer_keys(paths.user_disabled_fertilizers_path(layout.root))
    if disabled_keys:
        merged = {
            name: fert
            for name, fert in merged.items()
            if _fertilizer_key(fert) not in disabled_keys and fertilizer_name_key(name) not in disabled_keys
        }
    return _sorted_fertilizer_map(merged)


def _header_for_fertilizers(fertilizers: Dict[str, Fertilizer], existing_header: list[str] | None = None) -> list[str]:
    header = [field for field in existing_header if not _is_number_field(field)] if existing_header else None
    if header is not None:
        header = [field for field in header if field != "Form"]
    if header is not None and "Liquid" not in header:
        weight_index = header.index("Gewicht") if "Gewicht" in header else len(header)
        header.insert(weight_index, "Liquid")
    comp_keys = set()
    for fert in fertilizers.values():
        comp_keys.update(fert.comp.keys())
    if header is None:
        header = FERTILIZER_BASE_FIELDS + sorted(comp_keys)
    else:
        for key in sorted(comp_keys):
            if key not in header:
                header.append(key)
    if not any(field in header for field in FERTILIZER_NAME_FIELDS):
        header.insert(1, "Düngername")
    if FERTILIZER_SOLVER_MAX_FIELD in header:
        header.remove(FERTILIZER_SOLVER_MAX_FIELD)
    header.append(FERTILIZER_SOLVER_MAX_FIELD)
    if FERTILIZER_CHEMISTRY_IDENTITY_FIELD not in header and any(
        fert.chemistry_identity is not None for fert in fertilizers.values()
    ):
        header.append(FERTILIZER_CHEMISTRY_IDENTITY_FIELD)
    if FERTILIZER_FAMILY_FIELD not in header and any(fert.family_id is not None for fert in fertilizers.values()):
        header.append(FERTILIZER_FAMILY_FIELD)
    if FERTILIZER_LABEL_SOURCE_FIELD not in header and any(
        fert.label_source is not None for fert in fertilizers.values()
    ):
        header.append(FERTILIZER_LABEL_SOURCE_FIELD)
    if FERTILIZER_CATALOGUE_ID_FIELD not in header and any(
        fert.catalogue_id is not None for fert in fertilizers.values()
    ):
        header.append(FERTILIZER_CATALOGUE_ID_FIELD)
    if FERTILIZER_CATALOGUE_ALIASES_FIELD not in header and any(
        fert.catalogue_aliases for fert in fertilizers.values()
    ):
        header.append(FERTILIZER_CATALOGUE_ALIASES_FIELD)
    return header


def _validate_persisted_assay(comp: dict[str, float], mm: dict[str, float] | None = None) -> dict[str, float] | None:
    from .material_quality import validate_assay_mass

    # Legacy numeric columns (for example unspeciated N) are preserved for
    # migration but are rejected by the scientific calculation boundary.
    known = {key: value for key, value in comp.items() if key in COMP_COLS}
    if known:
        if mm is None and set(known) - {"NH4", "NO3", "UREA", "HCO3"}:
            mm = load_molar_masses()
        validate_assay_mass(known, mm or {})
    return mm


def _validate_fertilizer(fertilizer: Fertilizer, mm: dict[str, float] | None = None) -> dict[str, float] | None:
    from .material_quality import (
        validate_catalogue_aliases,
        validate_catalogue_id,
        validate_identity_declaration,
        validate_label_metadata,
    )

    validate_catalogue_id(fertilizer.catalogue_id)
    validate_catalogue_aliases(fertilizer.catalogue_id, fertilizer.catalogue_aliases)
    validate_identity_declaration(fertilizer.chemistry_identity)
    validate_label_metadata(fertilizer.family_id, fertilizer.label_source)
    _positive_float(fertilizer.weight_factor, f"Weight for {fertilizer.name}")
    for key, value in fertilizer.comp.items():
        amount = _finite_float(value, f"Composition {key} for {fertilizer.name}")
        if key in COMP_COLS and amount < 0:
            raise ValueError(f"Composition {key} for {fertilizer.name} must be nonnegative")
    mm = _validate_persisted_assay(fertilizer.comp, mm)
    if fertilizer.solver_max_dose_per_l is not None:
        maximum = _finite_float(
            fertilizer.solver_max_dose_per_l,
            f"Solver maximum for {fertilizer.name}",
        )
        if maximum < 0.0:
            raise ValueError(f"Solver maximum for {fertilizer.name} must be >= 0")
    return mm


def _write_fertilizer_csv(
    fertilizers: Dict[str, Fertilizer],
    csv_path: Path,
    existing_header: list[str] | None = None,
) -> None:
    header = _header_for_fertilizers(fertilizers, existing_header)
    name_field = next((field for field in header if field in FERTILIZER_NAME_FIELDS), "Düngername")

    sorted_ferts = sorted(fertilizers.values(), key=lambda fert: fertilizer_name_key(fert.name))

    output = io.StringIO(newline="")
    writer = csv.DictWriter(output, fieldnames=header)
    writer.writeheader()
    molar_masses = None
    for fert in sorted_ferts:
        molar_masses = _validate_fertilizer(fert, molar_masses)
        weight = float(fert.weight_factor)
        row = dict.fromkeys(header, "")
        row[name_field] = fert.name
        row["Liquid"] = "1" if fert.liquid else "0"
        row["Gewicht"] = str(weight)
        if fert.chemistry_identity is not None:
            row[FERTILIZER_CHEMISTRY_IDENTITY_FIELD] = json.dumps(fert.chemistry_identity, ensure_ascii=False)
        if fert.family_id is not None:
            row[FERTILIZER_FAMILY_FIELD] = fert.family_id
        if fert.label_source is not None:
            row[FERTILIZER_LABEL_SOURCE_FIELD] = fert.label_source
        if fert.catalogue_id is not None:
            row[FERTILIZER_CATALOGUE_ID_FIELD] = fert.catalogue_id
        if fert.catalogue_aliases:
            row[FERTILIZER_CATALOGUE_ALIASES_FIELD] = json.dumps(fert.catalogue_aliases, ensure_ascii=False)
        if fert.solver_max_dose_per_l is not None:
            row[FERTILIZER_SOLVER_MAX_FIELD] = str(float(fert.solver_max_dose_per_l))
        for key in header:
            if _is_base_fertilizer_field(key):
                continue
            value = fert.comp.get(key)
            if value is None:
                continue
            row[key] = str(float(value))
        writer.writerow(row)
    _atomic_write_text(csv_path, output.getvalue(), newline="")


def _read_csv_header(csv_path: Path) -> list[str] | None:
    if not csv_path.exists():
        return None
    with csv_path.open("r", encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        return list(reader.fieldnames) if reader.fieldnames else None


def _fertilizer_overlay_changes(
    shipped: Dict[str, Fertilizer],
    incoming: Dict[str, Fertilizer],
) -> tuple[Dict[str, Fertilizer], list[str]]:
    shipped_by_key = {_fertilizer_key(fert): fert for fert in shipped.values()}
    incoming_by_key = {_fertilizer_key(fert): fert for fert in incoming.values()}
    if len(incoming_by_key) != len(incoming):
        raise ValueError("Duplicate fertilizer identifier")
    overrides = {
        fert.name: fert
        for key, fert in incoming_by_key.items()
        if key not in shipped_by_key or not _fertilizers_equal(fert, shipped_by_key[key])
    }
    disabled = [
        shipped_fert.catalogue_id or shipped_fert.name
        for key, shipped_fert in shipped_by_key.items()
        if key not in incoming_by_key
    ]
    return overrides, disabled


def save_fertilizers(
    fertilizers: Dict[str, Fertilizer],
    csv_path: Path | None = None,
) -> None:
    validate_catalogue_namespace(fertilizers)
    molar_masses = None
    seen_keys = set()
    for fertilizer in fertilizers.values():
        key = _fertilizer_key(fertilizer)
        if key in seen_keys:
            raise ValueError("Duplicate fertilizer identifier")
        seen_keys.add(key)
        molar_masses = _validate_fertilizer(fertilizer, molar_masses)

    header: list[str] | None = None
    if csv_path is None:
        layout = paths.ensure_portable_layout()
        _migrate_legacy_user_fertilizers(layout.root)
        shipped_path = paths.shipped_fertilizers_path(layout.root)
        shipped = _load_fertilizer_csv(shipped_path) if shipped_path.exists() else {}
        overrides, disabled = _fertilizer_overlay_changes(shipped, fertilizers)

        overrides_path = paths.user_fertilizer_overrides_path(layout.root)
        previous_overrides = overrides_path.read_text(encoding="utf-8") if overrides_path.exists() else None
        if overrides:
            header = _read_csv_header(shipped_path)
            existing_header = _read_csv_header(overrides_path)
            if header is None:
                header = existing_header
            elif existing_header:
                header.extend(field for field in existing_header if field not in header)
            _write_fertilizer_csv(overrides, overrides_path, header)
        else:
            overrides_path.unlink(missing_ok=True)
        try:
            _write_disabled_fertilizers(
                disabled,
                paths.user_disabled_fertilizers_path(layout.root),
            )
        except Exception:
            try:
                _restore_text_file(overrides_path, previous_overrides)
            except OSError:
                logger.exception("Failed to restore fertilizer overrides after overlay save failure")
            raise
        return

    header = _read_csv_header(csv_path)

    _write_fertilizer_csv(fertilizers, csv_path, header)


def load_molar_masses(path: Path | None = None) -> Dict[str, float]:
    if path is None:
        path = paths.app_root() / "data" / "molar_masses.yml"
    data = _load_yaml(path)
    return _float_mapping(data, f"{path}: molar masses", _positive_float)


def load_water_profile_data(path: Path) -> dict:
    data = _load_yaml(path)
    raw_mg_per_l = data.get("mg_per_l")
    # Older installations may still ship the synthetic all-zero default.
    # It was not a laboratory analysis and must never establish measured zero.
    if path.name == "default.yml" and data.get("source") == "Neutral default (all values zero)":
        raw_mg_per_l = {}
    mp = validate_water_values({} if raw_mg_per_l is None else raw_mg_per_l)
    raw_osmosis_percent = data.get("osmosis_percent")
    profile = {
        "name": data.get("name") or path.stem,
        "source": data.get("source") or "",
        "mg_per_l": mp,
        "osmosis_percent": _percentage_float(
            0 if raw_osmosis_percent is None else raw_osmosis_percent,
            f"{path}: osmosis_percent",
        ),
    }
    if data.get("ro_mg_per_l") is not None:
        profile["ro_mg_per_l"] = validate_water_values(data["ro_mg_per_l"])
    return profile


def save_water_profile(
    path: Path,
    name: str,
    source: str,
    mg_per_l: Dict[str, WaterValue],
    osmosis_percent: float = 0,
    *,
    ro_mg_per_l: Dict[str, WaterValue] | None = None,
) -> None:
    payload = {
        "name": name,
        "source": source,
        "mg_per_l": validate_water_values(mg_per_l),
        "osmosis_percent": _percentage_float(osmosis_percent, f"{path}: osmosis_percent"),
    }
    if ro_mg_per_l is not None:
        payload["ro_mg_per_l"] = validate_water_values(ro_mg_per_l)
    _save_yaml(path, payload)


def load_recipe(path: Path, *, catalogue_loader=None) -> dict:
    recipe = _load_yaml(path)
    if recipe.get("stock_solution") is not None:
        from .stock_solutions import migrate_stock_settings

        attachment = recipe["stock_solution"]
        recipe["stock_solution"] = migrate_stock_settings(attachment).model_dump()
        if attachment.get("schema_version", 1) == 1:
            _atomic_write_text(_backup_path(path), path.read_text(encoding="utf-8"))
            _save_yaml(path, recipe)
    return _migrate_resource_references_on_read(path, recipe, catalogue_loader=catalogue_loader)


def load_nutrient_solution_data(path: Path, *, catalogue_loader=None) -> dict:
    raw = _load_yaml(path)
    normalized = normalize_nutrient_solution_data(raw, location=str(path), fallback_name=path.stem)
    migrated = _migrate_resource_references_on_read(path, raw, catalogue_loader=catalogue_loader)
    if migrated == raw:
        return normalized
    return normalize_nutrient_solution_data(migrated, location=str(path), fallback_name=path.stem)


def save_nutrient_solution(
    path: Path,
    name: str,
    source: str,
    targets_mg_per_l: Dict[str, float],
    liters: float | None = None,
    water_profile: str | None = None,
    osmosis_percent: float | None = None,
    fertilizers_allowed: list[str] | None = None,
    fixed_grams: Dict[str, float] | None = None,
    urea_as_nh4: bool | None = None,
    solver_config: Dict[str, object] | None = None,
    ph_adjuster_names: list[str] | None = None,
    nutrient_bounds_mg_per_l: dict[str, dict[str, float]] | None = None,
    water_mg_l: Dict[str, WaterValue] | None = None,
    ro_mg_per_l: Dict[str, WaterValue] | None = None,
    inventory_uncertainty: dict[str, float] | None = None,
    fertilizer_prices_per_kg: dict[str, float] | None = None,
    fertilizer_stock_kg: dict[str, float] | None = None,
    solution_chemistry: dict[str, object] | None = None,
    stock_solution: dict[str, object] | None = None,
    advisory_nutrient_bounds: bool | None = None,
) -> None:
    raw_payload = {
        "name": name,
        "source": source,
        "targets_mg_per_l": targets_mg_per_l,
    }
    if liters is not None:
        raw_payload["liters"] = liters
    if water_profile is not None:
        raw_payload["water_profile"] = water_profile
    if water_mg_l is not None:
        raw_payload["water_mg_l"] = water_mg_l
    if ro_mg_per_l is not None:
        raw_payload["ro_mg_per_l"] = ro_mg_per_l
    if osmosis_percent is not None:
        raw_payload["osmosis_percent"] = osmosis_percent
    if fertilizers_allowed is not None:
        raw_payload["fertilizers_allowed"] = fertilizers_allowed
    if fixed_grams is not None:
        raw_payload["fixed_grams"] = fixed_grams
    if ph_adjuster_names is not None:
        raw_payload["ph_adjuster_names"] = ph_adjuster_names
    if urea_as_nh4 is not None:
        raw_payload["urea_as_nh4"] = urea_as_nh4
    if solver_config is not None:
        raw_payload["solver_config"] = solver_config
    if nutrient_bounds_mg_per_l is not None:
        raw_payload["nutrient_bounds_mg_per_l"] = nutrient_bounds_mg_per_l
    if inventory_uncertainty is not None:
        raw_payload["inventory_uncertainty"] = inventory_uncertainty
    if fertilizer_prices_per_kg is not None:
        raw_payload["fertilizer_prices_per_kg"] = fertilizer_prices_per_kg
    if fertilizer_stock_kg is not None:
        raw_payload["fertilizer_stock_kg"] = fertilizer_stock_kg
    if solution_chemistry is not None:
        raw_payload["solution_chemistry"] = solution_chemistry
    if stock_solution is not None:
        raw_payload["stock_solution"] = stock_solution
    if advisory_nutrient_bounds is not None:
        raw_payload["advisory_nutrient_bounds"] = advisory_nutrient_bounds
    payload = normalize_nutrient_solution_data(raw_payload, location=str(path))
    _save_yaml(path, _convert_resource_references(path, payload))


def save_recipe(path: Path, data: dict) -> None:
    _save_yaml(path, _convert_resource_references(path, dict(data)))
