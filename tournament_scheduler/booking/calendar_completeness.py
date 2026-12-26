"""Calendar -> plan dispositions, projected from the booking assessment.

The booking assessment already compares every same-host event with every active
tournament. This module reads its candidate evidence in the reverse direction and
adds event ownership: one event belongs to one tournament, and one tournament is
accounted for by one event. It holds no matching rule of its own and never
confirms, creates, moves or cancels anything.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from typing import Any, Iterable, Mapping

from tournament_scheduler.booking.assessment_candidates import (
    RELATION_SAME_DATE_OVERLAP,
    _assessment_age_tokens,
    _near_exact_interval,
    assessment_candidate,
)
from tournament_scheduler.booking.calendar_event_ownership import AcceptedOwnership
from tournament_scheduler.booking.ice_resources import COVERAGE_DISJOINT, COVERAGE_PARTIAL
from tournament_scheduler.booking.source_coverage import parse_assessment_date
from tournament_scheduler.booking.tournament_event_signals import (
    PLAUSIBLE,
    REASON_NO_SIGNAL,
    UNIDENTIFIED,
    EventRelevance,
    event_relevance,
)

MATCHED = "matched_to_plan"
AMBIGUOUS = "ambiguous"
UNMATCHED = "unmatched_calendar_event"
NOT_RVV = "not_rvv_tournament"
NOT_CHECKABLE = "not_checkable"
DISPOSITIONS = (MATCHED, AMBIGUOUS, UNMATCHED, NOT_RVV, NOT_CHECKABLE)

_AGE_EVIDENCE = "event_title_age_group_matches"
_INTERVAL_EVIDENCE = frozenset(
    {"event_covers_canonical_interval", "event_interval_within_tolerance_of_canonical"}
)

# An unlabelled booking repeated in the same weekly slot is standing ice use.
_STANDING_BOOKING_DATES = 4

Claim = tuple[str, Mapping[str, Any]]
Decision = dict[str, Any]


def _names_age_group(candidate: Mapping[str, Any]) -> bool:
    return _AGE_EVIDENCE in candidate["evidence"]


def _names_age_group_in_slot(candidate: Mapping[str, Any]) -> bool:
    return _names_age_group(candidate) and bool(_INTERVAL_EVIDENCE & set(candidate["evidence"]))


def _claims_slot(candidate: Mapping[str, Any]) -> bool:
    """Same-date overlap without contradicting age, arena or ice-resource evidence."""

    return bool(
        candidate["relation"] == RELATION_SAME_DATE_OVERLAP
        and not candidate["age_group_conflict"]
        and not candidate["arena_mismatch"]
        and candidate["resource_coverage"] not in {COVERAGE_PARTIAL, COVERAGE_DISJOINT}
        and (_names_age_group(candidate) or _INTERVAL_EVIDENCE & set(candidate["evidence"]))
    )


def _decision(disposition: str, reason: str, tournament_ids: Iterable[str] = (), **extra: Any) -> Decision:
    return {"disposition": disposition, "reason": reason, "tournament_ids": sorted(set(tournament_ids)), **extra}


def _multiple_tournaments_supported(title: str, claims: list[Claim], ages: Mapping[str, str]) -> bool:
    """A group booking counts only when the title names each covered age group once."""

    claimed = [ages[tournament_id].upper() for tournament_id, _ in claims]
    return (
        len(set(claimed)) == len(claimed)
        and set(claimed) == _assessment_age_tokens(title)
        and all(candidate["covers_current_interval"] for _, candidate in claims)
    )


def _slot_decision(
    title: str, claims: list[Claim], ownership: AcceptedOwnership, ages: Mapping[str, str], edited: set[str]
) -> Decision | None:
    ids = [tournament_id for tournament_id, _ in claims]
    if not claims or (edited and set(ids) != edited):
        return None
    if edited:
        return _decision(MATCHED, "accepted_event_edited_in_calendar", ids)
    if len(claims) > 1:
        if _multiple_tournaments_supported(title, claims, ages) and not set(ids) & ownership.owned:
            return _decision(MATCHED, "group_booking_names_each_tournament", ids)
        return _decision(AMBIGUOUS, "multiple_plan_tournaments_share_the_slot", ids)
    if ids[0] in ownership.missing_event:
        return _decision(AMBIGUOUS, "accepted_event_identity_missing_from_calendar", ids)
    if ids[0] in ownership.owned:
        return _decision(AMBIGUOUS, "tournament_already_owned_by_another_event", ids)
    return _decision(MATCHED, "same_slot_identity", ids)


def _contest_duplicate_claims(decisions: dict[str, Decision]) -> None:
    """Two tournament events for one plan tournament: neither is guessed to own it."""

    claimants: dict[str, list[str]] = defaultdict(list)
    for fingerprint, decision in decisions.items():
        if decision["disposition"] == MATCHED:
            for tournament_id in decision["tournament_ids"]:
                claimants[tournament_id].append(fingerprint)
    for fingerprints in claimants.values():
        if len(fingerprints) > 1:
            for fingerprint in fingerprints:
                ids = decisions[fingerprint]["tournament_ids"]
                decisions[fingerprint] = _decision(AMBIGUOUS, "multiple_events_claim_the_same_tournament", ids)


def _association_decision(
    fingerprint: str, title: str, ownership: AcceptedOwnership, ages: Mapping[str, str], cancelled_ids: set[str]
) -> Decision | None:
    linked = ownership.active.get(fingerprint, set())
    current = linked - cancelled_ids
    if len(current) > 1:
        named = _assessment_age_tokens(title)
        claimed = [ages.get(tournament_id, "").upper() for tournament_id in current]
        if named and set(claimed) == named and len(set(claimed)) == len(claimed):
            return _decision(MATCHED, "accepted_group_booking_association", current)
        return _decision(AMBIGUOUS, "event_has_multiple_accepted_owners", current)
    owner = ownership.valid.get(fingerprint)
    if owner is None:
        return None
    if owner in ownership.contested_tournaments:
        return _decision(AMBIGUOUS, "multiple_events_claim_the_same_tournament", [owner])
    return _decision(MATCHED, "accepted_calendar_association", [owner])


def completeness_decisions(
    *,
    assessment: Mapping[str, Any],
    events: Mapping[str, Mapping[str, Any]],
    problem: Mapping[str, Any],
    plan: Mapping[str, Any],
    decisions: Mapping[str, Any],
    date_window_days: int,
) -> dict[str, Decision]:
    """Return exactly one disposition per event fingerprint in *events*."""

    tournaments = [row for row in plan.get("tournaments") or [] if isinstance(row, Mapping)]
    ages = {str(row.get("id") or ""): str(row.get("age_group") or "") for row in tournaments}
    by_id = {str(row.get("id") or ""): row for row in tournaments}
    cancelled = [row for row in tournaments if row.get("cancelled")]
    cancelled_ids = {str(row.get("id") or "") for row in cancelled}
    ownership = AcceptedOwnership(events=events, problem=problem, plan=plan, decisions=decisions, cancelled_ids=cancelled_ids)
    candidates: dict[str, list[Claim]] = defaultdict(list)
    for row in assessment["tournaments"]:
        for candidate in row["candidates"]:
            candidates[candidate["event_fingerprint"]].append((row["tournament_id"], candidate))

    ice_time = problem.get("ice_time_minutes") or {}
    usable = {club for club, source in assessment["sources"].items() if source["event_evidence_usable"]}
    result: dict[str, Decision] = {}
    relevance: dict[str, EventRelevance] = {}
    claims: dict[str, list[Claim]] = {}
    for fingerprint, event in events.items():
        title = str(event.get("calendar_event") or event.get("title") or "")
        relevance[fingerprint] = event_relevance(event, ice_time_minutes=ice_time)
        claims[fingerprint] = [item for item in candidates[fingerprint] if _claims_slot(item[1])]
        accepted = _association_decision(fingerprint, title, ownership, ages, cancelled_ids)
        if accepted is not None:
            result[fingerprint] = accepted
        elif str(event.get("club") or "") not in usable:
            result[fingerprint] = _decision(NOT_CHECKABLE, "source_events_not_usable_as_evidence")

    # Only tournament-like titles, or titles naming the tournament's own age
    # group in its slot, may own a tournament.
    slot_matches: dict[str, Decision] = {}
    for fingerprint, event in events.items():
        if fingerprint in result:
            continue
        own_slot = any(_names_age_group_in_slot(candidate) for _, candidate in claims[fingerprint])
        if relevance[fingerprint].verdict == PLAUSIBLE or own_slot:
            title = str(event.get("calendar_event") or event.get("title") or "")
            decision = _slot_decision(title, claims[fingerprint], ownership, ages, ownership.edited[fingerprint] - cancelled_ids)
            if decision is not None:
                slot_matches[fingerprint] = decision
    _contest_duplicate_claims(slot_matches)
    result.update(slot_matches)

    weekly_slots = Counter(_weekly_slot(event) for event in events.values())
    owned = {tid for item in result.values() if item["disposition"] == MATCHED for tid in item["tournament_ids"]}
    for fingerprint, event in events.items():
        if fingerprint not in result:
            result[fingerprint] = _unowned_decision(
                relevance=relevance[fingerprint],
                same_slot=[
                    tournament_id
                    for tournament_id, _ in claims[fingerprint]
                    if _near_exact_interval(by_id[tournament_id], event, problem)
                ],
                standing=weekly_slots[_weekly_slot(event)] >= _STANDING_BOOKING_DATES,
                candidates=candidates[fingerprint],
                owned=owned,
                cancelled_matches=[
                    str(row.get("id") or "")
                    for row in cancelled
                    if _cancelled_slot_match(
                        row,
                        event,
                        problem=problem,
                        date_window_days=date_window_days,
                        plausible=relevance[fingerprint].verdict == PLAUSIBLE,
                    )
                    or str(row.get("id") or "") in ownership.active.get(fingerprint, set()) | ownership.edited[fingerprint]
                ],
                stale_owners=ownership.active.get(fingerprint, set()) - cancelled_ids,
                edited=ownership.edited[fingerprint] - cancelled_ids,
                plan_ids=set(by_id),
                date_window_days=date_window_days,
            )
    return {
        fingerprint: {**decision, "signal": relevance[fingerprint].reason} for fingerprint, decision in result.items()
    }


def _weekly_slot(event: Mapping[str, Any]) -> tuple[Any, ...]:
    day = parse_assessment_date(event.get("date"))
    title = str(event.get("calendar_event") or event.get("title") or "")
    return (event.get("club"), title, day.weekday() if day else None, event.get("start"), event.get("end"))


def _cancelled_slot_match(
    tournament: Mapping[str, Any],
    event: Mapping[str, Any],
    *,
    problem: Mapping[str, Any],
    date_window_days: int,
    plausible: bool,
) -> bool:
    if tournament.get("date") != event.get("date"):
        return False
    candidate = assessment_candidate(tournament, event, problem=problem, date_window_days=date_window_days)
    if candidate is None or not _claims_slot(candidate):
        return False
    # A tournament-like event may have shifted; any other title must name the
    # cancelled tournament's age group in its own interval.
    return plausible or _names_age_group_in_slot(candidate)


def _unowned_decision(
    *,
    relevance: EventRelevance,
    same_slot: list[str],
    standing: bool,
    candidates: list[Claim],
    owned: set[str],
    cancelled_matches: list[str],
    stale_owners: set[str],
    edited: set[str],
    plan_ids: set[str],
    date_window_days: int,
) -> Decision:
    if edited & plan_ids - owned:
        return _decision(AMBIGUOUS, "accepted_event_changed_in_calendar", edited & plan_ids)
    if stale_owners & plan_ids:
        return _decision(AMBIGUOUS, "accepted_association_no_longer_valid", stale_owners & plan_ids)
    if stale_owners or edited - plan_ids:
        return _decision(UNMATCHED, "accepted_tournament_missing_from_plan")
    if cancelled_matches:
        return _decision(
            UNMATCHED, "corresponds_only_to_cancelled_tournament", cancelled_tournament_ids=sorted(cancelled_matches)
        )
    if relevance.verdict == PLAUSIBLE:
        shifted = [
            tournament_id
            for tournament_id, candidate in candidates
            if tournament_id not in owned
            and _names_age_group(candidate)
            and not candidate["arena_mismatch"]
            and abs(candidate["date_delta_days"]) <= date_window_days
        ]
        if shifted:
            return _decision(AMBIGUOUS, "possible_changed_slot_of_plan_tournament", shifted)
        return _decision(UNMATCHED, "no_plan_tournament_accounts_for_event")

    # A title without tournament identity that fills a tournament's exact slot is
    # part of that booking when the tournament is accounted for, and otherwise an
    # unresolved occupant of its slot.
    if relevance.verdict == UNIDENTIFIED or relevance.reason == REASON_NO_SIGNAL:
        if same_slot and set(same_slot) <= owned:
            return _decision(MATCHED, "co_booked_with_matched_tournament", same_slot)
        if same_slot:
            return _decision(AMBIGUOUS, "fills_plan_slot_without_tournament_identity", same_slot)
    if relevance.verdict == UNIDENTIFIED:
        if standing:
            return _decision(NOT_RVV, "standing_unlabelled_weekly_booking")
        return _decision(NOT_CHECKABLE, relevance.reason)
    return _decision(NOT_RVV, relevance.reason)
