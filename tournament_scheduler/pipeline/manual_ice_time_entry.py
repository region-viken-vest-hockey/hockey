"""Save a club's hand-entered ice times as a manual snapshot in the workspace."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from tournament_scheduler.application.ice_time_sources.authority import Authority
from tournament_scheduler.application.ice_time_sources.diff import SnapshotDiff, diff_snapshots
from tournament_scheduler.application.ports.common import PortError, PortErrorCode
from tournament_scheduler.application.ports.ice_time import Completeness, SourceScope
from tournament_scheduler.infrastructure.ice_time.file_import import import_snapshot
from tournament_scheduler.infrastructure.ice_time.manual import ManualSnapshotStore, build_manual_snapshot
from tournament_scheduler.infrastructure.ice_time.snapshot import IceTimeSnapshot

from ..clubs.registry import get_club

_ASCII = str.maketrans({"æ": "ae", "ø": "o", "å": "a"})


@dataclass(frozen=True)
class IceTimeEntry:
    """One operator statement: these are the club's ice times for this period."""

    club: str
    file: Path
    first_day: date
    last_day: date
    entered_by: str
    captured_at: datetime
    complete_until: date | None = None  # set only when the list is confirmed as complete
    timezone: str = "Europe/Oslo"


def source_id_for_club(club: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", club.lower().translate(_ASCII)).strip("-")


def build_entry_snapshot(entry: IceTimeEntry) -> IceTimeSnapshot:
    """Validate the whole file; one bad row rejects it."""
    club = get_club(entry.club)
    zone = ZoneInfo(entry.timezone)
    scope = SourceScope(club.arena, datetime.combine(entry.first_day, time(), zone),
                        datetime.combine(entry.last_day + timedelta(days=1), time(), zone))
    authority = None
    if entry.complete_until is not None:
        authority = Authority(
            entry.entered_by, "complete list of offered ice time", entry.captured_at,
            datetime.combine(entry.complete_until + timedelta(days=1), time(), zone),
            scope.venue_id, scope.from_date, scope.to_date, entry.file.name,
        )
    imported = import_snapshot(
        entry.file, source_id=source_id_for_club(club.club), timezone=entry.timezone, scope=scope,
        captured_at=entry.captured_at, authority=authority,
        defaults={"venue_id": club.arena, "kind": "available"},
    )
    return build_manual_snapshot(
        source_id=imported.source.source_id, actor=entry.entered_by, timezone=entry.timezone, scope=scope,
        windows=[(w.starts_at, w.ends_at, w.kind) for w in imported.windows],
        authority=authority, captured_at=entry.captured_at, document=entry.file.name,
        revision=imported.source.fingerprint,
    )


def save_entry(entry: IceTimeEntry, directory: Path, *, dry_run: bool) -> tuple[IceTimeSnapshot, SnapshotDiff]:
    """Replace the club's saved ice times and return what changed. Bookings are never touched."""
    snapshot = build_entry_snapshot(entry)
    store = ManualSnapshotStore(directory)
    try:
        current = store.load(snapshot.source.source_id)
    except PortError as exc:
        if exc.code is not PortErrorCode.NOT_FOUND:
            raise
        current = None
    if dry_run:
        return snapshot, diff_snapshots(
            current.windows if current else (), snapshot.windows,
            current.completeness if current else Completeness.UNKNOWN, snapshot.completeness,
            (), (), current.authority if current else None, snapshot.authority,
        )
    return snapshot, store.replace(snapshot, current.revision if current else None)


__all__ = ["IceTimeEntry", "build_entry_snapshot", "save_entry", "source_id_for_club"]
