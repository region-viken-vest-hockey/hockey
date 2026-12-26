"""Compare one season with the club calendars in both directions.

Pure classification over the calendar completeness audit, which already gives every
calendar event one disposition. It adds the plan -> calendar direction and the last
published season, so that these cases can never pass unnoticed:

* a tournament is cancelled or gone from the season while its ice is still booked, and
* the season shows a tournament that its club calendar does not have.

A mismatch is something the calendars contradict. A tournament whose calendar cannot
answer is ``unverified`` instead, with the reason. Nothing here changes the plan:
calendar absence is never cancellation evidence.
"""

from __future__ import annotations

from datetime import date
from typing import Any, Iterable, Mapping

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

_OTHER_SLOT_REASONS = frozenset({"possible_changed_slot_of_plan_tournament", "accepted_association_no_longer_valid"})
_SLOT_FIELDS = ("date", "start_time", "arena", "host_club")
_EVENT_ID_LENGTH = 12


def calendar_agreement(
    *,
    events: Iterable[Mapping[str, Any]],
    sources: Iterable[Mapping[str, Any]],
    tournaments: Iterable[Mapping[str, Any]],
    booked_ids: set[str],
    published: Mapping[str, Mapping[str, Any]] | None,
    as_of: date,
) -> dict[str, Any]:
    """Give every upcoming tournament exactly one coded outcome, and the season one status.

    ``events`` and ``sources`` are the rows of the completeness audit. ``published`` is
    the last published projection by tournament id, or ``None`` before the first one.
    Days before ``as_of`` count only where this season differs from the published one.
    """

    plan = {str(row.get("id") or ""): row for row in tournaments}
    source_by_club = {str(row["club"]): row for row in sources}
    newly_cancelled = {
        tid for tid, row in plan.items()
        if row.get("cancelled") and tid in (published or {}) and not (published or {})[tid].get("cancelled")
    }

    mismatches: list[dict[str, Any]] = []
    matched: dict[str, Mapping[str, Any]] = {}
    still_booked: set[str] = set()
    unclear: dict[str, Mapping[str, Any]] = {}
    other_slot: dict[str, Mapping[str, Any]] = {}
    for event in events:
        disposition, ids = event["disposition"], [str(item) for item in event["tournament_ids"]]
        if disposition == MATCHED:
            for tournament_id in ids:
                matched.setdefault(tournament_id, event)
        elif disposition == AMBIGUOUS:
            target = other_slot if event["reason"] in _OTHER_SLOT_REASONS else unclear
            for tournament_id in ids:
                target.setdefault(tournament_id, event)
        elif disposition == UNMATCHED:
            cancelled = [str(item) for item in event["cancelled_tournament_ids"]]
            for tournament_id in cancelled:
                if tournament_id not in still_booked and (not event["completed"] or tournament_id in newly_cancelled):
                    mismatches.append(_tournament_row(CANCELLED_BUT_BOOKED, plan[tournament_id], event))
                still_booked.add(tournament_id)
            if not cancelled and not event["completed"]:
                mismatches.append(_event_row(EVENT_NOT_IN_SEASON, event))

    for tournament_id, row in (published or {}).items():
        if tournament_id not in plan and not row.get("cancelled"):
            mismatches.append(_tournament_row(MISSING_FROM_SEASON, {**row, "id": tournament_id}))

    in_calendar: list[dict[str, Any]] = []
    unverified: list[dict[str, Any]] = []
    upcoming = [
        (tid, row) for tid, row in plan.items() if not row.get("cancelled") and not is_completed(row.get("date"), as_of)
    ]
    for tournament_id, row in upcoming:
        if tournament_id in matched:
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
        if absence_not_established(source_by_club.get(str(row.get("host_club") or "")), row) is not None:
            unverified.append(_tournament_row(CANCELLATION_UNCHECKED, row))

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
    "CANCELLED_BUT_BOOKED", "DAY_NOT_READ", "EVENT_NOT_IN_SEASON", "IN_CALENDAR", "MISSING_FROM_SEASON", "NOT_IN_CALENDAR", "OTHER_SLOT",
    "STATUS_AGREES", "STATUS_MISMATCH", "STATUS_NOT_PROVEN", "UNCLEAR_EVENT", "absence_not_established",
    "calendar_agreement",
]
