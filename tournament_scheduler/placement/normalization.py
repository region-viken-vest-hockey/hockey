"""Placed / provisional / unplaced placement-state normalization.

``season_plan`` means *the actual schedule*. A tournament belongs in
``plan.tournaments`` only when it has a concrete placement that is either
verified against the planning contract (*placed*) or explicitly marked as a
concrete-but-confirmation-required candidate (*provisional*).

A tournament the deterministic search could not place -- or whose concrete
placement provably collides with a trusted/fixed external calendar booking
with no accepted alternative -- is *unplaced*: it must be removed from
``plan.tournaments`` and retained only as structured planning work in
``unresolved_tournament_placements`` with a stable finding identity
(:mod:`tournament_scheduler.placement.findings`). That keeps every normal
season-plan consumer (participation, hosting, opponent/game counts, CSV/XLSX/
Spond/ICS/club exports) from mistaking an unplaced obligation for scheduled
hockey, while the obligation stays visible in the manual/findings surfaces.

This module owns one classification (:func:`classify_tournament`) and one
normalizer (:func:`normalize_unplaced_placements`) shared by the arena-conflict
decision, the export chokepoint and the canonical-season normalization
command, so the state model cannot drift between callers.
"""

from __future__ import annotations

from typing import Any, Mapping, Optional

from tournament_scheduler.placement.findings import (
    _assign_finding_ids,
    _obligation_from_tournament,
    _reuse_or_create_obligation,
)
from tournament_scheduler.planning.contract import (
    apply_calendar_interpretations,
    external_calendar_conflict,
)

PLACED = "placed"
PROVISIONAL = "provisional"
UNPLACED = "unplaced"

# Classification reasons (stable machine-readable codes, not operator prose).
REASON_NO_CONCRETE_SLOT = "no_concrete_slot"
REASON_EXHAUSTED_SEARCH = "exhausted_placement_search"
REASON_FIXED_EXTERNAL_CONFLICT = "fixed_external_calendar_conflict"
REASON_ARENA_CONFLICT = "arena_conflict_no_alternative"
REASON_CALENDAR_UNAVAILABLE = "calendar_unavailable"
REASON_HOST_CONFIRMATION_REQUIRED = "host_confirmation_required"
REASON_APPROVED = "operator_approved"
# A canonical date policy (for example a holiday week) excludes the date, so
# the placement cannot be kept; the obligation is retained for relocation.
REASON_EXCLUDED_DATE = "excluded_date_policy"


def _is_operator_confirmed(record: Optional[Mapping[str, Any]]) -> bool:
    """True when an operator has explicitly confirmed this placement.

    An approval (or a live placement lock) is explicit external confirmation:
    the placement is scheduled even if a scraped calendar disagrees, so it is
    *placed* rather than provisional/unplaced.
    """
    if not isinstance(record, Mapping):
        return False
    if record.get("placement_locked"):
        return True
    return str(record.get("status") or "") == "approved"


def _normalized_approvals(approvals: Any) -> dict[str, Mapping[str, Any]]:
    """Accept either a decisions mapping or an ``approval_report`` result."""
    if isinstance(approvals, Mapping) and isinstance(approvals.get("tournaments"), list):
        return {
            str(entry.get("tournament_id")): entry
            for entry in approvals["tournaments"]
            if isinstance(entry, Mapping)
        }
    if isinstance(approvals, Mapping):
        return {
            str(key): value
            for key, value in approvals.items()
            if isinstance(value, Mapping)
        }
    return {}


def placement_interval(
    tournament: Mapping[str, Any],
    problem: Optional[Mapping[str, Any]] = None,
    ice_time_for_age_group: Optional[Mapping[str, int]] = None,
):
    """The tournament's occupied interval, or ``None`` without a concrete slot.

    An accepted per-tournament duration replaces the age-group default, as in
    the hard verifier. The default would otherwise stretch a shorter accepted
    booking into the next calendar event and report a conflict that is not real.
    """
    from tournament_scheduler.booking.arena_conflicts import tournament_interval
    from tournament_scheduler.season.ice_time_overrides import overrides_from_problem
    from tournament_scheduler.serialization.season_plan import tournament_from_dict

    if not tournament.get("start_time"):
        return None
    ice_time = ice_time_for_age_group
    if ice_time is None:
        ice_time = (problem or {}).get("ice_time_minutes") or (problem or {}).get("round_length_minutes") or {}
    try:
        return tournament_interval(
            tournament_from_dict(tournament),
            ice_time,
            overrides_by_tournament=overrides_from_problem(problem),
        )
    except (KeyError, ValueError, TypeError):
        return None


def _calendar_status(problem: Optional[Mapping[str, Any]]) -> Mapping[str, str]:
    return (problem or {}).get("club_calendar_status") or {}


def _busy_intervals(
    problem: Optional[Mapping[str, Any]], plan: Mapping[str, Any]
) -> Mapping[str, Any]:
    return apply_calendar_interpretations(
        (problem or {}).get("club_busy_intervals") or {},
        plan.get("calendar_interpretations"),
    )


def _own_accepted_calendar_booking(
    problem: Optional[Mapping[str, Any]], tournament: Mapping[str, Any]
) -> bool:
    from tournament_scheduler.booking.calendar_bookings import (
        BOOKING_AUTHORITY_CALENDAR,
        accepted_booking_interval_evidence,
    )

    evidence = accepted_booking_interval_evidence(problem, tournament) or {}
    return evidence.get("authority") == BOOKING_AUTHORITY_CALENDAR


def placement_conflict_with(
    busy_intervals: Mapping[str, Any],
    interval: Any,
    tournament: Mapping[str, Any],
    problem: Optional[Mapping[str, Any]],
) -> bool:
    """True when *interval* overlaps a fixed event that is not its own booking."""
    # Only an accepted calendar booking that matches the current interval
    # exactly may exclude its own event. Every other fixed event still
    # conflicts, and a stale association excludes nothing.
    own_booking = _own_accepted_calendar_booking(problem, tournament)
    conflict = external_calendar_conflict(
        busy_intervals,
        interval.host_club,
        interval.start.date(),
        interval.start.strftime("%H:%M"),
        int((interval.end - interval.start).total_seconds() // 60),
        tournament_id=str(tournament.get("id") or "") if own_booking else None,
        problem=problem if own_booking else None,
    )
    return conflict and not _only_rows_of_its_own_booking(busy_intervals, tournament, problem)


def _only_rows_of_its_own_booking(
    busy_intervals: Mapping[str, Any], tournament: Mapping[str, Any], problem: Optional[Mapping[str, Any]]
) -> bool:
    """A club may list one booked tournament as several rows, for example one for each visiting club."""

    from tournament_scheduler.booking.calendar_bookings import accepted_booking_interval_evidence
    from tournament_scheduler.booking.placement_conflicts import (
        exact_placement,
        is_own_booking_event,
        overlapping_calendar_events,
    )

    placement = exact_placement(tournament, problem)
    if placement is None or accepted_booking_interval_evidence(problem, tournament) is None:
        return False
    calendar = {**(problem or {}), "club_busy_intervals": busy_intervals}
    events = overlapping_calendar_events(str(tournament.get("id") or ""), placement, calendar)
    age_group = str(tournament.get("age_group") or "")
    return bool(events) and all(is_own_booking_event(event, placement, age_group) for event in events)


def classify_tournament(
    tournament: Mapping[str, Any],
    problem: Optional[Mapping[str, Any]] = None,
    *,
    approvals: Any = None,
    busy_intervals: Optional[Mapping[str, Any]] = None,
    ice_time_for_age_group: Optional[Mapping[str, int]] = None,
) -> dict[str, Any]:
    """Classify one tournament dict as placed, provisional or unplaced.

    Returns ``{"state", "reason", "tournament_id", "age_group", "date"}``.
    """
    from tournament_scheduler.repair.host_placement import is_manual_slot_failure

    tournament_id = str(tournament.get("id") or "")
    base = {
        "tournament_id": tournament_id,
        "age_group": str(tournament.get("age_group") or ""),
        "date": str(tournament.get("date") or ""),
        "host_club": str(tournament.get("host_club") or ""),
    }
    if tournament.get("cancelled"):
        return {**base, "state": PLACED, "reason": "cancelled"}

    record = _normalized_approvals(approvals).get(tournament_id)
    if _is_operator_confirmed(record):
        return {**base, "state": PLACED, "reason": REASON_APPROVED}

    # No concrete slot at all (e.g. a legacy arena-conflict demotion that
    # cleared start_time): there is nothing to schedule or export. A bare
    # missing start_time without any manual/unplaced marker is not a
    # placement obligation -- it is a malformed scheduled tournament, so it
    # is left in place for the hard verifier to reject rather than being
    # silently demoted into work that hides the defect.
    if not tournament.get("start_time"):
        if not tournament.get("manual_booking_reason"):
            return {**base, "state": PLACED, "reason": "missing_start_time_unverified"}
        return {**base, "state": UNPLACED, "reason": REASON_NO_CONCRETE_SLOT}

    # The legacy/pre-fix marker for a genuinely exhausted slot search. The
    # fix no longer creates these, but an already-generated plan may carry
    # them; they must be normalized back into planning work.
    if is_manual_slot_failure(tournament):
        return {**base, "state": UNPLACED, "reason": REASON_EXHAUSTED_SEARCH}

    # A host-controlled movable interval is a concrete candidate that merely
    # needs host confirmation -- provisional, never unplaced.
    if tournament.get("requires_host_confirmation"):
        return {**base, "state": PROVISIONAL, "reason": REASON_HOST_CONFIRMATION_REQUIRED}

    # Calendar unavailable/untrusted with an explicit provisional workflow:
    # the placement is real enough to retain but must stay visibly marked.
    if tournament.get("manual_booking_reason"):
        return {**base, "state": PROVISIONAL, "reason": REASON_CALENDAR_UNAVAILABLE}

    busy = busy_intervals
    if busy is None:
        busy = _busy_intervals(problem, {})

    interval = placement_interval(tournament, problem, ice_time_for_age_group)
    if interval is not None and interval.host_club:
        status = _calendar_status(problem)
        # A known calendar whose concrete interval overlaps a trusted/fixed
        # external booking cannot be scheduled as-is.
        if not status or status.get(interval.host_club, "unknown") == "known":
            if placement_conflict_with(busy, interval, tournament, problem):
                return {
                    **base,
                    "state": UNPLACED,
                    "reason": REASON_FIXED_EXTERNAL_CONFLICT,
                    "evidence": {
                        "arena": interval.arena,
                        "interval": interval.interval_label,
                        "host_club": interval.host_club,
                    },
                }
    return {**base, "state": PLACED, "reason": "verified"}


def normalize_unplaced_placements(
    plan: dict[str, Any],
    problem: Optional[Mapping[str, Any]] = None,
    *,
    approvals: Any = None,
) -> dict[str, Any]:
    """Remove genuinely unplaced tournaments and record stable obligations.

    Mutates *plan* in place: unplaced tournaments are removed from
    ``tournaments``; ``unresolved_tournament_placements`` owns them instead.
    Provisional placements are retained but marked so they are never rendered
    as verified free ice. Returns a report of what changed.
    """
    tournaments = [t for t in (plan.get("tournaments") or []) if isinstance(t, dict)]
    ice_time = (problem or {}).get("ice_time_minutes") or (problem or {}).get("round_length_minutes") or {}
    busy = _busy_intervals(problem, plan)
    approvals_index = _normalized_approvals(approvals)

    obligations = [dict(entry) for entry in (plan.get("unresolved_tournament_placements") or []) if isinstance(entry, Mapping)]
    used_obligations: "set[int]" = set()
    kept: list[dict[str, Any]] = []
    provisional: list[dict[str, Any]] = []
    unplaced: list[dict[str, Any]] = []
    removed_ids: set[str] = set()

    for tournament in tournaments:
        if not tournament.get("cancelled"):
            # A calendar-unavailable placement with no explicit marker would
            # otherwise be indistinguishable from verified free ice; mark it
            # before classifying so the classification and the render agree.
            status = _calendar_status(problem)
            host = str(tournament.get("host_club") or "")
            if (
                not tournament.get("manual_booking_reason")
                and not tournament.get("requires_host_confirmation")
                and tournament.get("start_time")
                and status
                and host
                and not _is_operator_confirmed(approvals_index.get(str(tournament.get("id") or "")))
                and not _calendar_verified(host, status)
            ):
                tournament["manual_booking_reason"] = (
                    f"Kalender utilgjengelig for {host} — istid må bookes/verifiseres manuelt."
                )

        verdict = classify_tournament(
            tournament,
            problem,
            approvals=approvals_index,
            busy_intervals=busy,
            ice_time_for_age_group=ice_time,
        )
        if verdict["state"] == UNPLACED:
            obligation = _obligation_from_tournament(tournament, verdict, problem, ice_time)
            merged = _reuse_or_create_obligation(obligations, obligation, used_obligations)
            unplaced.append(
                {
                    "tournament_id": verdict["tournament_id"],
                    "_obligation": merged,
                    "age_group": verdict["age_group"],
                    "date": verdict["date"],
                    "host_club": verdict["host_club"],
                    "reason": verdict["reason"],
                }
            )
            removed_ids.add(verdict["tournament_id"])
            continue
        if verdict["state"] == PROVISIONAL:
            provisional.append(
                {
                    "tournament_id": verdict["tournament_id"],
                    "age_group": verdict["age_group"],
                    "date": verdict["date"],
                    "reason": verdict["reason"],
                }
            )
        kept.append(tournament)

    if unplaced:
        _assign_finding_ids(obligations)
        for entry in unplaced:
            obligation = entry.pop("_obligation", None)
            if isinstance(obligation, Mapping):
                entry["finding_id"] = str(obligation.get("id") or "")
        plan["tournaments"] = kept
        plan["unresolved_tournament_placements"] = obligations
        # Drop arena-conflict records whose tournament is now owned by a
        # placement obligation; keep the rest untouched.
        conflict_records = plan.get("manual_arena_conflict_placements")
        if isinstance(conflict_records, list):
            plan["manual_arena_conflict_placements"] = [
                entry
                for entry in conflict_records
                if not (isinstance(entry, Mapping) and str(entry.get("tournament_id")) in removed_ids)
            ]
        # A demoted tournament's placeholder start time is not a booking;
        # ensure the obligation is reflected in the plan-level external
        # conflict projection on the next reconcile.
        removed = sorted(removed_ids)
    else:
        removed = []

    return {
        "changed": bool(unplaced),
        "placed_count": len(kept) - len(provisional),
        "provisional": provisional,
        "unplaced": unplaced,
        "removed_tournament_ids": removed,
        "obligation_count": len(obligations),
    }


def _calendar_verified(host: str, status: Mapping[str, str]) -> bool:
    constituents = [part.strip() for part in str(host).split("/") if part.strip()] or [host]
    return any(status.get(part) == "known" for part in constituents)


def demote_tournament_to_unplaced(
    plan: dict[str, Any],
    tournament_id: str,
    *,
    reason: str,
    problem: Optional[Mapping[str, Any]] = None,
    ice_time_for_age_group: Optional[Mapping[str, int]] = None,
    evidence: Optional[Mapping[str, Any]] = None,
) -> Optional[dict[str, Any]]:
    """Move one tournament out of ``tournaments`` into an obligation.

    Shared by the arena-conflict decision and any repair that proves a
    placement cannot be kept. Returns the recorded obligation, or ``None``
    when the tournament does not exist.
    """
    tournaments = plan.get("tournaments") or []
    target = next(
        (t for t in tournaments if isinstance(t, dict) and str(t.get("id")) == str(tournament_id)),
        None,
    )
    if target is None:
        return None
    ice_time = ice_time_for_age_group
    if ice_time is None:
        ice_time = (problem or {}).get("ice_time_minutes") or (problem or {}).get("round_length_minutes") or {}
    verdict: dict[str, Any] = {
        "state": UNPLACED,
        "reason": reason,
        "tournament_id": str(tournament_id),
        "age_group": str(target.get("age_group") or ""),
        "date": str(target.get("date") or ""),
        "host_club": str(target.get("host_club") or ""),
    }
    if evidence:
        verdict["evidence"] = dict(evidence)
    obligation = _obligation_from_tournament(target, verdict, problem, ice_time)
    obligations = [
        dict(entry)
        for entry in (plan.get("unresolved_tournament_placements") or [])
        if isinstance(entry, Mapping)
    ]
    merged = _reuse_or_create_obligation(obligations, obligation, set())
    _assign_finding_ids(obligations)
    plan["tournaments"] = [
        t for t in tournaments if str(t.get("id")) != str(tournament_id)
    ]
    plan["unresolved_tournament_placements"] = obligations
    records = plan.get("manual_arena_conflict_placements")
    if isinstance(records, list):
        plan["manual_arena_conflict_placements"] = [
            entry
            for entry in records
            if not (isinstance(entry, Mapping) and str(entry.get("tournament_id")) == str(tournament_id))
        ]
    return merged


__all__ = [
    "PLACED",
    "PROVISIONAL",
    "UNPLACED",
    "REASON_ARENA_CONFLICT",
    "REASON_CALENDAR_UNAVAILABLE",
    "REASON_EXHAUSTED_SEARCH",
    "REASON_FIXED_EXTERNAL_CONFLICT",
    "REASON_HOST_CONFIRMATION_REQUIRED",
    "REASON_NO_CONCRETE_SLOT",
    "classify_tournament",
    "demote_tournament_to_unplaced",
    "normalize_unplaced_placements",
    "placement_conflict_with",
    "placement_interval",
]
