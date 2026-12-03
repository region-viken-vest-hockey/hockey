"""Local revision snapshot recording, lookup and retention."""

from __future__ import annotations

import json
from datetime import datetime, timezone

from tournament_scheduler.infrastructure.canonical_season_store import (
    CanonicalSeasonSnapshot,
)

from .local_store_support import (
    _compute_fingerprint,
    _revision_snapshot_path,
    _revisions_dir,
)
from .local_store_io import (
    _atomic_write_json,
    _read_json,
)


def list_revisions(self, season: str) -> list[str]:
    """List all recorded revisions for season, newest first."""
    rev_dir = _revisions_dir(self.config, season)
    if not rev_dir.exists():
        return []
    revisions = []
    for path in rev_dir.glob("*.json"):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            rev = data.get("revision")
            if rev:
                revisions.append((rev, data.get("created_at", "")))
        except (json.JSONDecodeError, OSError):
            continue
    revisions.sort(key=lambda x: x[1], reverse=True)
    return [r[0] for r in revisions]


def load_at_revision(self, season: str, revision: str) -> CanonicalSeasonSnapshot | None:
    """Load canonical state at a specific revision."""
    if not revision:
        return None
    path = _revision_snapshot_path(self.config, season, revision)
    data = _read_json(path)
    if data is None or data.get("revision") != revision:
        return None
    return CanonicalSeasonSnapshot(
        season=data.get("season", season),
        schedule=data.get("schedule", {}),
        decisions=data.get("decisions", {}),
        export_context=data.get("export_context"),
    )


def _record_revision_snapshot(self, season: str, revision: str, snapshot: CanonicalSeasonSnapshot) -> None:
    """Record a revision snapshot."""
    if not revision:
        return  # A legacy aggregate without identity cannot attest a history entry.
    path = _revision_snapshot_path(self.config, season, revision)
    data = {
        "revision": revision,
        "season": season,
        "schedule": snapshot.schedule,
        "decisions": snapshot.decisions,
        "export_context": snapshot.export_context,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "fingerprint": _compute_fingerprint(snapshot.schedule),
    }
    _atomic_write_json(path, data)


def _prune_history(self, season: str) -> None:
    """Prune old revision snapshots beyond max_history_entries."""
    if self.config.max_history_entries <= 0:
        return
    revisions = self.list_revisions(season)
    if len(revisions) > self.config.max_history_entries:
        rev_dir = _revisions_dir(self.config, season)
        for rev in revisions[self.config.max_history_entries:]:
            (rev_dir / f"{rev}.json").unlink(missing_ok=True)
