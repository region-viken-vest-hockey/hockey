"""Where a canonical season lives below a season root, and which seasons exist there.

Callers above the persistence boundary ask these questions here instead of probing
for a canonical file by name.
"""

from __future__ import annotations

import os
from pathlib import Path

from .canonical_season_layout import MONOLITHIC_DECISIONS_FILE_NAME, SCHEDULE_FILE_NAME

DEFAULT_SEASON_ROOT = Path("season")
EXPORT_CONTEXT_FILE_NAME = "export_context.json"


def season_dir(season: str, *, root: str | os.PathLike[str] = DEFAULT_SEASON_ROOT) -> Path:
    return Path(root) / season


def swap_backup_dir(season_directory: Path) -> Path:
    """Where a commit keeps the previous state while it swaps the season directory."""

    return season_directory.parent / f".{season_directory.name}.backup"


def stored_season_dir(season: str, *, root: str | os.PathLike[str] = DEFAULT_SEASON_ROOT) -> Path:
    """The directory that holds the season's last durable state right now.

    During a commit, or after a writer was killed in the middle of one, the season
    directory is absent and the previous state is in the backup; the next locked read
    restores it. Such a season exists and must never be taken for a missing one.
    """

    directory = season_dir(season, root=root)
    backup = swap_backup_dir(directory)
    return backup if not directory.exists() and backup.is_dir() else directory


def schedule_path(season: str, *, root: str | os.PathLike[str] = DEFAULT_SEASON_ROOT) -> Path:
    return season_dir(season, root=root) / SCHEDULE_FILE_NAME


def decisions_path(season: str, *, root: str | os.PathLike[str] = DEFAULT_SEASON_ROOT) -> Path:
    return season_dir(season, root=root) / MONOLITHIC_DECISIONS_FILE_NAME


def export_context_path(season: str, *, root: str | os.PathLike[str] = DEFAULT_SEASON_ROOT) -> Path:
    """The presentation snapshot promoted with the season.

    It is written once at promotion and holds no operational fact, so it is neither a
    manifest partition nor part of the canonical revision.
    """

    return season_dir(season, root=root) / EXPORT_CONTEXT_FILE_NAME


def season_exists(season: str, *, root: str | os.PathLike[str] = DEFAULT_SEASON_ROOT) -> bool:
    """True when a promoted schedule is stored for ``season``, in either layout."""

    return (stored_season_dir(season, root=root) / SCHEDULE_FILE_NAME).exists()


def list_season_ids(root: str | os.PathLike[str] = DEFAULT_SEASON_ROOT) -> list[str]:
    """Every season with a promoted schedule under ``root``, in name order."""

    base = Path(root)
    if not base.is_dir():
        return []
    # Other dot-directories are the store's own staging copies.
    names = {child.name for child in base.iterdir()}
    names = {name for name in names if not name.startswith(".")} | {
        name[1 : -len(".backup")] for name in names if name.startswith(".") and name.endswith(".backup")
    }
    return sorted(name for name in names if season_exists(name, root=base))


__all__ = [
    "DEFAULT_SEASON_ROOT",
    "EXPORT_CONTEXT_FILE_NAME",
    "decisions_path",
    "export_context_path",
    "list_season_ids",
    "schedule_path",
    "season_dir",
    "season_exists",
    "stored_season_dir",
    "swap_backup_dir",
]
