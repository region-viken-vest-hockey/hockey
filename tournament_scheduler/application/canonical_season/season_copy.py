"""Copy one promoted season into another store, with proof that nothing changed.

This is the only way a season moves from the repository-backed root to a local store
(or back): an explicit one-time copy. It never links the two stores, never writes to the
source, and refuses a destination that already holds the season, so there is never a
second writer for the same facts.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, Mapping

from tournament_scheduler.application.ports.store_config import LocalStoreConfig
from tournament_scheduler.infrastructure.canonical_season_store import CanonicalSeasonStore, SeasonStateError
from tournament_scheduler.infrastructure.store_factory import make_local_store_adapter
from tournament_scheduler.season.state import canonical_state_revision

_EVIDENCE = "evidence"


def _evidence_files(directory: Path) -> dict[str, bytes]:
    """Every retained evidence file, keyed by its path below the season directory."""

    files: dict[str, bytes] = {}
    root = directory / _EVIDENCE
    for path in sorted(root.rglob("*")) if root.is_dir() else ():
        if path.is_symlink():
            raise SeasonStateError(f"Refusing to copy evidence through a symbolic link: {path.name}")
        if path.is_file():
            files[path.relative_to(directory).as_posix()] = path.read_bytes()
    return files


def _digest(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()


def _facts(snapshot: Any, evidence: Mapping[str, bytes]) -> dict[str, str]:
    """One digest per independently owned group of facts, so a difference can be named."""

    facts = {f"schedule.{key}": _digest(value) for key, value in snapshot.schedule.items()}
    facts |= {f"decisions.{key}": _digest(value) for key, value in snapshot.decisions.items()}
    facts["export_context"] = _digest(snapshot.export_context)
    facts["canonical_revision"] = canonical_state_revision(snapshot.schedule, snapshot.decisions)
    facts |= {name: hashlib.sha256(data).hexdigest() for name, data in evidence.items()}
    return facts


def _differences(source: Mapping[str, str], copy: Mapping[str, str]) -> list[str]:
    # The destination may encode the same facts with chunk files the source did not need.
    chunks = {name for name in copy if name not in source and name.startswith(f"{_EVIDENCE}/") and "/chunks/" in name}
    return sorted(name for name in (source.keys() | copy.keys()) - chunks if source.get(name) != copy.get(name))


def copy_season(
    season: str,
    *,
    source_root: str | Path,
    destination_root: str | Path,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Copy ``season`` to a local store and compare every fact before reporting success."""

    source = CanonicalSeasonStore(source_root)
    if Path(source_root).resolve() == Path(destination_root).resolve():
        raise SeasonStateError("The source and the destination are the same season root")
    if not source.has_state(season):
        raise SeasonStateError(f"Season {season} does not exist in {source_root}")
    if CanonicalSeasonStore(destination_root).has_state(season):
        raise SeasonStateError(f"Season {season} already exists in the destination; it was not changed")

    snapshot = source.load(season)
    evidence = _evidence_files(source.directory(season))
    before = _facts(snapshot, evidence)
    report: dict[str, Any] = {
        "season": season,
        "dry_run": dry_run,
        "copied": False,
        "canonical_revision": before["canonical_revision"],
        "tournaments": len((snapshot.schedule.get("plan") or {}).get("tournaments") or []),
        "history_events": len(snapshot.decisions.get("history") or []),
        "evidence_files": len(evidence),
        "compared_facts": len(before),
    }
    if dry_run:
        return report

    destination = make_local_store_adapter(LocalStoreConfig(data_root=destination_root))
    destination.write(snapshot, require_absent=True, extra_evidence=evidence)
    copy = destination.load(season)
    differences = _differences(before, _facts(copy, _evidence_files(CanonicalSeasonStore(destination_root).directory(season))))
    changed_meanwhile = _facts(source.load(season), evidence)["canonical_revision"] != before["canonical_revision"]
    if differences or changed_meanwhile:
        reason = "the source changed during the copy" if changed_meanwhile else f"these facts differ: {', '.join(differences[:10])}"
        raise SeasonStateError(
            f"The copy of {season} is not usable because {reason}. Remove it from the destination and copy again; "
            "the source is unchanged"
        )
    return {**report, "copied": True}


__all__ = ["copy_season"]
