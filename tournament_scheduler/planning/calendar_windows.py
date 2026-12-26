"""Read a club's busy calendar intervals: what blocks a tournament and what the host may move."""

from __future__ import annotations

from datetime import date
from typing import Any, Dict, List, Mapping, Optional, Tuple

from tournament_scheduler.booking.calendar_availability import CalendarAvailability, interval_availability
from tournament_scheduler.booking.calendar_bookings import associated_tournament_for_event, event_fingerprint
from tournament_scheduler.planning.club_profile_contract import filter_intervals_by_footprint


def _time_to_minutes(value: str) -> int:
    """Parse an ``HH:MM`` clock string into minutes since midnight.

    Accepts ``"24:00"`` (and other hour values >= 24) as the end-of-day
    boundary `pipeline.stage3_helpers._build_club_busy_intervals` emits for
    events running to/through midnight -- ``datetime.time`` itself rejects
    an hour of 24, so this can't just reuse `utils.slot_finder.parse_time`.
    """
    hour, minute = (int(part) for part in value.split(":", 1))
    return hour * 60 + minute


def _busy_windows_for_availability(
    club_busy_intervals: Optional[Mapping[str, List[Dict[str, str]]]],
    club: Optional[str],
    on_date: date,
    *,
    availability: Optional[CalendarAvailability] = None,
) -> List[Tuple[int, int]]:
    """Return ``(start_minutes, end_minutes)`` windows of one availability class.

    The canonical, planner-neutral reader over the ``club_busy_intervals``
    evidence a ``planning_problem`` carries. ``availability=None`` returns
    every interval regardless of class. An empty result does NOT mean "free
    all day": callers must additionally confirm the club's
    ``club_calendar_status`` is ``"known"`` before treating the absence of
    entries as evidence of availability.
    """
    filtered = filter_intervals_by_footprint(club_busy_intervals, club, on_date)
    windows: List[Tuple[int, int]] = []
    for entry in filtered:
        if availability is not None and interval_availability(entry) != availability:
            continue
        try:
            windows.append((_time_to_minutes(entry["start"]), _time_to_minutes(entry["end"])))
        except (KeyError, ValueError):
            continue
    return windows


def fixed_busy_windows(
    club_busy_intervals: Optional[Mapping[str, List[Dict[str, str]]]],
    club: Optional[str],
    on_date: date,
) -> List[Tuple[int, int]]:
    """Return *club*'s ``fixed_busy`` (cannot displace) windows on *on_date*."""
    return _busy_windows_for_availability(
        club_busy_intervals, club, on_date, availability=CalendarAvailability.FIXED_BUSY
    )


def _fixed_busy_windows_for_tournament(
    club_busy_intervals: Optional[Mapping[str, List[Dict[str, str]]]],
    club: Optional[str],
    on_date: date,
    *,
    tournament_id: str | None,
    problem: Mapping[str, Any] | None,
) -> List[Tuple[int, int]]:
    """Return fixed-busy windows, excluding this tournament's confirmed booking."""

    if not club_busy_intervals or not club:
        return []
    filtered = filter_intervals_by_footprint(club_busy_intervals, club, on_date)
    windows: List[Tuple[int, int]] = []
    for entry in filtered:
        if interval_availability(entry) != CalendarAvailability.FIXED_BUSY:
            continue
        event = {**entry, "club": club, "fingerprint": event_fingerprint({**entry, "club": club})}
        if tournament_id and associated_tournament_for_event(problem, event) == str(tournament_id):
            continue
        try:
            windows.append((_time_to_minutes(entry["start"]), _time_to_minutes(entry["end"])))
        except (KeyError, ValueError):
            continue
    return windows


def movable_busy_windows(
    club_busy_intervals: Optional[Mapping[str, List[Dict[str, str]]]],
    club: Optional[str],
    on_date: date,
) -> List[Tuple[int, int]]:
    """Return *club*'s ``movable_busy`` (host-controlled) windows on *on_date*."""
    return _busy_windows_for_availability(
        club_busy_intervals, club, on_date, availability=CalendarAvailability.MOVABLE_BUSY
    )


def _overlaps_any(windows: List[Tuple[int, int]], start_time: Optional[str], duration_minutes: int) -> bool:
    if not start_time or duration_minutes <= 0:
        return False
    try:
        new_start = _time_to_minutes(start_time)
    except ValueError:
        return False
    new_end = new_start + duration_minutes
    for busy_start, busy_end in windows:
        if new_start < busy_end and busy_start < new_end:
            return True
    return False


def external_busy_windows(
    club_busy_intervals: Optional[Mapping[str, List[Dict[str, str]]]],
    club: Optional[str],
    on_date: date,
    *,
    kind: Optional[str] = "external",
) -> List[Tuple[int, int]]:
    """Backward-compatible busy-window reader keyed on the legacy ``kind`` tag.

    Prefer :func:`fixed_busy_windows`/:func:`movable_busy_windows`, which read
    the authoritative ``availability`` field directly. ``kind="external"``
    maps to ``fixed_busy``, ``kind="club_controlled"`` to ``movable_busy`` and
    ``kind=None`` to every interval -- the previous behavior, preserved for
    callers that predate the explicit availability model.
    """
    availability: Optional[CalendarAvailability]
    if kind == "external":
        availability = CalendarAvailability.FIXED_BUSY
    elif kind == "club_controlled":
        availability = CalendarAvailability.MOVABLE_BUSY
    elif kind is None:
        availability = None
    else:
        # An unknown legacy kind: fall back to a raw kind filter so a caller
        # passing something else still gets exactly the old semantics.
        if not club_busy_intervals or not club:
            return []
        date_str = on_date.isoformat()
        windows: List[Tuple[int, int]] = []
        for entry in club_busy_intervals.get(club, []):
            if entry.get("date") != date_str or entry.get("kind", "external") != kind:
                continue
            try:
                windows.append((_time_to_minutes(entry["start"]), _time_to_minutes(entry["end"])))
            except (KeyError, ValueError):
                continue
        return windows
    return _busy_windows_for_availability(club_busy_intervals, club, on_date, availability=availability)


def external_calendar_conflict(
    club_busy_intervals: Optional[Mapping[str, List[Dict[str, str]]]],
    club: Optional[str],
    on_date: date,
    start_time: Optional[str],
    duration_minutes: int,
    *,
    tournament_id: str | None = None,
    problem: Mapping[str, Any] | None = None,
) -> bool:
    """True if ``[start_time, start_time + duration_minutes)`` on *on_date*
    overlaps any of *club*'s ``fixed_busy`` windows.

    Only genuine external commitments count. A ``movable_busy`` interval
    (host-controlled ice the club itself may displace) is never a
    hard conflict -- see :func:`movable_calendar_opportunity` for the
    non-blocking counterpart.
    """
    if not club:
        return False
    windows = (
        _fixed_busy_windows_for_tournament(
            club_busy_intervals,
            club,
            on_date,
            tournament_id=tournament_id,
            problem=problem,
        )
        if tournament_id and problem is not None
        else fixed_busy_windows(club_busy_intervals, club, on_date)
    )
    return _overlaps_any(windows, start_time, duration_minutes)


def movable_calendar_opportunity(
    club_busy_intervals: Optional[Mapping[str, List[Dict[str, str]]]],
    club: Optional[str],
    on_date: date,
    start_time: Optional[str],
    duration_minutes: int,
) -> Optional[Dict[str, str]]:
    """Return the ``movable_busy`` interval the tournament interval overlaps.

    Non-blocking counterpart to :func:`external_calendar_conflict`. A club
    placed inside its own host-controlled interval is feasible, but the
    placement displaces an existing (movable) event and therefore carries an
    explicit host-confirmation requirement. Returning the raw interval lets
    the caller/evidence explain *which* event must be moved instead of only
    reporting an opaque flag.
    """
    if not club or not start_time or duration_minutes <= 0:
        return None
    try:
        new_start = _time_to_minutes(start_time)
    except ValueError:
        return None
    new_end = new_start + duration_minutes
    filtered = filter_intervals_by_footprint(club_busy_intervals, club, on_date)
    for entry in filtered:
        if interval_availability(entry) != CalendarAvailability.MOVABLE_BUSY:
            continue
        try:
            busy_start = _time_to_minutes(entry["start"])
            busy_end = _time_to_minutes(entry["end"])
        except (KeyError, ValueError):
            continue
        if new_start < busy_end and busy_start < new_end:
            return dict(entry)
    return None


def club_controlled_allocation_conflict(
    club_busy_intervals: Optional[Mapping[str, List[Dict[str, str]]]],
    club: Optional[str],
    on_date: date,
    start_time: Optional[str],
    duration_minutes: int,
) -> bool:
    """Backward-compatible boolean form of :func:`movable_calendar_opportunity`."""
    return (
        movable_calendar_opportunity(
            club_busy_intervals, club, on_date, start_time, duration_minutes
        )
        is not None
    )
