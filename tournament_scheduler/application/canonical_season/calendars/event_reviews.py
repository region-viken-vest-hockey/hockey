"""Record or withdraw a person's finding that a calendar event is unrelated to the plan.

A review is decision-only: it never creates, moves, confirms or cancels a tournament.
It covers one exact event. If the club changes the event's time, title or date, the
completeness audit reports it again.
"""

from __future__ import annotations

from datetime import date
from typing import Any

from tournament_scheduler.booking.calendar_completeness import MATCHED
from tournament_scheduler.booking.reviewed_calendar_events import (
    REVIEWED_CALENDAR_EVENTS_KEY,
    reviewed_events_by_fingerprint,
)
from tournament_scheduler.infrastructure.canonical_season_store import SeasonStateError
from tournament_scheduler.season.state import canonical_state_revision

from ..shared import _append_decision_history, _now_iso, _operator_identity
from .completeness import calendar_completeness_audit

_MIN_PREFIX = 12
_EVENT_FACTS = ("event_fingerprint", "club", "date", "start", "end", "title")


def review_calendar_event(
    service: Any,
    *,
    season: str,
    event_fingerprint: str,
    reason: str,
    actor: str | None = None,
    withdraw: bool = False,
    expected_revision: str | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Record that one stored calendar event is unrelated, or withdraw that finding."""

    if not reason.strip():
        raise SeasonStateError("A calendar event review requires a reason (--reason)")
    snapshot = service.load(season)
    decisions = snapshot.decisions
    revision = canonical_state_revision(snapshot.schedule, decisions)
    if expected_revision and expected_revision != revision:
        raise SeasonStateError(f"Stale canonical revision: expected {expected_revision}, current is {revision}")
    reviews = reviewed_events_by_fingerprint(decisions)
    now, resolved_actor = _now_iso(), _operator_identity(actor)
    if withdraw:
        event = _single(list(reviews.values()), event_fingerprint, "reviewed calendar event")
        reviews.pop(event["event_fingerprint"])
    else:
        event = _reviewable_event(service, season, event_fingerprint)
        previous = reviews.get(event["event_fingerprint"])
        if previous is not None and previous["reason"] == reason.strip():
            return _result(season, revision, previous, withdraw=False, changed=False, dry_run=dry_run)
        event = {
            **{key: event[key] for key in _EVENT_FACTS},
            "reason": reason.strip(),
            "actor": resolved_actor,
            "reviewed_at": now,
        }
        reviews[event["event_fingerprint"]] = event
    if dry_run:
        return _result(season, revision, event, withdraw=withdraw, changed=True, dry_run=True)

    updated = {**decisions, REVIEWED_CALENDAR_EVENTS_KEY: list(reviews.values()), "updated_at": now}
    _append_decision_history(
        updated,
        event="withdraw_calendar_event_review" if withdraw else "review_calendar_event",
        tournament_id="",
        actor=resolved_actor,
        now=now,
        note=reason.strip(),
        details={key: event[key] for key in _EVENT_FACTS},
    )
    committed = service._commit(snapshot.with_decisions(updated))
    revision = canonical_state_revision(committed.schedule, committed.decisions)
    return _result(season, revision, event, withdraw=withdraw, changed=True, dry_run=False)


def _reviewable_event(service: Any, season: str, prefix: str) -> dict[str, Any]:
    report = calendar_completeness_audit(service, season=season, as_of=date.min)
    event = _single(report["events"], prefix, "event in the stored calendars")
    if event["disposition"] == MATCHED:
        raise SeasonStateError(
            f"The event is matched to {', '.join(event['tournament_ids'])}, so it is not unrelated; "
            "correct the booking first"
        )
    return event


def _single(rows: list[dict[str, Any]], prefix: str, what: str) -> dict[str, Any]:
    wanted = prefix.strip().lower()
    if len(wanted) < _MIN_PREFIX:
        raise SeasonStateError(f"Give at least {_MIN_PREFIX} characters of the event fingerprint")
    found = [row for row in rows if row["event_fingerprint"].startswith(wanted)]
    if len(found) == 1:
        return found[0]
    if found:
        raise SeasonStateError(f"'{prefix}' matches more than one {what}; give more characters")
    raise SeasonStateError(
        f"No {what} has fingerprint '{prefix}'. An event seen only with --refresh must first be stored "
        "with season refresh-calendars"
    )


def _result(
    season: str, revision: str, review: dict[str, Any], *, withdraw: bool, changed: bool, dry_run: bool
) -> dict[str, Any]:
    return {
        "season": season,
        "dry_run": dry_run,
        "changed": changed,
        "status": "withdrawn" if withdraw else "reviewed_as_unrelated",
        "review": review,
        "canonical_state_revision": revision,
    }


__all__ = ["review_calendar_event"]
