"""Local manual climate readings, shared by desktop HTTP and browser WASM."""

from __future__ import annotations

import json
from datetime import date, datetime, timezone
from pathlib import Path
from threading import RLock

from .data_io import _atomic_write_text
from .science_reference.climate_core.climate_monitor import climate_reading
from .science_reference.climate_core.manual_entry import ManualClimateReading

_LOCK = RLock()
_MAX_DAILY_READINGS = 5000


class JournalConflict(ValueError):
    """An existing reading cannot be silently replaced."""


def _instant(reading: ManualClimateReading) -> datetime:
    return datetime.fromisoformat(reading.timestamp.replace("Z", "+00:00")).astimezone(timezone.utc)


def _path(root: Path, day: date) -> Path:
    return root / "climate_journal" / f"{day.isoformat()}.json"


def _read(path: Path) -> list[ManualClimateReading]:
    try:
        records = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return []
    if not isinstance(records, list) or len(records) > _MAX_DAILY_READINGS:
        raise ValueError("Invalid daily climate journal")
    return [ManualClimateReading.model_validate(item) for item in records]


def save_reading(root: Path, reading: ManualClimateReading) -> bool:
    """Return whether a reading was inserted. An identical retry is safe."""
    timestamp = datetime.fromisoformat(reading.timestamp.replace("Z", "+00:00"))
    normalized = reading.model_copy(
        update={
            "timestamp": timestamp.isoformat(),
            "zone_id": reading.zone_id.strip(),
            "station_id": reading.station_id.strip() if reading.station_id else None,
        }
    )
    path = _path(root, timestamp.date())
    instant = _instant(normalized)
    with _LOCK:
        records = _read(path)
        for previous in records:
            if (
                previous.zone_id == normalized.zone_id
                and previous.station_id == normalized.station_id
                and _instant(previous) == instant
            ):
                if previous.model_dump(exclude={"timestamp"}) == normalized.model_dump(exclude={"timestamp"}):
                    return False
                raise JournalConflict("A different reading already exists for this zone, station and time")
        if len(records) >= _MAX_DAILY_READINGS:
            raise JournalConflict("The daily journal is full")
        records.append(normalized)
        _atomic_write_text(path, json.dumps([r.model_dump(exclude_none=True) for r in records], ensure_ascii=False))
        return True


def load_day(root: Path, day: date, zone: str, station: str | None) -> list[dict]:
    records = sorted(_read(_path(root, day)), key=_instant)
    return [
        {
            "reading": reading.model_dump(exclude_none=True),
            "physics": climate_reading(reading.air_temp_c, reading.rh_percent, reading.leaf_temp_c),
        }
        for reading in records
        if reading.zone_id == zone.strip() and reading.station_id == (station.strip() or None if station else None)
    ]
