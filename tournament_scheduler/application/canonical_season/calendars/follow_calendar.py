"""Make the plan follow the club calendar once a tournament is on it.

A planned duration only reserves enough ice. When a trusted club calendar shows
the real time, that time is the truth and the plan (and so the export) adopts
it instead of reporting a clash. Two cases are settled here:

* the calendar lists the tournament itself: its exact interval is adopted
  through :func:`confirm_calendar_booking`;
* a booked tournament's end time was never stated by the club, and the planned
  end runs into the club's next fixed calendar event: the tournament ends when
  that event starts.

Everything else is returned for review and left unchanged: an untrusted
calendar, a time the club stated or pinned, several possible events, and an end
that would leave less ice than the games need.
"""

from __future__ import annotations

from typing import Any, Collection, Mapping

from tournament_scheduler.booking.calendar_bookings import club_calendar_evidence_trusted
from tournament_scheduler.booking.interval_facts import tournament_occupancy_interval_facts
from tournament_scheduler.infrastructure.canonical_season_store import SeasonStateError
from tournament_scheduler.planning.completion import is_completed
from tournament_scheduler.planning.contract import verify_candidate
from tournament_scheduler.season.ice_time_overrides import override_for_tournament
from tournament_scheduler.season.ice_time_overrides import validate_and_normalize as validate_override
from tournament_scheduler.season.state import canonical_state_revision
from tournament_scheduler.shape.occupancy import surfaced_findings

from .. import played_lock
from ..ice_time import _minimum_override_minutes, _record_override_decision
from ..shared import _attributable_blockers, _now_iso, _operator_identity, _resolve_plan_problem
from .associations import confirm_calendar_booking
from .calendar_proposals import ADOPT_EVENT, END_AT_NEXT_EVENT, CalendarFacts, propose

AUTHORITY_CALENDAR_END = "calendar_next_event_start"
DEFAULT_NOTE = "The club calendar is the source of truth for a booked tournament's time"

REVIEW_REFUSED = "calendar_time_refused"


def follow_calendar(
    service: Any,
    *,
    season: str,
    club: str | None = None,
    actor: str | None = None,
    note: str = "",
    dry_run: bool = False,
    only: Collection[str] | None = None,
) -> dict[str, Any]:
    """Adopt trusted calendar times for every tournament, or for the ids in *only*.

    A tournament that has been played keeps its recorded time. Return what changed and what needs review.
    """

    note = note.strip() or DEFAULT_NOTE
    adjusted: list[dict[str, Any]] = []
    review: list[dict[str, Any]] = []
    untrusted: set[str] = set()
    context = CalendarFacts(service.load(season))
    today = played_lock.current_day()
    tournament_ids = [
        str(item["id"])
        for item in context.plan.get("tournaments") or []
        if item.get("id")
        and not item.get("cancelled")
        and not is_completed(item.get("date"), today)
        and club in (None, str(item.get("host_club") or ""))
        and (only is None or str(item["id"]) in only)
    ]
    for tournament_id in tournament_ids:
        tournament = context.tournaments[tournament_id]
        host = str(tournament.get("host_club") or "")
        # A judged event was really seen, which is enough even when the calendar cannot prove free ice.
        if tournament_id not in context.judged and not club_calendar_evidence_trusted(context.problem, host):
            untrusted.add(host)
            continue
        proposal = propose(context, tournament)
        if proposal is None:
            continue
        row = _row(context, tournament, proposal)
        if "review" in proposal:
            review.append(row)
            continue
        try:
            apply = _adopt_event if proposal["action"] == ADOPT_EVENT else _end_at_next_event
            arguments = {"season": season, "proposal": proposal, "actor": actor, "note": note}
            # The dry run raises before anything is written, so a refusal leaves no trace.
            row["warnings"] = apply(service, context, tournament, dry_run=True, **arguments)
            if not dry_run:
                apply(service, context, tournament, dry_run=False, **arguments)
        except SeasonStateError as exc:
            review.append({**row, "reason": REVIEW_REFUSED, "detail": str(exc)})
            continue
        adjusted.append(row)
        if not dry_run:
            context = CalendarFacts(service.load(season))
    return {
        "season": season,
        "club": club,
        "dry_run": bool(dry_run),
        "adjusted": adjusted,
        "review": review,
        "untrusted_calendars": sorted(untrusted),
        "canonical_state_revision": canonical_state_revision(context.snapshot.schedule, context.snapshot.decisions),
    }


def _adopt_event(
    service: Any,
    context: CalendarFacts,
    tournament: Mapping[str, Any],
    *,
    season: str,
    proposal: Mapping[str, Any],
    actor: str | None,
    note: str,
    dry_run: bool,
) -> list[str]:
    tournament_id, event = str(tournament["id"]), proposal["event"]
    # A statement about a time that the calendar replaces is retired as history: the club
    # stated another time, or it confirmed the planned time that now changes. A statement
    # that agrees with the calendar stays in force next to the event.
    planned = tournament_occupancy_interval_facts(tournament, context.problem)
    moved = (planned["start_time"], planned["end_time"]) != (str(event["start"]), str(event["end"]))
    replaced = [
        str(record["id"])
        for record in context.assertions(tournament_id)
        if moved
        or any(
            str((record.get("stated_interval") or {}).get(key) or event[key]) != str(event[key])
            for key in ("date", "start", "end")
        )
    ]
    result = confirm_calendar_booking(
        service,
        season=season,
        event_fingerprint=str(event["fingerprint"]),
        tournament_id=tournament_id,
        actor=actor,
        note=note,
        dry_run=dry_run,
        supersede_manual_assertion_id=replaced[0] if replaced else None,
        same_booking_moved=True,
    )
    return [str(item.get("message") or item.get("code")) for item in surfaced_findings(result["booking_feasibility_warnings"])]


def _end_at_next_event(
    service: Any,
    context: CalendarFacts,
    tournament: Mapping[str, Any],
    *,
    season: str,
    proposal: Mapping[str, Any],
    actor: str | None,
    note: str,
    dry_run: bool,
) -> list[str]:
    tournament_id, event = str(tournament["id"]), proposal["event"]
    age_group = str(tournament.get("age_group") or "")
    reference = f"{event['title']} {event['start']}-{event['end']}"
    decisions = dict(context.decisions)
    _record_override_decision(
        decisions,
        normalized=validate_override(
            {
                "tournament_id": tournament_id,
                "minutes": proposal["minutes"],
                "request_id": f"calendar-end:{tournament_id}:{tournament['date']}:{proposal['end']}",
                "note": note,
                "reference": reference,
            }
        ),
        tournament_id=tournament_id,
        age_group=age_group,
        default_minutes=(context.problem.get("ice_time_minutes") or {}).get(age_group),
        minimum_minutes=_minimum_override_minutes(tournament, context.problem),
        existing=override_for_tournament(context.decisions, tournament_id),
        actor=_operator_identity(actor),
        now=_now_iso(),
        note=note,
        authority=AUTHORITY_CALENDAR_END,
    )
    schedule = context.snapshot.schedule
    verification = verify_candidate(dict(context.plan), _resolve_plan_problem(schedule, None, decisions))
    hard, unresolved = _attributable_blockers(
        {**verification, "violations": surfaced_findings(verification.get("violations") or [])}, tournament_id
    )
    if hard or unresolved:
        raise SeasonStateError("; ".join(str(item.get("message") or item.get("code")) for item in hard + unresolved))
    if not dry_run:
        updated = context.snapshot.with_decisions(decisions)
        service._assert_published_sealed_reconciliation(updated, action="follow_calendar")
        service._commit(updated)
    return []


def _row(context: CalendarFacts, tournament: Mapping[str, Any], proposal: Mapping[str, Any]) -> dict[str, Any]:
    facts = tournament_occupancy_interval_facts(tournament, context.problem)
    row: dict[str, Any] = {
        "tournament_id": str(tournament["id"]),
        "age_group": str(tournament.get("age_group") or ""),
        "host_club": str(tournament.get("host_club") or ""),
        "date": facts["date"],
        "planned": {"start": facts["start_time"], "end": facts["end_time"]},
        "calendar_events": [
            {
                "title": str(event.get("calendar_event") or event.get("title") or ""),
                "date": str(event.get("date") or ""),
                "start": str(event.get("start") or ""),
                "end": str(event.get("end") or ""),
            }
            for event in proposal.get("events") or [proposal["event"]]
        ],
    }
    if "review" in proposal:
        return {**row, "reason": proposal["review"]}
    calendar = {"start": str(proposal["start"]), "end": str(proposal["end"])}
    return {**row, "action": proposal["action"], "calendar": calendar, "time_changed": calendar != row["planned"]}


__all__ = ["ADOPT_EVENT", "END_AT_NEXT_EVENT", "follow_calendar"]
