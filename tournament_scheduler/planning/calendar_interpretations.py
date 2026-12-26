"""Overlay a candidate's inferred availability on the scraped calendar, for verification only."""

from __future__ import annotations

from typing import Any, Dict, Iterable, List, Mapping, Optional

from tournament_scheduler.booking.calendar_availability import CLASSIFICATION_SOURCE_INFERRED, CalendarAvailability


def apply_calendar_interpretations(
    club_busy_intervals: Optional[Mapping[str, List[Dict[str, str]]]],
    interpretations: Optional[Iterable[Mapping[str, Any]]],
) -> Mapping[str, List[Dict[str, str]]]:
    """Overlay controller-requested *inferred* availability interpretations.

    A candidate may carry ``calendar_interpretations`` recording that a
    specific *unclassified* scraped event is, in the controller's judgment,
    host-controlled movable capacity. This does **not** mutate the Stage 2
    source calendar: it re-applies the interpretation here, for verification
    only, so the raw scraped fact stays whatever the source said. The
    resulting interval becomes ``movable_busy`` with
    ``classification_source: "inferred"`` and an explicit host-confirmation
    requirement, which is exactly how the verifier already treats a
    configured movable interval -- an inferred fact can never look like
    confirmed free ice.

    Only an interval whose current class is still ambiguous can be
    reinterpreted: eligibility is re-derived from the event title through the
    same per-club rules used during normalization, so a configured
    ``fixed_busy`` or ``movable_busy`` interval is never overwritten and an
    imported booking cannot be turned into movable capacity by candidate data
    alone. A ``fixed_busy`` interval with no configured rule stays
    ``fixed_busy`` (never assumed free) but is eligible for investigation.
    """
    entries = interpretations or ()
    if not entries or not club_busy_intervals:
        return club_busy_intervals or {}
    from tournament_scheduler.booking.calendar_availability import is_unclassified_event

    merged: Dict[str, List[Dict[str, str]]] = {
        club: [dict(entry) for entry in club_entries]
        for club, club_entries in club_busy_intervals.items()
    }
    for interpretation in entries:
        if not isinstance(interpretation, Mapping):
            continue
        club = str(interpretation.get("club") or "")
        if not club or club not in merged:
            continue
        for entry in merged[club]:
            title = str(entry.get("calendar_event") or "")
            if not title or not is_unclassified_event(club, title):
                continue
            if interpretation.get("date") and entry.get("date") != interpretation.get("date"):
                continue
            if interpretation.get("calendar_event") and entry.get("calendar_event") != interpretation.get("calendar_event"):
                continue
            if interpretation.get("start") and entry.get("start") != interpretation.get("start"):
                continue
            entry["availability"] = CalendarAvailability.MOVABLE_BUSY.value
            entry["kind"] = "club_controlled"
            entry["classification_source"] = CLASSIFICATION_SOURCE_INFERRED
            entry["requires_host_confirmation"] = "true"
            reason = str(interpretation.get("reason") or "").strip()
            if reason:
                entry["reason"] = reason
            elif not entry.get("reason"):
                entry["reason"] = (
                    "controller-inferred host-controlled interval; host confirmation required"
                )
    return merged
