from __future__ import annotations

import hashlib
import json
import logging
import os
import tempfile
import threading
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

DEFAULT_SOLVER_HISTORY_LIMIT = 1000
MAX_SOLVER_HISTORY_LIMIT = 10000
SOLVER_HISTORY_SCHEMA_VERSION = 1

_history_lock = threading.RLock()


class SolverHistoryReadError(ValueError):
    """Existing history cannot be safely rewritten."""


def _atomic_write_entries(path: Path, entries: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            newline="\n",
            delete=False,
            dir=path.parent,
            prefix=f".{path.name}.tmp-",
        ) as temp_file:
            temp_path = Path(temp_file.name)
            for entry in entries:
                temp_file.write(json.dumps(entry, ensure_ascii=False, allow_nan=False, separators=(",", ":")))
                temp_file.write("\n")
            temp_file.flush()
            os.fsync(temp_file.fileno())
        os.replace(temp_path, path)
    finally:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)


def _replace_entries(path: Path, entries: list[dict[str, Any]]) -> None:
    if entries:
        _atomic_write_entries(path, entries)
    else:
        path.unlink(missing_ok=True)


def _is_pinned(entry: dict[str, Any]) -> bool:
    return entry.get("pinned") is True


def _retain_history(entries: list[dict[str, Any]], limit: int) -> list[dict[str, Any]]:
    unpinned_count = sum(not _is_pinned(entry) for entry in entries)
    unpinned_to_drop = max(0, unpinned_count - limit)
    retained: list[dict[str, Any]] = []
    for entry in entries:
        if _is_pinned(entry):
            retained.append(entry)
        elif unpinned_to_drop:
            unpinned_to_drop -= 1
        else:
            retained.append(entry)
    return retained


def _valid_entry(value: Any) -> bool:
    return (
        isinstance(value, dict)
        and value.get("schema_version") == SOLVER_HISTORY_SCHEMA_VERSION
        and isinstance(value.get("id"), str)
        and bool(value["id"])
        and isinstance(value.get("created_at"), str)
    )


def _read_entries_unlocked(path: Path, *, for_write: bool = False) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        return []
    except (OSError, UnicodeError) as exc:
        if for_write:
            raise SolverHistoryReadError("Solver history is unreadable; original file preserved") from exc
        logger.warning("Unable to read solver history %s: %s", path, exc)
        return []
    for line_number, line in enumerate(lines, start=1):
        if not line.strip():
            continue
        try:
            entry = json.loads(line)
        except json.JSONDecodeError as exc:
            if for_write:
                raise SolverHistoryReadError(
                    f"Invalid solver history line {line_number}; original file preserved"
                ) from exc
            logger.warning("Skipping invalid solver history line %s:%s: %s", path, line_number, exc)
            continue
        if not _valid_entry(entry):
            if for_write:
                raise SolverHistoryReadError(f"Invalid solver history entry {line_number}; original file preserved")
            logger.warning("Skipping invalid solver history entry %s:%s", path, line_number)
            continue
        entries.append(entry)
    return entries


def load_solver_history(path: Path) -> list[dict[str, Any]]:
    with _history_lock:
        return _read_entries_unlocked(path)


def append_solver_history(path: Path, entry: dict[str, Any], limit: int) -> None:
    if not _valid_entry(entry):
        raise ValueError("Invalid solver history entry")
    if limit < 0 or limit > MAX_SOLVER_HISTORY_LIMIT:
        raise ValueError("Invalid solver history limit")
    with _history_lock:
        entries = _read_entries_unlocked(path, for_write=True)
        if limit == 0:
            _replace_entries(path, _retain_history(entries, limit))
            return
        entries.append({**entry, "pinned": False})
        _replace_entries(path, _retain_history(entries, limit))


def trim_solver_history(path: Path, limit: int) -> int:
    if limit < 0 or limit > MAX_SOLVER_HISTORY_LIMIT:
        raise ValueError("Invalid solver history limit")
    with _history_lock:
        entries = _read_entries_unlocked(path, for_write=True)
        retained = _retain_history(entries, limit)
        if retained != entries:
            _replace_entries(path, retained)
        return len(retained)


def clear_solver_history(path: Path) -> int:
    with _history_lock:
        retained = [entry for entry in _read_entries_unlocked(path, for_write=True) if _is_pinned(entry)]
        _replace_entries(path, retained)
        return len(retained)


def set_solver_history_pinned(path: Path, entry_id: str, pinned: bool, limit: int) -> bool:
    if limit < 0 or limit > MAX_SOLVER_HISTORY_LIMIT:
        raise ValueError("Invalid solver history limit")
    with _history_lock:
        entries = _read_entries_unlocked(path, for_write=True)
        updated = False
        for index in range(len(entries) - 1, -1, -1):
            if entries[index]["id"] == entry_id:
                entries[index] = {**entries[index], "pinned": bool(pinned)}
                updated = True
                break
        if not updated:
            return False
        _replace_entries(path, _retain_history(entries, limit))
        return True


def solver_history_summaries(path: Path) -> list[dict[str, Any]]:
    summaries: list[dict[str, Any]] = []
    entries = list(reversed(load_solver_history(path)))
    entries.sort(key=lambda entry: not _is_pinned(entry))
    for entry in entries:
        setup = entry.get("setup") if isinstance(entry.get("setup"), dict) else {}
        result = entry.get("result") if isinstance(entry.get("result"), dict) else {}
        targets = result.get("targets_mg_per_l") if isinstance(result.get("targets_mg_per_l"), dict) else {}
        nitrogen_target = targets.get("N_total")
        if nitrogen_target is None:
            nitrogen_target = sum(float(targets.get(key, 0) or 0) for key in ("N_NO3", "N_NH4", "N_UREA"))
        summaries.append(
            {
                "id": entry["id"],
                "created_at": entry["created_at"],
                "pinned": _is_pinned(entry),
                **({"fingerprint": entry["fingerprint"]} if entry.get("fingerprint") else {}),
                "liters": result.get("liters", setup.get("liters", 0)),
                "solver_model": result.get("solver_model", ""),
                "targets_mg_per_l": {
                    "N_total": nitrogen_target,
                    "P": targets.get("P", 0),
                    "K": targets.get("K", 0),
                },
                "fertilizer_count": len(result.get("fertilizers") or []),
            }
        )
    return summaries


def solver_history_entry(path: Path, entry_id: str) -> dict[str, Any] | None:
    entry = next((entry for entry in reversed(load_solver_history(path)) if entry["id"] == entry_id), None)
    return None if entry is None else {**entry, "pinned": _is_pinned(entry)}


def snapshot_fingerprint(snapshot: dict) -> str:
    payload = json.dumps(snapshot, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def compare_solver_snapshots(before: dict, after: dict) -> list[dict[str, Any]]:
    changes: list[dict[str, Any]] = []

    def walk(left, right, path):
        if isinstance(left, dict) and isinstance(right, dict):
            for key in sorted(left.keys() | right.keys()):
                if key not in left or key not in right:
                    changes.append(
                        {
                            "path": [*path, key],
                            "before": left.get(key),
                            "after": right.get(key),
                            "before_present": key in left,
                            "after_present": key in right,
                        }
                    )
                else:
                    walk(left[key], right[key], [*path, key])
        elif left != right:
            changes.append({"path": path, "before": left, "after": right})

    walk(before, after, [])
    return changes


def accept_solver_snapshot(path: Path, entry_id: str, fingerprint: str, reason: str, accepted_at: str) -> dict | None:
    with _history_lock:
        entries = _read_entries_unlocked(path, for_write=True)
        for entry in entries:
            if entry["id"] != entry_id:
                continue
            snapshot = entry.get("snapshot")
            if not isinstance(snapshot, dict) or snapshot_fingerprint(snapshot) != fingerprint:
                raise ValueError("Snapshot fingerprint does not match the stored version")
            previous = entry.get("acceptance")
            if previous is not None:
                if previous["fingerprint"] != fingerprint or previous["reason"] != reason:
                    raise ValueError("Version already has a distinct acceptance")
                return previous
            acceptance = {"fingerprint": fingerprint, "reason": reason, "accepted_at": accepted_at}
            entry["acceptance"] = acceptance
            entry["pinned"] = True
            _replace_entries(path, entries)
            return acceptance
    return None
