"""Remove private names and addresses from a season that was stored before they were kept out.

New facts are cleaned where they enter the season. This applies the same rules, from
``booking.public_titles`` and ``season.operator_identity``, to everything already stored: the
schedule, the decisions, the presentation snapshot and the evidence archives. Cleaning a
clean season changes nothing, so the command can be repeated.

Archived evidence is addressed by its content, so a cleaned snapshot gets a new address, every
reference to it follows, and the file it replaces is deleted. Fingerprints that describe the
current state are recomputed. Those that identify an earlier revision stay as they were
recorded: that revision, and the names in it, still exist in the Git history.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import replace
from pathlib import Path
from typing import Any, Mapping

from tournament_scheduler.booking.public_titles import public_sources, public_title
from tournament_scheduler.infrastructure.canonical_calendar_archive_files import (
    archived_snapshot_refs,
    remove_replaced_evidence,
)
from tournament_scheduler.infrastructure.canonical_calendar_snapshot_archive import (
    calendar_snapshot_content,
    load_calendar_snapshot,
)
from tournament_scheduler.infrastructure.canonical_compaction_backup import (
    compaction_backup_files,
    list_compaction_backups,
    load_compaction_backup,
)
from tournament_scheduler.infrastructure.canonical_schedule_calendar import externalize_schedule_calendar
from tournament_scheduler.pipeline.fingerprints import stable_payload_sha256
from tournament_scheduler.season.operator_identity import without_addresses
from tournament_scheduler.season.state import canonical_state_revision, schedule_fingerprint

from .calendars.fingerprints import calendar_evidence_fingerprint
from .shared import _append_decision_history, _now_iso

EVENT = "remove_private_details"


class _Cleaner:
    """Clean stored values and follow the archived snapshots they refer to."""

    def __init__(self, season: str, root: Any) -> None:
        self._season, self._root = season, root
        self._stored = archived_snapshot_refs(Path(root) / season)
        self._refs: dict[str, Mapping[str, Any]] = {}
        self.replaced = 0
        self.new_files: dict[str, bytes] = {}
        self.current_files: set[str] = set()

    def clean(self, value: Any) -> Any:
        if isinstance(value, str):
            return without_addresses(value)
        if isinstance(value, list):
            return [self.clean(item) for item in value]
        if not isinstance(value, Mapping):
            return value
        result = {
            key: public_title(item) if key == "calendar_event" and isinstance(item, str) else self.clean(item)
            for key, item in value.items()
        }
        if result.get("sha256") in self._stored:
            ref = self._snapshot(str(result["sha256"]))
            result.update({key: ref[key] for key in ("sha256", "path") if key in result})
        return result

    def clean_archive(self) -> None:
        for digest in self._stored:
            self._snapshot(digest)

    def _snapshot(self, digest: str) -> Mapping[str, Any]:
        """The reference to the cleaned form of one stored snapshot."""

        if digest not in self._refs:
            ref = self._stored[digest]
            snapshot = load_calendar_snapshot(self._season, ref, root=self._root)
            cleaned = self.clean(snapshot)
            new_ref, files = calendar_snapshot_content(cleaned)
            if cleaned == snapshot:
                self.current_files.update({ref["path"], *(files if ref["path"] == new_ref["path"] else ())})
            else:
                self.replaced += 1
                self.new_files.update(files)
                self.current_files.update(files)
                ref = new_ref
            self._refs[digest] = ref
        return self._refs[digest]


def remove_private_details(
    service: Any, *, season: str, actor: str | None = None, dry_run: bool = False
) -> dict[str, Any]:
    """Clean one stored season; report what changed, never the names that were removed."""

    from tournament_scheduler.pipeline.public_export_context import fingerprint_public_export_context

    snapshot = service.load(season)
    root = service.store.root
    cleaner = _Cleaner(season, root)
    schedule = cleaner.clean(snapshot.schedule)
    decisions = cleaner.clean(snapshot.decisions)
    export_context = _clean_export_context(cleaner, snapshot.export_context)
    cleaner.clean_archive()
    backups, backup_files = _clean_backups(cleaner, season, root)

    changed = bool(
        (schedule, decisions, export_context) != (snapshot.schedule, snapshot.decisions, snapshot.export_context)
        or cleaner.replaced
        or backup_files
    )
    before_revision = canonical_state_revision(snapshot.schedule, snapshot.decisions)
    result: dict[str, Any] = {
        "season": season,
        "dry_run": dry_run,
        "changed": changed,
        "snapshots_replaced": cleaner.replaced,
        "backups_replaced": len(backup_files) // 2,
        "previous_canonical_state_revision": before_revision,
        "canonical_state_revision": before_revision,
    }
    if changed:
        _renew_fingerprints(snapshot, schedule, decisions, _digest_change(
            fingerprint_public_export_context, snapshot.export_context, export_context
        ))
        now = _now_iso()
        schedule["updated_at"] = decisions["updated_at"] = now
        stale = {"export_stale": True, "export_stale_reason": "private details removed", "export_stale_at": now}
        schedule["promoted_from"] = {**(schedule.get("promoted_from") or {}), **stale}
        decisions["export_state"] = {
            **(decisions.get("export_state") or {}),
            "status": "stale",
            "stale_reason": "private_details_removed",
            "stale_at": now,
            "requires_fresh_export": True,
            "requires_fresh_audit": True,
        }
        _append_decision_history(
            decisions, event=EVENT, tournament_id="", actor=actor, now=now,
            details={"snapshots_replaced": cleaner.replaced, "backups_replaced": result["backups_replaced"]},
        )
        if not dry_run:
            committed = service._commit(
                replace(snapshot, schedule=schedule, decisions=decisions, export_context=export_context),
                extra_evidence={**cleaner.new_files, **backup_files},
                expected_revision=before_revision,
                # Who reserved a guest place is recorded on the tournament, also after it was played.
                played_may_change=("guest_slots",),
            )
            result["canonical_state_revision"] = canonical_state_revision(committed.schedule, committed.decisions)
    # Also after an unchanged season: an interrupted run leaves the replaced files behind.
    keep = {*cleaner.current_files, *externalize_schedule_calendar(schedule)[1]}
    result["evidence_files_removed"] = remove_replaced_evidence(
        Path(root) / season, calendar_files=keep, backup_ids=backups, dry_run=dry_run
    )
    return result


def _clean_export_context(cleaner: _Cleaner, context: Any) -> Any:
    cleaned = cleaner.clean(context)
    calendar = cleaned.get("calendar") if isinstance(cleaned, dict) else None
    if isinstance(calendar, dict) and isinstance(calendar.get("sources"), dict):
        calendar["sources"] = public_sources(calendar["sources"])
    return cleaned


def _clean_backups(cleaner: _Cleaner, season: str, root: Any) -> tuple[set[str], dict[str, bytes]]:
    """Return the ids of the backups to keep and the files of those that had to be rewritten."""

    keep: set[str] = set()
    files: dict[str, bytes] = {}
    for listed in list_compaction_backups(season, root=root):
        manifest, original = load_compaction_backup(season, str(listed["backup_id"]), root=root)
        stored = json.loads(original)
        cleaned = cleaner.clean(stored)
        if cleaned == stored:
            keep.add(str(manifest["backup_id"]))
            continue
        data = (json.dumps(cleaned, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
        backup_id = hashlib.sha256(data).hexdigest()
        identity = {"backup_id": backup_id, "decisions_sha256": backup_id, "decisions_bytes": len(data)}
        files.update(compaction_backup_files({**cleaner.clean(manifest), **identity}, data))
        keep.add(backup_id)
    return keep, files


def _digest_change(digest: Any, before: Any, after: Any) -> tuple[str, str] | None:
    return (digest(before), digest(after)) if before else None


def _renew_fingerprints(
    snapshot: Any, schedule: dict[str, Any], decisions: dict[str, Any], context_change: tuple[str, str] | None
) -> None:
    """Recompute the fingerprints of the current plan, problem, calendar and presentation snapshot."""

    promoted_from = schedule.get("promoted_from") or {}
    if context_change:
        _follow(promoted_from, "public_export_context_fingerprint", *context_change)

    before, after = schedule_fingerprint(snapshot.plan), schedule_fingerprint(schedule.get("plan") or {})
    _follow(schedule, "revision", before, after)
    _follow(schedule, "fingerprint", before, after)
    _follow(decisions, "schedule_fingerprint", before, after)

    old_context, context = (item.get("verification_context") or {} for item in (snapshot.schedule, schedule))
    old_problem, problem = old_context.get("problem"), context.get("problem")
    if not isinstance(problem, Mapping):
        return
    before, after = stable_payload_sha256(old_problem), stable_payload_sha256(problem)
    _follow(context, "problem_fingerprint", before, after)
    _follow(promoted_from, "verification_context_problem_fingerprint", before, after)

    evidence = context.get("calendar_evidence")
    if isinstance(evidence, dict):
        policy = evidence.get("source_policy")
        before = calendar_evidence_fingerprint(old_problem, policy)
        after = calendar_evidence_fingerprint(problem, policy)
        _follow(evidence, "calendar_fingerprint", before, after)
        _follow(decisions.get("export_state") or {}, "calendar_fingerprint", before, after)


def _follow(record: dict[str, Any], key: str, before: str, after: str) -> None:
    """Replace a recorded fingerprint only when it described the state that was just cleaned."""

    if record.get(key) == before:
        record[key] = after


__all__ = ["EVENT", "remove_private_details"]
