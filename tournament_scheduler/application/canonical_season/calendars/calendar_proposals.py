"""Which calendar time, if any, one planned tournament should follow.

Read-only: this compares the plan with the trusted calendar evidence of one
canonical revision. :mod:`.follow_calendar` applies the proposals.
"""

from __future__ import annotations

from typing import Any, Iterable, Mapping

from tournament_scheduler.booking.calendar_availability import CalendarAvailability, interval_availability
from tournament_scheduler.booking.calendar_bookings import (
    BOOKING_MANUALLY_BOOKED,
    active_associations,
    active_manual_assertions,
    explicit_interval_fields,
    iter_events,
    manual_assertion_projection_status,
    valid_active_associations,
)
from tournament_scheduler.booking.calendar_event_verdicts import judged_events
from tournament_scheduler.booking.calendar_source_ids import edited_events
from tournament_scheduler.booking.placement_conflicts import (
    exact_placement,
    is_own_booking_event,
    overlapping_calendar_events,
)
from tournament_scheduler.booking.tournament_event_signals import (
    SIGNAL_PARTICIPANT_LIST,
    SIGNAL_TOURNAMENT_TITLE,
    event_relevance,
)
from tournament_scheduler.shape.occupancy import minimum_playing_requirement_minutes

from ..ice_time import _tournament_round_count
from ..shared import _resolve_plan_problem
from .common import _event_interval
from .validation import calendar_event_age_tokens

ADOPT_EVENT = "adopt_calendar_event"
END_AT_NEXT_EVENT = "end_at_next_calendar_event"

REVIEW_PINNED = "club_time_is_pinned"
REVIEW_NOT_BOOKED = "club_says_not_booked_or_statements_conflict"
REVIEW_SEVERAL = "several_calendar_events_could_be_this_tournament"
REVIEW_ELSEWHERE = "calendar_lists_this_age_group_at_another_time_the_same_day"
REVIEW_OTHER_DATE = "club_moved_this_calendar_event_to_another_date"
REVIEW_RENAMED = "club_renamed_this_calendar_event"
REVIEW_CLASH = "another_calendar_event_overlaps"
REVIEW_TOO_SHORT = "too_little_time_before_the_next_calendar_event"


class CalendarFacts:
    """The facts of one canonical revision."""

    def __init__(self, snapshot: Any) -> None:
        self.snapshot = snapshot
        self.plan: Mapping[str, Any] = snapshot.schedule.get("plan") or {}
        self.decisions: Mapping[str, Any] = snapshot.decisions
        self.problem: Mapping[str, Any] = _resolve_plan_problem(snapshot.schedule, None, snapshot.decisions) or {}
        self.tournaments = {str(item.get("id") or ""): item for item in self.plan.get("tournaments") or []}
        self.owners = {
            str(record.get("event_fingerprint") or ""): str(record.get("tournament_id") or "")
            for record in active_associations(self.decisions)
        }
        self.events: dict[tuple[str, str], list[dict[str, Any]]] = {}
        for event in iter_events(self.problem):
            self.events.setdefault((str(event.get("club") or ""), str(event.get("date") or "")), []).append(event)
        # tournament id -> the event judged to be it, while the facts of that verdict still hold
        self.judged = judged_events(
            self.decisions,
            tournaments=self.tournaments,
            events=[event for events in self.events.values() for event in events],
            problem=self.problem,
        )
        # tournament id -> its accepted record and the event that has that event's calendar id now
        self.edited = {
            str(record.get("tournament_id") or ""): (record, dict(event))
            for record, event in edited_events(
                active_associations(self.decisions), [event for events in self.events.values() for event in events]
            )
        }
        live = {str(event["fingerprint"]) for events in self.events.values() for event in events}
        # tournament id -> whether its adopted event is still on the calendar as adopted
        self.associated = {
            str(record.get("tournament_id") or ""): str(record.get("event_fingerprint") or "") in live
            for record in valid_active_associations(self.decisions, problem=self.problem, plan=self.plan)
        }

    def assertions(self, tournament_id: str) -> list[dict[str, Any]]:
        return [
            record
            for record in active_manual_assertions(self.decisions)
            if str(record.get("tournament_id") or "") == tournament_id
        ]

    def conflicts(
        self, tournament: Mapping[str, Any], placement: Mapping[str, Any], *, booked: bool
    ) -> list[dict[str, str]]:
        """Fixed events in the way. A booked tournament's own rows, as clubs list them, are not in the way."""

        events = overlapping_calendar_events(str(tournament["id"]), placement, self.problem, self.plan)
        age = str(tournament.get("age_group") or "")
        return [event for event in events if not (booked and is_own_booking_event(event, placement, age))]

    def own_events(self, tournament: Mapping[str, Any]) -> list[dict[str, Any]]:
        """Events that name this tournament: same host, date, hall and age group, titled as a tournament."""

        host, day, age = (str(tournament.get(key) or "") for key in ("host_club", "date", "age_group"))
        arena = str(tournament.get("arena") or "").strip().lower()
        same_day = [
            item
            for item in self.tournaments.values()
            if not item.get("cancelled")
            and (str(item.get("host_club") or ""), str(item.get("date") or ""), str(item.get("age_group") or ""))
            == (host, day, age)
        ]
        if len(same_day) != 1:
            return []  # two tournaments of one age group: the title cannot tell them apart
        minutes = self.problem.get("ice_time_minutes") or {}
        return [
            event
            for event in self.events.get((host, day), [])
            if interval_availability(event) == CalendarAvailability.FIXED_BUSY
            and calendar_event_age_tokens(str(event.get("calendar_event") or event.get("title") or "")) == {age.upper()}
            and str(event.get("arena") or event.get("location") or arena).strip().lower() == arena
            and self.owners.get(str(event.get("fingerprint") or ""), str(tournament["id"])) == str(tournament["id"])
            and event_relevance(event, ice_time_minutes=minutes).reason
            in (SIGNAL_TOURNAMENT_TITLE, SIGNAL_PARTICIPANT_LIST)
        ]


def propose(facts: CalendarFacts, tournament: Mapping[str, Any]) -> dict[str, Any] | None:
    """Return the calendar change for one tournament, a review reason, or ``None`` when it already agrees."""

    tournament_id = str(tournament["id"])
    if facts.associated.get(tournament_id):
        return None
    placement = exact_placement(tournament, facts.problem)
    if placement is None:
        return None
    window = _event_interval({"start": placement["start_time"], "end": placement["end_time"]})
    if window is None:
        return None
    named = facts.own_events(tournament)
    own = [event for event in named if _overlaps(window, event)]
    assertions = facts.assertions(tournament_id)
    if tournament_id in facts.judged or tournament_id in facts.edited:
        judged = facts.judged.get(tournament_id)
        accepted, event = ({}, judged) if judged else facts.edited[tournament_id]
        if str(event["date"]) != placement["date"]:
            return _review(REVIEW_OTHER_DATE, [event])
        if not judged and str(event.get("calendar_event") or "") != str(accepted.get("title") or "") and event not in named:
            return _review(REVIEW_RENAMED, [event])
        named = own = [event]
    if own or named:
        if len(own) > 1:
            return _review(REVIEW_SEVERAL, own)
        if not own:
            return _review(REVIEW_ELSEWHERE, named)
        event = own[0]
        agrees = (event["start"], event["end"]) == (placement["start_time"], placement["end_time"])
        if agrees and tournament_id in facts.associated and not {tournament_id} & {*facts.edited, *facts.judged}:
            return None  # the adopted event was only retitled
        if agrees and assertions and len(facts.conflicts(tournament, placement, booked=False)) > 1:
            if not facts.conflicts(tournament, placement, booked=True):
                return None  # the club lists its booking as several rows; only one could be bound
        if reason := _statement_reason(assertions):
            return None if agrees and reason == REVIEW_PINNED else _review(reason, own)
        return {"action": ADOPT_EVENT, "event": event, "start": event["start"], "end": event["end"]}

    booked = bool(assertions) or tournament_id in facts.associated
    conflicts = facts.conflicts(tournament, placement, booked=booked)
    if not conflicts:
        return None
    if reason := _statement_reason(assertions):
        return _review(reason, conflicts)
    starts = [interval[0] if (interval := _event_interval(item)) else 0 for item in conflicts]
    stated = [explicit_interval_fields(record) for record in assertions]  # None: unknown what the club stated
    end_is_planned = bool(stated) and all(fields is not None and "end" not in fields for fields in stated)
    if not end_is_planned or min(starts) <= window[0]:
        return _review(REVIEW_CLASH, conflicts)
    minutes = min(starts) - window[0]
    if minutes < _playing_minutes(tournament, facts.problem):
        return _review(REVIEW_TOO_SHORT, conflicts)
    event = conflicts[starts.index(min(starts))]
    return {
        "action": END_AT_NEXT_EVENT,
        "event": event,
        "start": placement["start_time"],
        "end": event["start"],
        "minutes": minutes,
    }


def _playing_minutes(tournament: Mapping[str, Any], problem: Mapping[str, Any]) -> int:
    """Ice the games need. The governing booking floor applies to new slots, not to booked ice."""

    round_length = (problem.get("round_length_minutes") or {}).get(str(tournament.get("age_group") or ""))
    return minimum_playing_requirement_minutes(
        round_length if isinstance(round_length, int) else None, _tournament_round_count(tournament)
    )


def _statement_reason(assertions: Iterable[Mapping[str, Any]]) -> str | None:
    """Why a club statement keeps the calendar from deciding, if it does."""

    records = list(assertions)
    if any(manual_assertion_projection_status(record) != BOOKING_MANUALLY_BOOKED for record in records):
        return REVIEW_NOT_BOOKED
    if len(records) > 1:
        return REVIEW_NOT_BOOKED
    return REVIEW_PINNED if any(record.get("pinned") for record in records) else None


def _overlaps(window: tuple[int, int], event: Mapping[str, Any]) -> bool:
    interval = _event_interval(event)
    return interval is not None and window[0] < interval[1] and interval[0] < window[1]


def _review(reason: str, events: Iterable[Mapping[str, Any]]) -> dict[str, Any]:
    return {"review": reason, "events": list(events)}
