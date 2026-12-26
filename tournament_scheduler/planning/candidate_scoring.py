"""Measure the quality of a candidate. Nothing here decides if it is valid."""

from __future__ import annotations

from datetime import date
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence

from tournament_scheduler.planning.candidate_facts import season_split
from tournament_scheduler.planning.candidate_identity import (
    TeamIdentity,
    _display_label,
    _duplicate_labels,
    _parse_date,
    _team_identity,
)
from tournament_scheduler.planning.candidate_participation_checks import evaluate_candidate_participation
from tournament_scheduler.planning.contract_distribution import (
    home_representation as _home_representation,
    hosting_fairness as _hosting_fairness,
    month_and_half_distribution as _month_and_half_distribution,
)
from tournament_scheduler.planning.opponent_scoring import opponent_diversity
from tournament_scheduler.shape.guest_slots import is_guest_team as _is_guest_team


def score_candidate(
    candidate: Mapping[str, Any],
    gap_thresholds: Iterable[int] = (7, 14),
    *,
    problem: Optional[Mapping[str, Any]] = None,
) -> Dict[str, Any]:
    """Compute deterministic quality metrics for *candidate*.

    Self-contained: needs no ``planning_problem`` and no LLM. Metrics are
    grouped to cover participation, opponent
    diversity (inter-club vs. same-club kept separate), turnaround
    spacing, and hosting fairness.

    *problem* is optional -- when given, ``hosting`` also
    reports a club x age-group coverage matrix (every registered club x
    age-group pair, hosted count, and whether it is an unresolved
    obligation). Without it, only the pre-existing club-level
    ``counts_by_host``/``spread`` are returned, since the full registered
    roster (including clubs with zero hosted tournaments) isn't derivable
    from the candidate's tournaments alone.
    """
    tournaments = sorted(
        (t for t in candidate.get("tournaments", []) if not t.get("cancelled")),
        key=lambda t: _parse_date(t.get("date")) or date.min,
    )
    duplicate_labels = _duplicate_labels(tournaments)
    participations = _count_participations(tournaments)
    counts = list(participations.values())
    # When the planning problem carries configured targets, also expose the
    # canonical bounded-relaxation evidence (season/half deviation, avoidability)
    # so participation is a first-class comparison dimension rather than a
    # single spread scalar a lower-priority objective can outvote.
    participation_metrics: Dict[str, Any] = {"spread": (max(counts) - min(counts)) if counts else 0}
    if problem is not None:
        participation_metrics.update(evaluate_candidate_participation(candidate, problem).metrics)

    dates_by_identity = {identity: _tournament_dates(tournaments, identity) for identity in participations}
    split_date = season_split(problem, tournaments)
    host_counts, hosting_spread, hosting_coverage = _hosting_fairness(tournaments, problem)
    month_counts, half_counts, half_deviation_pct = _month_and_half_distribution(
        tournaments, split_date, _parse_date
    )
    return {
        "participation": {
            "counts_by_team": {
                _display_label(identity, duplicate_labels): count
                for identity, count in participations.items()
            },
            **participation_metrics,
        },
        "opponent_diversity": opponent_diversity(tournaments),
        "temporal": _temporal_coverage(dates_by_identity, problem, split_date, duplicate_labels),
        "turnaround": _turnaround(dates_by_identity, list(gap_thresholds)),
        "hosting": {
            "counts_by_host": host_counts,
            "spread": hosting_spread,
            **hosting_coverage,
        },
        # Hosting coverage/balance says nothing about *which* sibling team shows up
        # when a multi-team club hosts its own tournament. This is the shared
        # accounting the objective model and the repair provider both consume.
        "home_representation": _home_representation(tournaments, problem),
        "month_distribution": month_counts,
        "half_distribution": half_counts,
        "half_deviation_pct": half_deviation_pct,
    }


def _count_participations(tournaments: Sequence[Mapping[str, Any]]) -> Dict[TeamIdentity, int]:
    participations: Dict[TeamIdentity, int] = {}
    for t in tournaments:
        for team in t.get("teams", []):
            if team.get("label") and not _is_guest_team(team):
                identity = _team_identity(team)
                participations[identity] = participations.get(identity, 0) + 1
    return participations


def _tournament_dates(tournaments: Sequence[Mapping[str, Any]], identity: TeamIdentity) -> List[date]:
    return sorted(
        parsed
        for t in tournaments
        if any(_team_identity(team) == identity for team in t.get("teams", []))
        and (parsed := _parse_date(t.get("date"))) is not None
    )


def _turnaround(dates_by_identity: Mapping[TeamIdentity, List[date]], gap_thresholds: List[int]) -> Dict[str, Any]:
    gaps_under: Dict[int, int] = {threshold: 0 for threshold in gap_thresholds}
    min_turnaround: Optional[int] = None
    for dates in dates_by_identity.values():
        for prev, nxt in zip(dates, dates[1:]):
            gap = (nxt - prev).days
            if min_turnaround is None or gap < min_turnaround:
                min_turnaround = gap
            for threshold in gap_thresholds:
                if gap < threshold:
                    gaps_under[threshold] += 1
    return {"min_turnaround_days": min_turnaround, "gaps_under_days": gaps_under}


def _temporal_coverage(
    dates_by_identity: Mapping[TeamIdentity, List[date]],
    problem: Optional[Mapping[str, Any]],
    split_date: Optional[date],
    duplicate_labels: "set[str]",
) -> Dict[str, Any]:
    # Consolidates the old finish-only / intra-season-only gap checks: a
    # team whose tournaments cluster into a short early window shows up here
    # via a large finish gap even when every existing tournament is well
    # spaced from its neighbours. Only computed when *problem* carries real
    # season boundaries (like hosting_coverage above) -- without them, the
    # only boundary available would be the candidate's own min/max date,
    # which is circular (every candidate trivially has zero gap to its own
    # first/last tournament) and would make this metric noise rather than
    # signal for problem-less scoring/comparison callers.
    from tournament_scheduler.participation.temporal_coverage import DEFAULT_TEMPORAL_COVERAGE_THRESHOLD_DAYS, season_temporal_coverage, temporal_offenders

    season_start = _parse_date(problem.get("start_date")) if problem else None
    season_end = _parse_date(problem.get("end_date")) if problem else None
    temporal_offenders_list: List[Dict[str, Any]] = []
    temporal_max_gap_days = 0
    if season_start is not None and season_end is not None:
        team_meta = {identity: (identity[0], identity[2]) for identity in dates_by_identity}
        coverages = season_temporal_coverage(
            season_start,
            season_end,
            dict(dates_by_identity),
            team_meta,
            participation_targets_by_age_group=(problem or {}).get("participation_targets_by_age_group"),
            split_date=split_date,
        )
        temporal_max_gap_days = max((c.max_gap_days for c in coverages), default=0)
        temporal_offenders_list = [
            {
                "team": _display_label(coverage.team_key, duplicate_labels),
                "age_group": coverage.age_group,
                "lead_gap_days": coverage.lead_gap_days,
                "finish_gap_days": coverage.finish_gap_days,
                "max_intra_gap_days": coverage.max_intra_gap_days,
                "max_gap_days": coverage.max_gap_days,
            }
            for coverage in temporal_offenders(coverages, DEFAULT_TEMPORAL_COVERAGE_THRESHOLD_DAYS)
        ]
    return {
        "max_gap_days": temporal_max_gap_days,
        "offenders_count": len(temporal_offenders_list),
        "offenders": temporal_offenders_list,
    }
