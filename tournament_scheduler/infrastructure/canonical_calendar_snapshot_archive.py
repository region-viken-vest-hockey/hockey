"""Durable, content-addressed archive of pre-refresh calendar evidence snapshots.

``season refresh-calendars`` replaces a promoted season's calendar evidence in
place. The canonical files keep only bounded provenance (per-source summaries,
timestamps and fingerprints) so they stay reviewable, but an audit must also be
able to reconstruct *what evidence was replaced* -- including the first refresh
of a season promoted before ``calendar_evidence`` existed, when no previous
source summary was ever recorded. The complete previous calendar payload and
source-policy snapshot is therefore stored here, addressed by the stable SHA-256
of its canonical JSON serialization and referenced from the refreshed calendar
evidence record.

The archive lives under ``season/<season>/evidence/calendar/`` and is therefore
Git-tracked with the canonical state. The canonical-season store carries the
whole ``evidence/`` tree forward by hardlink or copy on every atomic commit, and
:func:`calendar_snapshot_content` lets the refresh commit install a new snapshot
in the *same* locked directory swap as ``schedule.json``/``decisions.json``, so a
reference and its artifact are never written as two separate boundaries. The
stored checksum is re-verified on read, the reference path/digest is enforced,
and a missing or invalid referenced snapshot is an explicit error rather than
silently treated as absent.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Mapping

from tournament_scheduler.infrastructure.canonical_calendar_chunks import (
    CALENDAR_ARCHIVE,
    is_digest,
    read_calendar_chunk,
    restore_calendar_sequences,
    split_calendar_sequences,
)
from tournament_scheduler.infrastructure.canonical_season_store import (
    DEFAULT_SEASON_ROOT,
)
from tournament_scheduler.pipeline.fingerprints import stable_payload_sha256

ARCHIVE_SCHEMA_VERSION = 2
CALENDAR_SUBDIR = "calendar"


class CalendarSnapshotArchiveError(RuntimeError):
    """Raised when referenced calendar snapshot evidence is missing or invalid."""


def _json_bytes(payload: Mapping[str, Any]) -> bytes:
    return (json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode("utf-8")


def calendar_snapshots_dir(season: str, *, root: str | os.PathLike[str] = DEFAULT_SEASON_ROOT) -> Path:
    return Path(root) / season / CALENDAR_ARCHIVE


def calendar_snapshot_ref(snapshot: Mapping[str, Any]) -> dict[str, Any]:
    """Return the content-addressed reference for *snapshot* without writing."""

    digest = stable_payload_sha256(snapshot)
    return {
        "schema_version": ARCHIVE_SCHEMA_VERSION,
        "algorithm": "sha256",
        "sha256": digest,
        "path": f"{CALENDAR_ARCHIVE}/snapshots/{digest}.json",
    }


def calendar_snapshot_content(
    snapshot: Mapping[str, Any],
) -> tuple[dict[str, Any], dict[str, bytes]]:
    """Return the reference and all immutable files for the atomic commit."""

    ref = calendar_snapshot_ref(snapshot)
    inline_snapshot = dict(snapshot)
    sequences = []
    files: dict[str, bytes] = {}
    calendar = snapshot.get("calendar_payload")
    if isinstance(calendar, dict):
        inline_snapshot["calendar_payload"], sequences, files = split_calendar_sequences(calendar)
    files[ref["path"]] = _json_bytes(
        {
            "schema_version": ARCHIVE_SCHEMA_VERSION,
            "snapshot_hash": ref["sha256"],
            "snapshot": inline_snapshot,
            "sequences": sequences,
        }
    )
    return ref, files


def load_calendar_snapshot(
    season: str,
    ref: Mapping[str, Any],
    *,
    root: str | os.PathLike[str] = DEFAULT_SEASON_ROOT,
) -> dict[str, Any]:
    """Read and verify one referenced pre-refresh snapshot.

    Raises :class:`CalendarSnapshotArchiveError` when the reference is missing,
    the file is absent, or the stored content hash does not match the file bytes.
    """

    if not isinstance(ref, Mapping):
        raise CalendarSnapshotArchiveError("Calendar snapshot reference is not an object")
    expected = str(ref.get("sha256") or "")
    relative_path = str(ref.get("path") or "")
    if not is_digest(expected):
        raise CalendarSnapshotArchiveError(f"Calendar snapshot reference has an invalid SHA-256 digest: {expected!r}")
    versions_by_path = {
        f"{CALENDAR_ARCHIVE}/{expected}.json": 1,
        f"{CALENDAR_ARCHIVE}/snapshots/{expected}.json": ARCHIVE_SCHEMA_VERSION,
    }
    version = versions_by_path.get(relative_path)
    if version is None:
        raise CalendarSnapshotArchiveError(
            f"Calendar snapshot reference path does not match its content digest: {relative_path}"
        )
    directory = Path(root) / season
    path = directory / relative_path
    if path.resolve() != directory.resolve() / relative_path:
        raise CalendarSnapshotArchiveError(f"Calendar snapshot path must not traverse a symlink: {relative_path}")
    if version == 1 and not path.exists():
        # A re-encoded season no longer holds the legacy file; the snapshot is
        # content-addressed, so the same digest resolves to its chunked form.
        relative_path = f"{CALENDAR_ARCHIVE}/snapshots/{expected}.json"
        version, path = ARCHIVE_SCHEMA_VERSION, directory / relative_path
    if not path.exists():
        raise CalendarSnapshotArchiveError(f"Referenced calendar snapshot archive is missing: {relative_path}")
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise CalendarSnapshotArchiveError(f"Referenced calendar snapshot archive is not readable JSON: {exc}") from exc
    if not isinstance(payload, Mapping):
        raise CalendarSnapshotArchiveError("Referenced calendar snapshot archive is not a JSON object")
    stored = payload.get("snapshot_hash")
    snapshot = payload.get("snapshot")
    if stored != expected or payload.get("schema_version") != version or not isinstance(snapshot, dict):
        raise CalendarSnapshotArchiveError(f"Referenced calendar snapshot archive is corrupt or stale: {relative_path}")
    if version == ARCHIVE_SCHEMA_VERSION:
        sequences = payload.get("sequences")
        calendar = snapshot.get("calendar_payload")
        if isinstance(calendar, dict):
            try:
                restore_calendar_sequences(calendar, sequences, lambda name: read_calendar_chunk(directory, name))
            except (OSError, ValueError) as exc:
                raise CalendarSnapshotArchiveError(f"Could not restore calendar snapshot chunks: {exc}") from exc
        elif sequences != []:
            raise CalendarSnapshotArchiveError("Invalid calendar snapshot chunk manifest")
    if stable_payload_sha256(snapshot) != expected:
        raise CalendarSnapshotArchiveError(f"Referenced calendar snapshot archive is corrupt or stale: {relative_path}")
    return dict(snapshot)


__all__ = [
    "ARCHIVE_SCHEMA_VERSION",
    "CALENDAR_SUBDIR",
    "CalendarSnapshotArchiveError",
    "calendar_snapshot_content",
    "calendar_snapshot_ref",
    "calendar_snapshots_dir",
    "load_calendar_snapshot",
]
