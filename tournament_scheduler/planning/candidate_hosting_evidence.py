"""Which clubs still owe a home tournament, and what could settle it."""

from __future__ import annotations

from functools import cache
from typing import Any, Dict, List, Mapping, Sequence

from tournament_scheduler.booking.assessment_sources import source_claim
from tournament_scheduler.booking.calendar_date_support import COVERED, date_support
from tournament_scheduler.participation.withdrawals import eligible_hosting_teams as _eligible_hosting_teams
from tournament_scheduler.planning.candidate_identity import _parse_date


def hosting_evidence(problem: Mapping[str, Any], tournaments: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    """The obligations that are not met, and the balance between clubs.

    An open obligation does not make a candidate invalid. The candidate must not give the burden to
    another club without saying so, so the obligation is shown as an item for manual placement.
    """
    from tournament_scheduler.hosting.coverage import (
        hosting_balance_matrix,
        hosting_coverage_matrix,
        material_hosting_balance_imbalances,
    )
    from tournament_scheduler.hosting.cross_age_repair import club_hosting_evidence, unresolved_with_evidence
    from tournament_scheduler.hosting.same_age_repair import same_age_reallocation_candidates

    planned = list(tournaments)
    # A durable age-group withdrawal removes the team from its club's eligible
    # pool, so hosting coverage/balance/targets are derived from that eligible
    # view rather than the raw registered roster; otherwise a retired team keeps
    # a phantom hosting obligation that no canonical operation can clear.
    eligible_hosting_teams = _eligible_hosting_teams(problem)
    coverage_rows = hosting_coverage_matrix(eligible_hosting_teams, planned)
    hosting_balance_rows = hosting_balance_matrix(eligible_hosting_teams, planned)
    hosting_balance_imbalances = material_hosting_balance_imbalances(hosting_balance_rows)
    # Also expose, per unresolved row, whichever of this club's
    # own surplus/duplicate hosting assignments in a *different* age group
    # could plausibly be repurposed -- evidence only, never auto-applied
    # here (this is a pure verifier with no live planner to rebuild a
    # tournament through; see `hosting/cross_age_repair_apply.py` for where
    # SeasonPlanner actually attempts the repair).
    coverage_evidence = club_hosting_evidence(eligible_hosting_teams, planned)
    unresolved_hosting_obligations = unresolved_with_evidence(coverage_rows, coverage_evidence, planned)
    # Also expose, per unresolved row, tournaments in that same
    # age group the club already participates in but does not host -- a
    # cheaper/lower-risk repair than a cross-age reallocation since it needs
    # no participant swap; see `hosting/same_age_repair_apply.py` for where
    # SeasonPlanner actually attempts it.
    for row in unresolved_hosting_obligations:
        row["same_age_reallocation_candidates"] = same_age_reallocation_candidates(
            row["club"], row["age_group"], planned
        )
    return {
        "unresolved_hosting_obligations": unresolved_hosting_obligations,
        "hosting_balance": hosting_balance_rows,
        "hosting_balance_imbalances": hosting_balance_imbalances,
    }


def placements_without_calendar_evidence(
    problem: Mapping[str, Any], tournaments: Sequence[Mapping[str, Any]],
) -> List[Dict[str, str]]:
    """Tournaments whose host's calendar cannot show whether the ice is free that day.

    Either the calendar is not trustworthy, or it was not read completely for that day. The host still
    hosts its share, but a person must confirm the ice. A problem without any calendar status skips
    this instead of calling every host unknown.
    """
    if not problem.get("club_calendar_status"):
        return []
    claim = cache(lambda host: source_claim(problem, host))
    return [
        {
            "tournament_id": t.get("id", "?"),
            "host_club": t["host_club"],
            "age_group": t.get("age_group", ""),
            "date": parsed.isoformat(),
        }
        for t in tournaments
        if (parsed := _parse_date(t.get("date"))) is not None and t.get("host_club")
        and date_support(claim(t["host_club"]), parsed.isoformat())["state"] != COVERED
    ]
