"""Which files the evidence archives of a season hold, and removal of the ones that were replaced."""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any, Collection

from tournament_scheduler.infrastructure.canonical_calendar_chunks import CALENDAR_ARCHIVE, is_digest
from tournament_scheduler.infrastructure.canonical_compaction_backup import BACKUP_SUBDIR
from tournament_scheduler.infrastructure.canonical_season_store import _season_directory_lock


def archived_snapshot_refs(season_directory: Path) -> dict[str, dict[str, Any]]:
    """A reference to every stored calendar snapshot, by digest, in both archive encodings."""

    archive = season_directory / CALENDAR_ARCHIVE
    return {
        path.stem: {"sha256": path.stem, "path": path.relative_to(season_directory).as_posix()}
        for path in [*sorted(archive.glob("*.json")), *sorted(archive.glob("snapshots/*.json"))]
        if is_digest(path.stem)
    }


def remove_replaced_evidence(
    season_directory: Path, *, calendar_files: Collection[str], backup_ids: Collection[str], dry_run: bool = False
) -> int:
    """Delete calendar files and compaction backups that are not named; return how many files.

    Ordinary commits never delete evidence. This is for a commit that replaced it, and runs
    after that commit, so an interruption leaves files too many and never too few.
    """

    with _season_directory_lock(season_directory):
        replaced = [
            path
            for path in sorted((season_directory / CALENDAR_ARCHIVE).rglob("*.json"))
            if path.relative_to(season_directory).as_posix() not in calendar_files
        ]
        backups = [
            path
            for path in sorted((season_directory / "evidence" / BACKUP_SUBDIR).glob("*"))
            if is_digest(path.name) and path.name not in backup_ids
        ]
        count = len(replaced) + sum(1 for backup in backups for path in backup.rglob("*") if path.is_file())
        if not dry_run:
            for path in replaced:
                path.unlink()
            for backup in backups:
                shutil.rmtree(backup)
        return count


__all__ = ["archived_snapshot_refs", "remove_replaced_evidence"]
