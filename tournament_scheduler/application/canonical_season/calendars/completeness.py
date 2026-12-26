"""Read-only audit: is every tournament event in the club calendars in the plan?

The reverse of ``booking-status``. It composes the booking assessment, the
source-integrity facts and calendar provenance into one verdict. It never writes
canonical state; with ``refresh=True`` it audits a fresh in-memory scrape.
"""

from __future__ import annotations

import os
from collections import Counter
from datetime import date, datetime, timezone
from typing import Any, Mapping

from tournament_scheduler.booking.calendar_bookings import booking_assessment, event_fingerprint, iter_events
from tournament_scheduler.booking.calendar_completeness import (
    AMBIGUOUS,
    DISPOSITIONS,
    MATCHED,
    NOT_CHECKABLE,
    NOT_RVV,
    UNMATCHED,
    completeness_decisions,
)
from tournament_scheduler.booking.reviewed_calendar_events import reviewed_events_by_fingerprint
from tournament_scheduler.infrastructure.canonical_season_store import SeasonStateError
from tournament_scheduler.pipeline.source_integrity import (
    INTEGRITY_COMPLETE,
    INTEGRITY_SUSPICIOUS,
    club_integrity_status,
    integrity_by_source,
)
from tournament_scheduler.planning.completion import is_completed
from tournament_scheduler.season.state import canonical_state_revision

from ..shared import _now_iso, _parse_iso_date_for_move, _resolve_plan_problem
from .completeness_sources import completeness_source_reports
from .evidence_scrape import scrape_calendar_evidence
from .scoped_refresh import merge_refresh_problem, merge_refresh_source_evidence
from .source_policy import _source_policy_from_evidence

CALENDAR_COMPLETENESS_SCHEMA_VERSION = 1
STATUS_COMPLETE = "COMPLETE"
STATUS_INCOMPLETE = "INCOMPLETE"
STATUS_NOT_CHECKABLE = "NOT_CHECKABLE"
_EXIT_CODES = {STATUS_COMPLETE: 0, STATUS_INCOMPLETE: 1, STATUS_NOT_CHECKABLE: 2}
_DATE_WINDOW_DAYS = 7
REASON_REVIEWED = "reviewed_as_unrelated"


def calendar_completeness_audit(
    service: Any,
    *,
    season: str,
    as_of: date | None = None,
    refresh: bool = False,
    input_path: str | os.PathLike[str] = "input.xlsx",
) -> dict[str, Any]:
    """Give every calendar event one disposition and the season one verdict."""

    snapshot = service.load(season)
    schedule, decisions = snapshot.schedule, snapshot.decisions
    plan = schedule.get("plan") or {}
    context: Mapping[str, Any] = schedule.get("verification_context") or {}
    stored_problem = context.get("problem")
    if not isinstance(stored_problem, Mapping) or not stored_problem:
        raise SeasonStateError("Canonical season carries no verification-context problem to audit")
    fresh_problem = None
    if refresh:
        fresh_problem, context = _scraped_context(stored_problem, context, plan, input_path=input_path)
    problem = _resolve_plan_problem(schedule, fresh_problem, decisions) or {}
    revision = canonical_state_revision(schedule, decisions)
    reference_day = as_of or date.today()

    assessment = booking_assessment(
        problem=problem,
        plan=plan,
        decisions=decisions,
        canonical_state_revision=revision,
        season=season,
        date_window_days=_DATE_WINDOW_DAYS,
    )
    events: dict[str, dict[str, Any]] = {}
    occurrences: Counter[str] = Counter()
    for event in iter_events(problem):
        fingerprint = str(event.get("fingerprint") or event_fingerprint(event))
        events.setdefault(fingerprint, event)
        occurrences[fingerprint] += 1
    def decide(considered: Mapping[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
        return completeness_decisions(
            assessment=assessment,
            events=considered,
            problem=problem,
            plan=plan,
            decisions=decisions,
            date_window_days=_DATE_WINDOW_DAYS,
        )

    outcome = decide(events)
    # A review never overrides a match. Without the ruled-out events, a sibling that
    # competed with one of them for a tournament can be matched.
    reviews = {
        fingerprint: review
        for fingerprint, review in reviewed_events_by_fingerprint(decisions).items()
        if fingerprint in events and outcome[fingerprint]["disposition"] != MATCHED
    }
    if reviews:
        outcome = {
            **decide({key: event for key, event in events.items() if key not in reviews}),
            **{
                key: {**outcome[key], "disposition": NOT_RVV, "reason": REASON_REVIEWED, "tournament_ids": [],
                      "cancelled_tournament_ids": []}
                for key in reviews
            },
        }

    now = datetime.now(timezone.utc)
    sources = completeness_source_reports(assessment["sources"], problem, context, plan, as_of=reference_day, now=now)
    facts = {str(row.get("id") or ""): row for row in plan.get("tournaments") or []}
    booking = {row["tournament_id"]: row["classification"] for row in assessment["tournaments"]}
    rows = [
        {
            **_event_row(
                fingerprint, event, outcome[fingerprint], facts, booking, occurrences[fingerprint], reference_day
            ),
            "review": reviews.get(fingerprint),
        }
        for fingerprint, event in events.items()
    ]
    rows.sort(key=lambda row: (row["club"], row["date"], row["start"], row["end"], row["event_fingerprint"]))
    return {
        "schema_version": CALENDAR_COMPLETENESS_SCHEMA_VERSION,
        "season": season,
        "canonical_state_revision": revision,
        "as_of": reference_day.isoformat(),
        "evidence_origin": "fresh_uncommitted_scrape" if refresh else "stored_canonical_evidence",
        **_verdict(rows, sources),
        "sources": sources,
        "events": rows,
        "limitations": [
            "events_before_as_of_are_reported_but_do_not_affect_the_verdict",
            "a_review_covers_only_the_exact_event_that_was_reviewed",
            "calendar_absence_is_never_cancellation_evidence",
        ],
    }


def calendar_completeness_failure(*, season: str, message: str) -> dict[str, Any]:
    """The same contract when the audit could not run: never complete, never empty-and-green."""

    return {
        "schema_version": CALENDAR_COMPLETENESS_SCHEMA_VERSION,
        "season": season,
        "error": message,
        **_verdict([], []),
        "sources": [],
        "events": [],
    }


def _scraped_context(
    problem: Mapping[str, Any],
    context: Mapping[str, Any],
    plan: Mapping[str, Any],
    *,
    input_path: str | os.PathLike[str],
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Force-refresh every configured source in a temporary directory; persist nothing."""

    evidence = context.get("calendar_evidence")
    policy = _source_policy_from_evidence(evidence if isinstance(evidence, Mapping) else None)
    result = scrape_calendar_evidence(
        problem=problem,
        promoted_policy=policy,
        start=_parse_iso_date_for_move(str(problem.get("start_date") or plan.get("start_date")), "start_date"),
        end=_parse_iso_date_for_move(str(problem.get("end_date") or plan.get("end_date")), "end_date"),
        input_path=input_path,
        # A blocked source becomes a visible not-checkable source, not an abort.
        allow_missing_sources=True,
    )
    if result.get("refused"):
        raise SeasonStateError(
            "The configured calendar sources changed since promotion; "
            "review them with season refresh-calendars --dry-run before auditing a fresh scrape"
        )
    sources, _, _ = merge_refresh_source_evidence(
        scrape=result["scrape"],
        current_evidence=None,
        promoted_policy=policy,
        target_club=None,
        fetched_at=_now_iso(),
    )
    fresh = merge_refresh_problem(problem, result["rebuilt_problem"], None)
    _apply_event_count_regressions(fresh, result["scrape"], evidence if isinstance(evidence, Mapping) else {})
    return (
        fresh,
        {"calendar_evidence": {"sources": sources, "source_policy": result["source_policy"]}},
    )


def _apply_event_count_regressions(
    fresh: dict[str, Any], scrape: Mapping[str, Any], stored_evidence: Mapping[str, Any]
) -> None:
    """Judge the scrape against the stored event counts.

    Stage 2 compares with its work directory's previous scrape, which a temporary
    directory does not have. Without this, a calendar that lost most of its events
    would look complete. The verdict only ever gets stricter.
    """

    sources = scrape.get("sources") or []
    previous = {
        str(source.get("name") or ""): int(source["event_count"])
        for source in stored_evidence.get("sources") or []
        if source.get("event_count") is not None
    }
    integrity = integrity_by_source(
        sources,
        requested_start=str(scrape.get("start_date") or "") or None,
        requested_end=str(scrape.get("end_date") or "") or None,
        previous_counts=previous,
    )
    for club, status in club_integrity_status(sources, integrity).items():
        if status == INTEGRITY_SUSPICIOUS and (fresh.get("club_source_integrity") or {}).get(club) == INTEGRITY_COMPLETE:
            fresh["club_source_integrity"][club] = status
            fresh["club_coverage_proven"][club] = False


def _event_row(
    fingerprint: str,
    event: Mapping[str, Any],
    decision: Mapping[str, Any],
    facts: Mapping[str, Mapping[str, Any]],
    booking: Mapping[str, str],
    occurrences: int,
    as_of: date,
) -> dict[str, Any]:
    cancelled_ids = list(decision.get("cancelled_tournament_ids") or [])
    return {
        "event_fingerprint": fingerprint,
        "club": str(event.get("club") or ""),
        "date": str(event.get("date") or ""),
        "start": str(event.get("start") or ""),
        "end": str(event.get("end") or ""),
        "title": str(event.get("calendar_event") or event.get("title") or ""),
        "occurrences": occurrences,
        "completed": is_completed(event.get("date"), as_of),
        "disposition": decision["disposition"],
        "reason": decision["reason"],
        "signal": decision["signal"],
        "tournament_ids": decision["tournament_ids"],
        "cancelled_tournament_ids": cancelled_ids,
        "tournaments": [
            {
                "tournament_id": tournament_id,
                **{key: facts.get(tournament_id, {}).get(key) for key in ("age_group", "date", "start_time", "arena")},
                "booking_classification": booking.get(tournament_id, "cancelled"),
            }
            for tournament_id in [*decision["tournament_ids"], *cancelled_ids]
        ],
    }


def _verdict(rows: list[dict[str, Any]], sources: list[dict[str, Any]]) -> dict[str, Any]:
    counts = Counter(row["disposition"] for row in rows if not row["completed"])
    completed = Counter(row["disposition"] for row in rows if row["completed"])
    not_checkable_clubs = [source["club"] for source in sources if not source["complete"]]
    if counts[UNMATCHED] or counts[AMBIGUOUS]:
        status = STATUS_INCOMPLETE
    elif counts[NOT_CHECKABLE] or not_checkable_clubs or not sources:
        status = STATUS_NOT_CHECKABLE
    else:
        status = STATUS_COMPLETE
    return {
        "status": status,
        "complete": status == STATUS_COMPLETE,
        "exit_code": _EXIT_CODES[status],
        "counts": {disposition: counts[disposition] for disposition in DISPOSITIONS},
        "completed_counts": {disposition: completed[disposition] for disposition in DISPOSITIONS},
        "matched_tournament_count": len(
            {tid for row in rows if row["disposition"] == MATCHED and not row["completed"] for tid in row["tournament_ids"]}
        ),
        "not_checkable_clubs": not_checkable_clubs,
    }


__all__ = [
    "CALENDAR_COMPLETENESS_SCHEMA_VERSION",
    "REASON_REVIEWED",
    "STATUS_COMPLETE",
    "STATUS_INCOMPLETE",
    "STATUS_NOT_CHECKABLE",
    "calendar_completeness_audit",
    "calendar_completeness_failure",
]
