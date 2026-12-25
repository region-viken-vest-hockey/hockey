"""Publication-boundary integration for the sealed published-season lifecycle.

The publication boundary is where a season first becomes operational. This
module is the thin bridge between the GitHub Pages publish action and the
canonical application lifecycle: it refuses to publish an export that no longer
matches a sealed canonical schedule, and it records the immutable published
baseline (and seals the season on first publication) once a publish succeeds.

All durable state lives in canonical ``decisions.json``; this module never edits
canonical schedule facts.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Mapping

from tournament_scheduler.season.state import canonical_state_revision
from tournament_scheduler.infrastructure.canonical_season_store import (
    load_decisions,
    load_schedule,
)
from tournament_scheduler.publication.baseline import (
    active_baseline,
    effective_projection_from_canonical_schedule,
    is_published_sealed,
    projection_fingerprint,
)

from tournament_scheduler.publication.export_lifecycle import read_export_manifest
from tournament_scheduler.publication.projection_guard import (
    FULL_OPERATIONAL_PROJECTION_SCHEMA,
    FULL_OPERATIONAL_PROJECTION_VERSION,
    diff_tournament_projection,
)
from tournament_scheduler.publication.evidence import (
    build_publication_evidence,
    decision_snapshot,
    previous_publication_link,
    write_publication_evidence,
)


def _season_root(repo_dir: str | os.PathLike[str]) -> Path:
    return Path(repo_dir) / "season"


def _manifest_season(export_dir: str | os.PathLike[str]) -> tuple[str, dict[str, Any]] | None:
    manifest = read_export_manifest(export_dir)
    if not manifest:
        return None
    season = str(manifest.get("canonical_season") or "")
    if not season:
        return None
    return season, manifest


def _require_projection(value: Any) -> dict[str, dict[str, Any]]:
    if not isinstance(value, dict) or not value:
        raise RuntimeError(
            "Refusing publication: canonical export manifest is missing a non-empty "
            "stable-id schedule_projection"
        )
    projection: dict[str, dict[str, Any]] = {}
    required_fields = {
        "projection_schema",
        "projection_schema_version",
        "id",
        "date",
        "start_time",
        "arena",
        "host_club",
        "age_group",
        "duration_minutes",
        "end_time",
        "cancelled",
        "cancellation_reason",
        "participants",
        "guest_slots",
    }
    for tournament_id, entry in value.items():
        stable_id = str(tournament_id or "")
        if not stable_id:
            raise RuntimeError("Refusing publication: schedule_projection contains an empty tournament id")
        if not isinstance(entry, dict):
            raise RuntimeError(
                f"Refusing publication: schedule_projection entry {stable_id!r} is not an object"
            )
        missing = sorted(field for field in required_fields if field not in entry)
        if missing:
            raise RuntimeError(
                f"Refusing publication: schedule_projection entry {stable_id!r} is malformed; "
                f"missing fields: {missing}"
            )
        if str(entry.get("id") or "") != stable_id:
            raise RuntimeError(
                f"Refusing publication: schedule_projection entry {stable_id!r} has mismatched id "
                f"{entry.get('id')!r}"
            )
        if (
            entry.get("projection_schema") != FULL_OPERATIONAL_PROJECTION_SCHEMA
            or entry.get("projection_schema_version") != FULL_OPERATIONAL_PROJECTION_VERSION
        ):
            raise RuntimeError(
                f"Refusing publication: schedule_projection entry {stable_id!r} has unsupported projection schema"
            )
        participants = entry.get("participants")
        if not isinstance(participants, list):
            raise RuntimeError(
                f"Refusing publication: schedule_projection entry {stable_id!r} has malformed participants"
            )
        if not isinstance(entry.get("guest_slots"), list):
            raise RuntimeError(
                f"Refusing publication: schedule_projection entry {stable_id!r} has malformed guest_slots"
            )
        projection[stable_id] = dict(entry)
    return projection


def _is_already_sealed_publication(
    *,
    decisions: Mapping[str, Any],
    export_id: str,
    manifest_revision: str,
) -> bool:
    """Whether this exact export already produced the active published baseline.

    Sealing advances the canonical-state revision through a decision-only write,
    so a retry of the *same* publication (for example to finish a failed evidence
    write) legitimately sees a manifest revision that is now the baseline's
    recorded revision rather than the current one. Any real schedule drift is
    still caught by the projection comparison that always runs.
    """

    if not export_id:
        return False
    baseline = active_baseline(decisions)
    if not isinstance(baseline, Mapping):
        return False
    return (
        str(baseline.get("publication_id") or "") == export_id
        and str(baseline.get("canonical_revision") or "") == manifest_revision
    )


def _publication_context(
    export_dir: str | os.PathLike[str],
    *,
    repo_dir: str | os.PathLike[str],
) -> dict[str, Any] | None:
    resolved = _manifest_season(export_dir)
    if resolved is None:
        return None
    season, manifest = resolved
    try:
        schedule = load_schedule(season, root=_season_root(repo_dir))
        decisions = load_decisions(season, root=_season_root(repo_dir))
    except Exception as exc:
        raise RuntimeError(
            "Refusing publication: export manifest declares canonical season "
            f"{season!r}, but its durable schedule/decision state cannot be loaded: {exc}"
        ) from exc

    current_revision = canonical_state_revision(schedule, decisions)
    manifest_revision = str(manifest.get("canonical_revision") or "")
    if not current_revision:
        raise RuntimeError(
            f"Refusing publication: canonical season {season!r} has no determinate revision"
        )
    if not manifest_revision:
        raise RuntimeError(
            "Refusing publication: canonical export manifest is missing canonical_revision"
        )
    if manifest_revision != current_revision and not _is_already_sealed_publication(
        decisions=decisions,
        export_id=str(manifest.get("export_id") or ""),
        manifest_revision=manifest_revision,
    ):
        raise RuntimeError(
            "Refusing publication: the export was generated from canonical revision "
            f"{manifest_revision}, but current canonical revision is {current_revision}; "
            "regenerate with 'season export' before publishing"
        )

    published_projection = _require_projection(manifest.get("schedule_projection"))
    # Compare against the revision-bound *effective* operational projection the
    # canonical export is generated from (promoted problem plus live canonical
    # overlays such as host-confirmed per-tournament ice-time overrides). A
    # schedule-only projection would report an already accepted override as
    # stale export drift.
    current_projection = effective_projection_from_canonical_schedule(schedule, decisions)
    delta = diff_tournament_projection(published_projection, current_projection)
    if delta["changed"]:
        raise RuntimeError(
            "Refusing publication: the export no longer matches the current canonical schedule; "
            f"regenerate it with 'season export' before publishing. Drift: {delta}"
        )
    return {
        "season": season,
        "manifest": manifest,
        "schedule": schedule,
        "decisions": decisions,
        "current_revision": current_revision,
        "published_projection": published_projection,
    }


def assert_publication_allowed(
    export_dir: str | os.PathLike[str],
    *,
    repo_dir: str | os.PathLike[str] = ".",
    branch: str = "gh-pages",
    remote: str = "origin",
    verified_base: dict[str, Any] | None = None,
    run_id: str | None = None,
) -> dict[str, Any] | None:
    """Refuse to publish an export that cannot be defended against the sealed baseline.

    Two checks run before a public push:

    1. the canonical season must still reconcile to its published baseline plus
       recorded canonical mutations (unexplained drift is never published);
    2. the export's own projection must still equal the current canonical
       projection, so an old export cannot republish a superseded schedule.

    Every canonical export also needs a verifiable publication history with no
    season publication missing an evidence entry on main, except ``run_id`` itself
    when this publication completes an interrupted one; the
    verified branch state is stored in ``verified_base`` as ``publish()`` kwargs
    (``expected_base_commit`` / ``expect_absent``). A replacement needs its predecessor
    retained behind an immutable reference.

    Returns the reconciliation report when the season is sealed, ``None`` when
    the export is not a canonical-season export or the season is not sealed.
    """

    context = _publication_context(export_dir, repo_dir=repo_dir)
    if context is None:
        return None
    season = context["season"]
    decisions = context["decisions"]
    from .pages_snapshot import previous_publication_recoverability
    from .publication_history import assert_no_unrecorded_publications

    def _history_clear() -> None:
        pages_commit = assert_no_unrecorded_publications(
            repo_dir=str(repo_dir), branch=branch, remote=remote, resumed_run_id=run_id
        )
        if verified_base is not None:
            verified_base.update(expected_base_commit=pages_commit, expect_absent=pages_commit is None)

    from ..application.canonical_season.store_facade import verify_sealed_reconciliation

    if not is_published_sealed(decisions):
        _history_clear()
        return None

    baseline = active_baseline(decisions)
    if baseline is None:
        raise RuntimeError(
            "Refusing publication: season is published_sealed but has no published "
            "baseline; the previous public version cannot be identified. Inspect "
            "'season lifecycle --season <season> --json' and repair the lifecycle "
            "state (for example with 'season seal-published') before publishing."
        )

    report = verify_sealed_reconciliation(season, root=_season_root(repo_dir))
    if not report.get("ok", True):
        raise RuntimeError(
            "Refusing publication: canonical state no longer reconciles to the "
            "published baseline plus recorded canonical mutations. Unexplained delta: "
            f"{report.get('unexplained_delta')}"
        )

    recoverability = previous_publication_recoverability(
        season=season,
        baseline=baseline,
        repo_dir=repo_dir,
        branch=branch,
        remote=remote,
    )
    if recoverability is not None:
        report = {**report, "previous_publication": recoverability}
    _history_clear()
    return report


def pending_change_record(export_dir: str | os.PathLike[str], *, repo_dir: str | os.PathLike[str] = ".") -> dict[str, Any] | None:
    """The change record for a canonical export that is about to be published.

    Uses the evidence owner's comparison of canonical state with the published
    baseline, which is also what the seal retains after the push. Returns ``None``
    for a non-canonical export and for an export that is already sealed, because
    neither is a new season publication. Raises when the comparison cannot be
    trusted: the seal would refuse the same comparison after the push.
    """

    from ..application.canonical_season.store_facade import publication_evidence_report
    from .publication_change_pages import entries_by_id

    context = _publication_context(export_dir, repo_dir=repo_dir)
    if context is None:
        return None
    decisions = context["decisions"]
    baseline = active_baseline(decisions)
    if baseline is not None and baseline.get("publication_id") == context["manifest"].get("export_id"):
        return None
    report = publication_evidence_report(context["season"], root=_season_root(repo_dir))
    if report.get("blocked"):
        raise RuntimeError(f"Refusing publication: {report.get('delta_error')}")
    return {
        "previous_publication": previous_publication_link(baseline),
        "republish_delta": report["published_to_canonical_delta"],
        "decision_changes": report["decision_changes"],
        "before": entries_by_id((baseline or {}).get("tournaments")),
        "after": context["published_projection"],
        "protections": decisions.get("change_protections") or [],
        "playing_time_findings": decision_snapshot(decisions).get("playing_time_findings") or [],
    }


def record_publication_seal(
    export_dir: str | os.PathLike[str],
    *,
    repo_dir: str | os.PathLike[str] = ".",
    actor: str | None = None,
) -> dict[str, Any] | None:
    """Record the published baseline and seal the season (first publication).

    On a replacement publication the new immutable baseline carries the
    previous publication link, the exact stable-id delta against it and an
    immutable reference to the public bundle just published. The before/after
    evidence is also retained under ``season/<season>/evidence/publications/``.

    Returns ``None`` when the export is not a canonical-season export. Canonical
    exports fail closed when the manifest, durable canonical state or stable-id
    projection is missing or stale; callers must not downgrade that to a warning.
    """

    context = _publication_context(export_dir, repo_dir=repo_dir)
    if context is None:
        return None
    season = context["season"]
    manifest = context["manifest"]
    publication_id = str(manifest.get("export_id") or "")
    if not publication_id:
        raise RuntimeError("Refusing publication: canonical export manifest is missing export_id")
    evidence = build_publication_evidence(
        run_id=str(manifest.get("pages_run_id") or ""),
        canonical_revision=context["current_revision"],
        projection_fingerprint=projection_fingerprint(context["published_projection"]),
        bundle_fingerprint=str(manifest.get("pages_bundle_fingerprint") or ""),
        export_id=publication_id,
        export_fingerprint=str(manifest.get("export_fingerprint") or ""),
        pages_branch=str(manifest.get("pages_branch") or ""),
        pages_commit=str(manifest.get("pages_commit") or ""),
        published_at=str(manifest.get("published_at") or manifest.get("generated_at") or ""),
        audit_id=str(manifest.get("audit_id") or ""),
    )
    from ..application.canonical_season.store_facade import seal_published_season

    report = seal_published_season(
        season=season,
        publication_id=publication_id,
        canonical_revision=context["current_revision"],
        published_at=str(manifest.get("published_at") or manifest.get("generated_at") or ""),
        published_projection=context["published_projection"],
        actor=actor,
        note="first/next successful publication",
        root=_season_root(repo_dir),
        publication_evidence=evidence,
    )
    report["evidence_files"] = write_publication_evidence(
        season_root=_season_root(repo_dir),
        season=season,
        publication_id=publication_id,
        evidence=report.get("publication_evidence") or evidence,
        previous_publication=report.get("previous_publication"),
        republish_delta=report.get("republish_delta"),
        canonical_revision=context["current_revision"],
        decision_changes=report.get("republish_decision_changes"),
    )
    return report


__all__ = [
    "assert_publication_allowed",
    "pending_change_record",
    "record_publication_seal",
]
