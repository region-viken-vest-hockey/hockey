"""Publication-readiness projection of a verification result.

Separates structural validity from readiness for public publication. Split out
of :mod:`tournament_scheduler.planning.verification`, which re-exports
:func:`publication_readiness` for existing callers.
"""

from __future__ import annotations

from typing import Any, Mapping

from tournament_scheduler.participation.finished_periods import split_finished
from tournament_scheduler.participation.shortages import (
    club_shortages,
    count_by_avoidability,
    is_settled,
    open_shortages,
)
from tournament_scheduler.participation.targets import INTRA_CLUB_DISTRIBUTION
from tournament_scheduler.placement.planning_leftovers import PUBLISHED_SEASON_KEY
from tournament_scheduler.planning.completion import split_completed

# Dated, tournament-level findings: once their date has passed nobody can act on
# them, so they move from blocking reasons to informational ones. The verifier
# result keeps them untouched; only this action-oriented projection changes.
_DATED_ACTIONABLE_FIELDS = frozenset({"manual_calendar_placements", "manual_external_conflict_placements"})

# How evenly the plan shares out home tournaments and extra participations. That is
# settled when the season is planned: evening it out later would move tournaments the
# clubs have already booked.
PLANNING_QUALITY_CODES = frozenset({"hosting_balance_imbalances", "participation_target_deviation"})


def publication_readiness(result: dict[str, Any], reference_date: str | None = None) -> dict[str, Any]:
    """Separate structural validity from readiness for public publication.

    ``reference_date`` is the canonical export as-of timestamp. Dated manual
    findings before that day are reported as ``completed_*`` informational
    reasons instead of blocking ones.
    """
    violations = list(result.get("violations") or [])
    if violations:
        return {
            "status": "INVALID",
            "publishable": False,
            "reasons": [{"code": "hard_violations", "count": len(violations)}],
        }

    reasons: list[dict[str, Any]] = []
    # An operator waiver never blocks export, but it must remain visible: a
    # plan that only passes because a hard rule was explicitly waived is not
    # the same as one that passes with no exception at all.
    waived = list(result.get("waived_violations") or [])
    if waived:
        reasons.append({"code": "operator_waivers", "count": len(waived)})
    skipped = list(result.get("skipped") or [])
    if skipped:
        reasons.append(
            {"code": "incomplete_verification", "count": len(skipped)}
        )

    completed_reasons: list[dict[str, Any]] = []
    for field, code in (
        ("unresolved_hosting_obligations", "unresolved_hosting"),
        ("hosting_balance_imbalances", "hosting_balance_imbalances"),
        ("manual_calendar_placements", "manual_calendar_placements"),
        ("manual_external_conflict_placements", "external_calendar_conflicts"),
        # A tournament placed in a host-controlled movable
        # interval is a valid candidate, but it displaces an existing event
        # (e.g. open ice) and therefore requires explicit host confirmation
        # before the placement can be treated as locked/booked.
        ("movable_allocations_used", "movable_host_confirmation_required"),
        ("stale_approvals", "stale_approvals"),
        ("orphaned_approvals", "orphaned_approvals"),
    ):
        entries = list(result.get(field) or [])
        if field in _DATED_ACTIONABLE_FIELDS:
            entries, completed = split_completed(entries, reference_date)
            if completed:
                completed_reasons.append({"code": f"completed_{code}", "count": len(completed)})
        count = len(entries)
        if count:
            reasons.append({"code": code, "count": count})

    # Participation findings are split by the canonical club-pool
    # classification: only a genuine club/player-pool (or single-team) deficit
    # blocks as `participation_shortfalls`. A pure intra-club label imbalance
    # (an aggregate-complete pool split 5+3) stays visible as informational
    # evidence but is not counted as an equivalent missing participation
    # opportunity. Neither does a shortage that no available tournament can cover, or
    # one an operator accepted. An exhausted search is not proof, so it still blocks.
    # One club, age group and period is one shortage, however many teams report it.
    participation_entries = [
        item for item in (result.get("manual_participation_placements") or []) if isinstance(item, dict)
    ]
    shortages = club_shortages(participation_entries)
    # Nobody can help a team in a period that is over.
    current_entries, finished_entries = split_finished(participation_entries, reference_date)
    unsettled = open_shortages(club_shortages(current_entries))
    settled = [shortage for shortage in shortages if is_settled(shortage)]
    intra_club_distribution = [
        item for item in participation_entries if not item.get("counts_as_unresolved_shortfall", True)
    ]
    informational_reasons: list[dict[str, Any]] = list(completed_reasons)
    if finished := open_shortages(club_shortages(finished_entries)):
        informational_reasons.append({"code": "completed_participation_shortfalls", "count": len(finished)})
    if unsettled:
        by_avoidability = count_by_avoidability(unsettled)
        reasons.append({"code": "participation_shortfalls", "count": len(unsettled), "by_avoidability": by_avoidability})
    if settled:
        by_avoidability = count_by_avoidability(settled)
        informational_reasons.append(
            {"code": "settled_participation_shortfalls", "count": len(settled), "by_avoidability": by_avoidability}
        )
    if intra_club_distribution:
        informational_reasons.append(
            {"code": "intra_club_participation_distribution", "count": len(intra_club_distribution)}
        )
    booking_warnings = list(result.get("booking_feasibility_warnings") or [])
    if booking_warnings:
        informational_reasons.append(
            {"code": "booking_feasibility_warnings", "count": len(booking_warnings)}
        )

    # Over-target participation is never a hard failure (a target is a strong
    # goal, not a ceiling), but a candidate that exceeds its configured targets
    # still needs explicit review instead of publishing as if it matched them.
    # A multi-team pool's aggregate-complete over/under split is intra-club
    # distribution, not an independent deviation.
    over_target = [
        deviation
        for deviation in (result.get("participation_deviations") or [])
        if deviation.get("direction") == "over_target"
        and deviation.get("club_pool_classification") != INTRA_CLUB_DISTRIBUTION
        and not is_settled(deviation)
    ]
    if over_target:
        reasons.append({"code": "participation_target_deviation", "count": len(over_target)})

    status = "REVIEW_REQUIRED" if reasons else "PUBLISHABLE"
    return {
        "status": status,
        "publishable": status == "PUBLISHABLE",
        "reasons": reasons,
        "informational_reasons": informational_reasons,
    }


def for_season_phase(readiness: dict[str, Any], plan: Mapping[str, Any]) -> dict[str, Any]:
    """Report planning quality as information once the exported season is published.

    Missing tournaments, unconfirmed ice and every other reason still ask for review.
    """
    if not plan.get(PUBLISHED_SEASON_KEY) or readiness.get("status") == "INVALID":
        return readiness
    reasons = list(readiness.get("reasons") or [])
    settled = [reason for reason in reasons if reason.get("code") in PLANNING_QUALITY_CODES]
    if not settled:
        return readiness
    remaining = [reason for reason in reasons if reason not in settled]
    status = "REVIEW_REQUIRED" if remaining else "PUBLISHABLE"
    return {
        **readiness,
        "status": status,
        "publishable": status == "PUBLISHABLE",
        "reasons": remaining,
        "informational_reasons": [*list(readiness.get("informational_reasons") or []), *settled],
    }
