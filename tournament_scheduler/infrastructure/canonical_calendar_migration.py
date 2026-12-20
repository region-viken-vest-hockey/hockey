"""One-off re-encoding of a season's calendar evidence storage.

Two independent steps, both lossless and both leaving the canonical revision and
every fingerprint unchanged:

* ``schedule.json`` is rewritten through the canonical store so its embedded
  calendar problem becomes chunk references (see
  :mod:`canonical_schedule_calendar`); the logical payload is compared before
  and after.
* legacy snapshot archives are re-encoded as described below.

Legacy (schema 1) archives are one pretty-printed file per replaced snapshot,
near-identical to each other. This rewrites each as a chunked manifest in the
content-addressed archive and removes the legacy file. Snapshot identity
(``previous_snapshot.sha256``) does not change, references to the legacy path
keep resolving by digest, and nothing in ``schedule.json``/``decisions`` is
touched, so the canonical revision is unchanged.

Every re-encoded snapshot is read back and compared to the legacy original
before that original is removed. Run under the season lock::

    python -m tournament_scheduler.infrastructure.canonical_calendar_migration \\
        <season> --root season [--dry-run]
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import tempfile
from pathlib import Path
from typing import Any

from tournament_scheduler.infrastructure.canonical_calendar_chunks import CALENDAR_ARCHIVE
from tournament_scheduler.infrastructure.canonical_calendar_snapshot_archive import (
    CalendarSnapshotArchiveError,
    calendar_snapshot_content,
    load_calendar_snapshot,
)
from tournament_scheduler.infrastructure.canonical_season_layout import SeasonStateError
from tournament_scheduler.season.state import canonical_state_revision
from tournament_scheduler.infrastructure.canonical_season_store import (
    DEFAULT_SEASON_ROOT,
    CanonicalSeasonStore,
    _season_directory_lock,
    _write_season_state_locked,
)

_LEGACY_NAME = re.compile(r"([0-9a-f]{64})\.json")


def _install(directory: Path, relative: str, data: bytes) -> bool:
    target = directory / relative
    if target.exists():
        if target.read_bytes() != data:
            raise CalendarSnapshotArchiveError(f"Refusing to replace differing archive file {relative}")
        return False
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix=f".{target.name}.", suffix=".tmp", dir=target.parent)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(name, target)
    finally:
        Path(name).unlink(missing_ok=True)
    return True


def reencode_calendar_snapshots(
    season: str, *, root: Any = DEFAULT_SEASON_ROOT, dry_run: bool = False
) -> dict[str, Any]:
    """Re-encode every legacy snapshot archive of one season; idempotent."""

    directory = CanonicalSeasonStore(root).directory(season)
    archive = directory / CALENDAR_ARCHIVE
    report: dict[str, Any] = {
        "season": season,
        "snapshots": 0,
        "bytes_before": 0,
        "bytes_added": 0,
        "dry_run": dry_run,
    }
    with _season_directory_lock(directory):
        legacy = (
            sorted(path for path in archive.glob("*.json") if _LEGACY_NAME.fullmatch(path.name) and path.is_file())
            if archive.is_dir()
            else []
        )
        for path in legacy:
            digest = path.stem
            ref = {"path": f"{CALENDAR_ARCHIVE}/{path.name}", "sha256": digest}
            snapshot = load_calendar_snapshot(season, ref, root=root)
            new_ref, files = calendar_snapshot_content(snapshot)
            report["snapshots"] += 1
            report["bytes_before"] += path.stat().st_size
            if dry_run:
                report["bytes_added"] += sum(
                    len(data) for name, data in files.items() if not (directory / name).exists()
                )
                continue
            for name, data in files.items():
                if _install(directory, name, data):
                    report["bytes_added"] += len(data)
            if load_calendar_snapshot(season, new_ref, root=root) != snapshot:
                raise CalendarSnapshotArchiveError(f"Re-encoded snapshot {digest} differs from its original")
            path.unlink()
    return report


def reencode_season_calendar_evidence(
    season: str, *, root: Any = DEFAULT_SEASON_ROOT, dry_run: bool = False
) -> dict[str, Any]:
    """Re-encode ``schedule.json`` and the legacy snapshot archives of one season."""

    store = CanonicalSeasonStore(root)
    snapshot = store.load(season)
    revision = canonical_state_revision(snapshot.schedule, snapshot.decisions)
    if not dry_run:
        with _season_directory_lock(store.directory(season)):
            _write_season_state_locked(
                store.directory(season),
                snapshot.schedule,
                snapshot.decisions,
                require_absent=False,
                export_context=snapshot.export_context,
                expected_revision=revision,
                reencode_schedule=True,
            )
        after = store.load(season)
        if (after.schedule, after.decisions, after.export_context) != (
            snapshot.schedule,
            snapshot.decisions,
            snapshot.export_context,
        ) or canonical_state_revision(after.schedule, after.decisions) != revision:
            raise SeasonStateError(f"Re-encoding {season} changed its canonical facts")
    report = reencode_calendar_snapshots(season, root=root, dry_run=dry_run)
    return {**report, "canonical_state_revision": revision}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Re-encode legacy calendar snapshot archives")
    parser.add_argument("season")
    parser.add_argument("--root", default=str(DEFAULT_SEASON_ROOT))
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    print(json.dumps(reencode_season_calendar_evidence(args.season, root=args.root, dry_run=args.dry_run), indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
