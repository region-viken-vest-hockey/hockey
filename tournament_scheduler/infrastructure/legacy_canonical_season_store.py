"""Legacy adapter for the existing CanonicalSeasonStore.

This adapter wraps the unchanged ``CanonicalSeasonStore`` to satisfy the
extended :class:`tournament_scheduler.application.ports.store.CanonicalStorePort`
contract. It delegates to the existing store for core operations and provides
minimal implementations for new port methods.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Mapping

from tournament_scheduler.application.ports.store import CanonicalStorePort
from tournament_scheduler.infrastructure.canonical_season_store import (
    CanonicalSeasonSnapshot,
    CanonicalSeasonStore,
    DEFAULT_SEASON_ROOT,
    SeasonStateError,
)
from tournament_scheduler.infrastructure.canonical_season_layout import (
    LAYOUT_MONOLITHIC,
    LAYOUT_PARTITIONED,
    detect_layout,
)
from tournament_scheduler.infrastructure.canonical_season_migration import migrate_season_to_partitioned
from tournament_scheduler.infrastructure.canonical_revision_history import (
    load_canonical_schedule_at_revision,
    revision_snapshot_path,
)
from tournament_scheduler.infrastructure.canonical_compaction_backup import (
    create_compaction_backup,
    list_compaction_backups,
    load_compaction_backup,
)
from tournament_scheduler.season.state import canonical_state_revision


class LegacyCanonicalSeasonStore:
    """Adapter wrapping the legacy CanonicalSeasonStore for the extended port."""

    def __init__(self, root: str | Path = DEFAULT_SEASON_ROOT) -> None:
        self.root = Path(root).resolve()
        self._store = CanonicalSeasonStore(self.root)

    # -- CanonicalStorePort protocol methods --

    def has_state(self, season: str) -> bool:
        return self._store.has_state(season)

    def load(self, season: str) -> CanonicalSeasonSnapshot:
        return self._store.load(season)

    def write(
        self,
        snapshot: CanonicalSeasonSnapshot,
        *,
        require_absent: bool = False,
        expected_revision: str | None = None,
        extra_evidence: Mapping[str, bytes] | None = None,
    ) -> None:
        from tournament_scheduler.application.ports.common import PortError, PortErrorCode
        from tournament_scheduler.infrastructure.canonical_season_store import (
            CanonicalRevisionConflictError,
            CanonicalCommitDurabilityError,
        )
        try:
            self._store.write(
                snapshot,
                require_absent=require_absent,
                expected_revision=expected_revision,
                extra_evidence=extra_evidence,
            )
        except CanonicalRevisionConflictError as exc:
            raise PortError(PortErrorCode.REVISION_CONFLICT, str(exc)) from exc
        except SeasonStateError as exc:
            if "already exists" in str(exc):
                raise PortError(PortErrorCode.UNAVAILABLE, str(exc)) from exc
            raise PortError(PortErrorCode.UNAVAILABLE, f"Write failed: {exc}") from exc
        except CanonicalCommitDurabilityError as exc:
            raise PortError(PortErrorCode.UNAVAILABLE, f"Committed but durability uncertain: {exc}") from exc

    def revision(self, season: str) -> str | None:
        if not self.has_state(season):
            return None
        snapshot = self._store.load(season)
        return canonical_state_revision(snapshot.schedule, snapshot.decisions)

    def fingerprint(self, season: str) -> str | None:
        if not self.has_state(season):
            return None
        snapshot = self._store.load(season)
        return str(snapshot.schedule.get("fingerprint") or "")

    def layout(self, season: str) -> str:
        return self._store.layout(season)

    def has_decisions(self, season: str) -> bool:
        return self._store.has_decisions(season)

    def decisions_bytes(self, season: str) -> bytes:
        return self._store.decisions_bytes(season)

    def load_export_context(self, season: str) -> dict[str, Any] | None:
        return self._store.load_export_context(season)

    def list_revisions(self, season: str) -> list[str]:
        rev_dir = revision_snapshot_path(season, "", season_root=self.root).parent
        revisions = []
        if rev_dir.exists():
            for path in rev_dir.glob("*.json"):
                try:
                    rev = path.stem
                    schedule = load_canonical_schedule_at_revision(season, rev, season_root=self.root)
                    if schedule is not None:
                        revisions.append(rev)
                except Exception:
                    continue
        return revisions

    def load_at_revision(self, season: str, revision: str) -> CanonicalSeasonSnapshot | None:
        rev_path = revision_snapshot_path(season, revision, season_root=self.root)
        if rev_path.exists():
            try:
                import json
                data = json.loads(rev_path.read_text(encoding="utf-8"))
                return CanonicalSeasonSnapshot(
                    season=data.get("season", season),
                    schedule=data.get("schedule", {}),
                    decisions=data.get("decisions", {}),
                    export_context=data.get("export_context"),
                )
            except (json.JSONDecodeError, OSError):
                pass
        return None

    def create_backup(self, season: str, *, label: str | None = None) -> str:
        from tournament_scheduler.application.ports.common import PortError, PortErrorCode
        if not self.has_state(season):
            raise PortError(PortErrorCode.NOT_FOUND, f"No canonical state to backup for season '{season}'")
        snapshot = self._store.load(season)
        revision = canonical_state_revision(snapshot.schedule, snapshot.decisions)
        fingerprint = str(snapshot.schedule.get("fingerprint") or "")
        decisions_bytes = self._store.decisions_bytes(season)
        manifest = create_compaction_backup(
            season=season,
            decisions_bytes=decisions_bytes,
            source_canonical_revision=revision,
            schedule_fingerprint=fingerprint,
            original_path=str(self._store.decisions_path(season)),
            actor="operator",
            note=label or "manual backup",
            created_at=__import__("datetime").datetime.now(__import__("datetime").timezone.utc).isoformat(),
            history_event_count=len(snapshot.decisions.get("history", [])),
            compacted_event_indices=[],
            archived_evidence_hashes=[],
            root=self.root,
        )
        return manifest["backup_id"]

    def restore_backup(self, season: str, backup_id: str) -> None:
        from tournament_scheduler.application.ports.common import PortError, PortErrorCode
        try:
            manifest, decisions_bytes = load_compaction_backup(season, backup_id, root=self.root)
        except Exception as exc:
            raise PortError(PortErrorCode.NOT_FOUND, f"Backup '{backup_id}' not found: {exc}") from exc
        revision = manifest["source_canonical_revision"]
        schedule = load_canonical_schedule_at_revision(season, revision, season_root=self.root)
        if schedule is None:
            raise PortError(PortErrorCode.UNAVAILABLE, f"Cannot load schedule for revision {revision}")
        export_context = self._store.load_export_context(season)
        restored_snapshot = CanonicalSeasonSnapshot(
            season=season,
            schedule=schedule,
            decisions=__import__("json").loads(decisions_bytes.decode("utf-8")),
            export_context=export_context,
        )
        self.write(restored_snapshot, require_absent=False)

    def list_backups(self, season: str) -> list[Mapping[str, Any]]:
        return list_compaction_backups(season, root=self.root)

    def projection(self, season: str, *, include: frozenset[str] | None = None) -> Mapping[str, Any]:
        from tournament_scheduler.application.ports.common import PortError, PortErrorCode
        if not self.has_state(season):
            raise PortError(PortErrorCode.NOT_FOUND, f"No canonical state found for season '{season}'")
        snapshot = self._store.load(season)
        projection = {
            "season": season,
            "revision": canonical_state_revision(snapshot.schedule, snapshot.decisions),
            "fingerprint": str(snapshot.schedule.get("fingerprint") or ""),
            "layout": self._store.layout(season),
            "has_export_context": snapshot.export_context is not None,
        }
        if include is None or "schedule" in include:
            projection["schedule"] = snapshot.schedule
        if include is None or "decisions" in include:
            projection["decisions"] = snapshot.decisions
        if include is None or "export_context" in include:
            projection["export_context"] = snapshot.export_context
        return projection

    def migrate(self, season: str, *, target_layout: str) -> Mapping[str, Any]:
        from tournament_scheduler.application.ports.common import PortError, PortErrorCode
        if target_layout not in (LAYOUT_MONOLITHIC, LAYOUT_PARTITIONED):
            raise PortError(PortErrorCode.UNAVAILABLE, f"Unknown target layout: {target_layout}")
        current_layout = self._store.layout(season)
        if current_layout == target_layout:
            return {"season": season, "layout": target_layout, "migrated": False}
        if target_layout == LAYOUT_PARTITIONED:
            try:
                result = migrate_season_to_partitioned(season, root=self.root)
                return result
            except SeasonStateError as exc:
                raise PortError(PortErrorCode.UNAVAILABLE, f"Migration failed: {exc}") from exc
        else:
            raise PortError(PortErrorCode.UNSUPPORTED_FEATURE, "Migration to monolithic layout not supported")

    def acquire_lock(self, season: str, *, timeout: float = 30.0) -> bool:
        # Legacy store uses internal locking; we can't expose non-blocking acquire
        return True

    def release_lock(self, season: str) -> None:
        # No-op for legacy store
        pass

    def source_freshness(self, season: str) -> Mapping[str, Any]:
        if not self.has_state(season):
            return {
                "season": season,
                "has_state": False,
                "evidence_fresh": False,
                "sources_fresh": False,
                "reason": "no_canonical_state",
                "backend": "legacy",
            }
        snapshot = self._store.load(season)
        revision = canonical_state_revision(snapshot.schedule, snapshot.decisions)
        fingerprint = str(snapshot.schedule.get("fingerprint") or "")
        evidence_dir = self.root / season / "evidence"
        evidence_fresh = evidence_dir.exists() and any(evidence_dir.iterdir())
        source_freshness = snapshot.decisions.get("decisions", {}).get("source_freshness", {})
        sources_fresh = bool(source_freshness.get("all_fresh", False))
        return {
            "season": season,
            "has_state": True,
            "revision": revision,
            "fingerprint": fingerprint,
            "evidence_fresh": evidence_fresh,
            "sources_fresh": sources_fresh,
            "source_freshness_detail": source_freshness,
            "checked_at": __import__("datetime").datetime.now(__import__("datetime").timezone.utc).isoformat(),
            "backend": "legacy",
        }

    def approvals_state(self, season: str) -> Mapping[str, Any]:
        if not self.has_state(season):
            return {
                "season": season,
                "has_state": False,
                "published": False,
                "approved_tournaments": [],
                "reason": "no_canonical_state",
                "backend": "legacy",
            }
        snapshot = self._store.load(season)
        decisions_obj = snapshot.decisions.get("decisions", {})
        season_lifecycle = decisions_obj.get("season_lifecycle", {})
        published = season_lifecycle.get("status") == "published"
        approvals = decisions_obj.get("approvals", {})
        approved_tournaments = [
            tid for tid, approval in approvals.items()
            if approval.get("status") == "approved"
        ]
        return {
            "season": season,
            "has_state": True,
            "published": published,
            "season_lifecycle": season_lifecycle,
            "approved_tournaments": approved_tournaments,
            "approvals": approvals,
            "checked_at": __import__("datetime").datetime.now(__import__("datetime").timezone.utc).isoformat(),
            "backend": "legacy",
        }


__all__ = [
    "LegacyCanonicalSeasonStore",
]