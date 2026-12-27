"""Compare one season with the club calendars in both directions.

Pure classification over the calendar completeness audit, which already gives every
calendar event one disposition. It adds the plan -> calendar direction and the last
published season, so that these cases can never pass unnoticed:

* a tournament is cancelled or gone from the season while its ice is still booked, and
* the season shows a tournament that its club calendar does not have.

A mismatch is something the calendars contradict. A tournament whose calendar cannot
answer is ``unverified`` instead, with the reason. So is a tournament that was cancelled for
good: its cancellation must reach the public before the club has cleared its calendar, and
people would turn up if the calendar could hold it back. Nothing here changes the plan:
calendar absence is never cancellation evidence.
"""

from __future__ import annotations

from datetime import date
from typing import Any, Collection, Iterable, Mapping

from tournament_scheduler.booking.assessment_candidates import INTERVAL_IDENTITY_TOLERANCE_MINUTES
from tournament_scheduler.booking.calendar_completeness import AMBIGUOUS, MATCHED, UNMATCHED
from tournament_scheduler.booking.source_coverage import date_in_observed_window
from tournament_scheduler.planning.completion import is_completed

STATUS_AGREES = "AGREES"
STATUS_MISMATCH = "MISMATCH"
STATUS_NOT_PROVEN = "NOT_PROVEN"

IN_CALENDAR = "in_calendar"

CANCELLED_BUT_BOOKED = "cancelled_but_in_calendar"
MISSING_FROM_SEASON = "published_tournament_missing_from_season"
EVENT_NOT_IN_SEASON = "calendar_event_not_in_season"
NOT_IN_CALENDAR = "tournament_not_in_calendar"
OTHER_SLOT = "calendar_has_another_slot"

UNCLEAR_EVENT = "calendar_event_is_unclear"
AWAITING_HOST = "new_proposal_awaiting_host"
CALENDAR_OMITS_TOURNAMENTS = "calendar_does_not_list_tournaments"
CALENDAR_UNUSABLE = "calendar_not_usable"
CALENDAR_INCOMPLETE = "calendar_not_read_completely"
DAY_NOT_READ = "calendar_not_read_for_that_day"
CANCELLATION_UNCHECKED = "cancellation_cannot_be_checked"
CANCELLED_WAITING_FOR_CLUB = "cancelled_waiting_for_club_to_remove_it"
CANCELLED_SLOT_IN_USE = "cancelled_slot_has_another_event"

_OTHER_SLOT_REASONS = frozenset(
    {
        "possible_changed_slot_of_plan_tournament",
        "accepted_association_no_longer_valid",
        "accepted_event_changed_in_calendar",
    }
)
_ACCEPTED_EVENT_CHANGED = "accepted_event_identity_missing_from_calendar"
_CO_BOOKED = "co_booked_with_matched_tournament"
_SLOT_FIELDS = ("date", "start_time", "arena", "host_club")
_EVENT_ID_LENGTH = 12

Slot = tuple[str, "int | None", "int | None"]


def calendar_agreement(
    *,
    events: Iterable[Mapping[str, Any]],
    sources: Iterable[Mapping[str, Any]],
    tournaments: Iterable[Mapping[str, Any]],
    booked_ids: set[str],
    published: Mapping[str, Mapping[str, Any]] | None,
    planned_ends: Mapping[str, str],
    as_of: date,
    cancelled_for_good: Collection[str] = (),
) -> dict[str, Any]:
    """Give every upcoming tournament exactly one coded outcome, and the season one status.

    ``events`` and ``sources`` are the rows of the completeness audit. ``published`` is
    the last published projection by tournament id, or ``None`` before the first one.
    ``planned_ends`` is the planned end of each tournament's ice time. ``cancelled_for_good``
    names the cancelled tournaments that the operator decided will not be played.
    Days before ``as_of`` count only where this season differs from the published one.
    """

    events = list(events)
    plan = {str(row.get("id") or ""): row for row in tournaments}
    slots = {tid: _slot(row.get("date"), row.get("start_time"), planned_ends.get(tid)) for tid, row in plan.items()}
    source_by_club = {str(row["club"]): row for row in sources}
    newly_cancelled = {
        tid for tid, row in plan.items()
        if row.get("cancelled") and tid in (published or {}) and not (published or {})[tid].get("cancelled")
    }

    mismatches: list[dict[str, Any]] = []
    unverified: list[dict[str, Any]] = []
    matched: dict[str, Mapping[str, Any]] = {}
    still_booked: set[str] = set()
    unclear: dict[str, Mapping[str, Any]] = {}
    other_slot: dict[str, Mapping[str, Any]] = {}
    on_time: set[str] = set()
    for event in events:
        disposition, ids = event["disposition"], [str(item) for item in event["tournament_ids"]]
        if event["reason"] == _CO_BOOKED:
            continue  # it fills the slot, but only the event that identifies the tournament says when it is
        if disposition == MATCHED:
            for tournament_id in ids:
                at_planned_time = _fits(event, slots[tournament_id])
                if at_planned_time or tournament_id not in matched:
                    matched[tournament_id] = event
                if at_planned_time:
                    other_slot.pop(tournament_id, None)
                    on_time.add(tournament_id)
                elif tournament_id not in on_time:
                    other_slot[tournament_id] = event
        elif disposition == AMBIGUOUS:
            for tournament_id in ids:
                moved = event["reason"] in _OTHER_SLOT_REASONS or (
                    event["reason"] == _ACCEPTED_EVENT_CHANGED and not _fits(event, slots[tournament_id])
                )
                (other_slot if moved else unclear).setdefault(tournament_id, event)
        elif disposition == UNMATCHED:
            cancelled = [str(item) for item in event["cancelled_tournament_ids"]]
            for tournament_id in cancelled:
                if tournament_id not in still_booked and (not event["completed"] or tournament_id in newly_cancelled):
                    if tournament_id in cancelled_for_good:
                        unverified.append(_tournament_row(CANCELLED_WAITING_FOR_CLUB, plan[tournament_id], event))
                    else:
                        mismatches.append(_tournament_row(CANCELLED_BUT_BOOKED, plan[tournament_id], event))
                still_booked.add(tournament_id)
            if not cancelled and not event["completed"]:
                mismatches.append(_event_row(EVENT_NOT_IN_SEASON, event))

    for tournament_id, row in (published or {}).items():
        if tournament_id not in plan and not row.get("cancelled"):
            mismatches.append(_tournament_row(MISSING_FROM_SEASON, {**row, "id": tournament_id}))

    in_calendar: list[dict[str, Any]] = []
    upcoming = [
        (tid, row) for tid, row in plan.items() if not row.get("cancelled") and not is_completed(row.get("date"), as_of)
    ]
    for tournament_id, row in upcoming:
        if tournament_id in on_time:
            in_calendar.append(_tournament_row(IN_CALENDAR, row, matched[tournament_id]))
        elif tournament_id in other_slot:
            mismatches.append(_tournament_row(OTHER_SLOT, row, other_slot[tournament_id]))
        elif tournament_id in unclear:
            unverified.append(_tournament_row(UNCLEAR_EVENT, row, unclear[tournament_id]))
        elif (reason := absence_not_established(source_by_club.get(str(row.get("host_club") or "")), row)) is not None:
            unverified.append(_tournament_row(reason, row))
        elif tournament_id not in booked_ids and _slot_is_new(row, published, tournament_id):
            unverified.append(_tournament_row(AWAITING_HOST, row))
        else:
            mismatches.append(_tournament_row(NOT_IN_CALENDAR, row))
    for tournament_id in newly_cancelled - still_booked:
        row = plan[tournament_id]
        if occupant := _occupant(events, slots[tournament_id], str(row.get("host_club") or ""), slots):
            unverified.append(_tournament_row(CANCELLED_SLOT_IN_USE, row, occupant))
        elif absence_not_established(source_by_club.get(str(row.get("host_club") or "")), row) is not None:
            unverified.append(_tournament_row(CANCELLATION_UNCHECKED, row))
    # An event is read through its tournament above. One that also claims a tournament that is
    # accounted for by another event would otherwise never be seen.
    shown = {row["event"]["event_fingerprint"] for row in (*in_calendar, *mismatches, *unverified) if row["event"]}
    for event in events:
        if event["disposition"] == AMBIGUOUS and not event["completed"] and event["event_fingerprint"] not in shown:
            unverified.append(_event_row(UNCLEAR_EVENT, event))

    for item in in_calendar:
        planned = {"start": item["start"], "end": str(planned_ends.get(item["tournament_id"]) or "")}
        seen = {key: item["event"][key] for key in planned}
        item["planned_time"], item["time_differs"] = planned, planned != seen
    for item in (*in_calendar, *mismatches, *unverified):
        item["recorded_as_booked"] = item["tournament_id"] in booked_ids
        item["changes_published_season"] = item["code"] == MISSING_FROM_SEASON or item["tournament_id"] in newly_cancelled
    order = ("date", "club", "start", "id", "code")
    for rows in (in_calendar, mismatches, unverified):
        rows.sort(key=lambda item: tuple(item[key] for key in order))
    not_fresh = sorted(club for club, source in source_by_club.items() if source["freshness"])
    unproven = bool(unverified or not_fresh or not source_by_club)
    return {
        "status": STATUS_MISMATCH if mismatches else STATUS_NOT_PROVEN if unproven else STATUS_AGREES,
        "upcoming_tournament_count": len(upcoming),
        "in_calendar_count": len(in_calendar),
        "in_calendar": in_calendar,
        "mismatches": mismatches,
        "unverified": unverified,
        "clubs_not_fresh": not_fresh,
    }


def absence_not_established(source: Mapping[str, Any] | None, tournament: Mapping[str, Any]) -> str | None:
    """Why a missing event says nothing here, or ``None`` when the calendar should have shown it.

    This does not ask for proven coverage. A completely read calendar that lacks a
    tournament is worth a person's attention even when the source cannot prove absence.
    """

    if source is None:
        return CALENDAR_UNUSABLE
    if source["calendar_publishes_tournaments"] is False:
        return CALENDAR_OMITS_TOURNAMENTS
    if not source["events_usable"]:
        return CALENDAR_UNUSABLE
    if source["source_integrity"] != "complete":
        return CALENDAR_INCOMPLETE
    return None if date_in_observed_window(tournament.get("date"), source) else DAY_NOT_READ


def _slot(day: Any, start: Any, end: Any) -> Slot:
    return str(day or ""), _minutes(start), _minutes(end)


def _minutes(value: Any) -> int | None:
    hour, _, minute = str(value or "").partition(":")
    return int(hour) * 60 + int(minute) if hour.isdigit() and minute.isdigit() else None


def _fits(event: Mapping[str, Any], planned: Slot) -> bool:
    """The event covers the planned time, or differs from it by no more than calendars normally drift."""

    day, start, end = _slot(event["date"], event["start"], event["end"])
    if day != planned[0] or start is None or end is None or planned[1] is None or planned[2] is None:
        return False
    near = max(abs(start - planned[1]), abs(end - planned[2])) <= INTERVAL_IDENTITY_TOLERANCE_MINUTES
    return near or (start <= planned[1] and planned[2] <= end)


def _occupant(
    events: Iterable[Mapping[str, Any]], cancelled: Slot, club: str, slots: Mapping[str, Slot]
) -> Mapping[str, Any] | None:
    """An event on a cancelled tournament's ice that is not just another tournament's own booking."""

    day, start, end = cancelled
    for event in events:
        event_day, event_start, event_end = _slot(event["date"], event["start"], event["end"])
        if event["club"] != club or event_day != day or None in (start, end, event_start, event_end):
            continue
        assert start is not None and end is not None and event_start is not None and event_end is not None
        if not (event_start < end and start < event_end):
            continue
        owners = [slots[str(tid)] for tid in event["tournament_ids"]] if event["disposition"] == MATCHED else []
        starts, ends = [item[1] for item in owners if item[1] is not None], [item[2] for item in owners if item[2] is not None]
        tolerance = INTERVAL_IDENTITY_TOLERANCE_MINUTES
        if starts and ends and min(starts) - event_start <= tolerance and event_end - max(ends) <= tolerance:
            continue  # the other tournaments account for the whole event
        return event
    return None


def _slot_is_new(row: Mapping[str, Any], published: Mapping[str, Mapping[str, Any]] | None, tournament_id: str) -> bool:
    before = (published or {}).get(tournament_id)
    return before is None or bool(before.get("cancelled")) or any(
        str(before.get(field) or "") != str(row.get(field) or "") for field in _SLOT_FIELDS
    )


def _tournament_row(code: str, row: Mapping[str, Any], event: Mapping[str, Any] | None = None) -> dict[str, Any]:
    tournament_id = str(row.get("id") or "")
    return {
        "id": tournament_id,
        "code": code,
        "tournament_id": tournament_id,
        "club": str(row.get("host_club") or ""),
        "age_group": str(row.get("age_group") or ""),
        "date": str(row.get("date") or ""),
        "start": str(row.get("start_time") or ""),
        "event": _event_facts(event),
    }


def _event_row(code: str, event: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "id": str(event["event_fingerprint"])[:_EVENT_ID_LENGTH],
        "code": code,
        "tournament_id": "",
        "club": event["club"],
        "age_group": "",
        "date": event["date"],
        "start": event["start"],
        "event": _event_facts(event),
    }


def _event_facts(event: Mapping[str, Any] | None) -> dict[str, Any] | None:
    if event is None:
        return None
    return {key: event[key] for key in ("event_fingerprint", "date", "start", "end", "title", "reason")}


__all__ = [
    "AWAITING_HOST", "CALENDAR_INCOMPLETE", "CALENDAR_OMITS_TOURNAMENTS", "CALENDAR_UNUSABLE", "CANCELLATION_UNCHECKED",
    "CANCELLED_SLOT_IN_USE", "CANCELLED_WAITING_FOR_CLUB",
    "CANCELLED_BUT_BOOKED", "DAY_NOT_READ", "EVENT_NOT_IN_SEASON", "IN_CALENDAR", "MISSING_FROM_SEASON", "NOT_IN_CALENDAR", "OTHER_SLOT",
    "STATUS_AGREES", "STATUS_MISMATCH", "STATUS_NOT_PROVEN", "UNCLEAR_EVENT", "absence_not_established",
    "calendar_agreement",
]
