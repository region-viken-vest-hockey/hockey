"""Per-age-group metrics and bounds for participant-only optimization.

A weighted sum can buy opponent diversity by spending turnaround spacing or
same-club clustering the caller never asked to give up. Here each age group's
current assignment is a hard baseline instead: a move only counts when no
protected metric gets worse than it.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from itertools import combinations
from typing import Dict, List, Optional

from tournament_scheduler.stage3.search_counts import (
    club_supply_by_age,
    count_squad_pairs,
    exposure_excess,
    subject_club_exposure,
)
from tournament_scheduler.stage3.search_slots import SearchSlot, TeamIdentity


@dataclass(frozen=True)
class GroupMetrics:
    """The subset of :func:`tournament_scheduler.planning.contract.score_candidate`
    metrics that are meaningful *within one age group* and relevant to
    participant (team-swap-only) optimization."""

    pairs_meeting_3_plus: int
    max_pair_repeat: int
    concentrated_exposure_pairs: int
    max_subject_club_excess: float
    same_club_pairing_count: int
    max_same_club_teams_per_tournament: int
    gaps_under_7: int
    gaps_under_14: int
    hosting_spread: int
    unique_pairs: int
    unique_subject_club_pairs: int
    pairwise_novelty: float
    inter_club_diversity: float
    min_turnaround_days: Optional[int]


def group_metrics(slots: List[SearchSlot]) -> GroupMetrics:
    """Compute :class:`GroupMetrics` for one age group's slots.

    Mirrors ``score_candidate``'s definitions exactly (see
    ``planning.contract.score_candidate``), computed directly from slot
    state rather than regenerated games — round-robin generation makes each
    team pair within a tournament play exactly one game, so pair
    co-occurrence counts here are equivalent to that function's per-game
    counts without needing to materialize games on every search step.
    """
    pair_counts = count_squad_pairs(slots)
    total_pairings = sum(pair_counts.values())
    unique_pairs = len(pair_counts)
    pairwise_novelty = (unique_pairs / total_pairings) if total_pairings else 0.0
    pairs_meeting_3_plus = sum(1 for count in pair_counts.values() if count >= 3)
    max_pair_repeat = max(pair_counts.values()) if pair_counts else 0
    same_club_pairing_count = sum(1 for (a, b) in pair_counts if a[0] == b[0])
    inter_club_pairs = sum(1 for (a, b) in pair_counts if a[0] != b[0])

    # Per-subject club exposure is the primary opponent identity; the
    # exact-pair fields above remain for diagnostics only.
    exposure = subject_club_exposure(slots)
    squads_by_club_age, total_by_age = club_supply_by_age(slots)
    tournament_counts: Dict[TeamIdentity, int] = {}
    for slot in slots:
        for identity in slot.team_ids:
            tournament_counts[identity] = tournament_counts.get(identity, 0) + 1
    unique_subject_club_pairs = len(exposure)
    exposure_excesses: List[float] = []
    for (subject, club), count in exposure.items():
        age_group = subject[2]
        club_squads = len(squads_by_club_age.get((club, age_group), set()))
        excess = exposure_excess(
            count,
            tournament_counts.get(subject, 0),
            club_squads,
            total_by_age.get(age_group, 0),
        )
        if excess > 0:
            exposure_excesses.append(excess)
    concentrated_exposure_pairs = sum(1 for excess in exposure_excesses if excess >= 1.0)
    max_subject_club_excess = max(exposure_excesses, default=0.0)

    # The universe of *possible* inter-club opponents is every cross-club
    # pair among all teams that appear anywhere in this age group's slots —
    # not just pairs that happened to share a tournament — matching
    # `score_candidate`'s `inter_club_diversity` denominator exactly.
    all_team_ids = sorted({identity for slot in slots for identity in slot.team_ids})
    inter_club_universe = sum(1 for a, b in combinations(all_team_ids, 2) if a[0] != b[0])
    inter_club_diversity = (inter_club_pairs / inter_club_universe) if inter_club_universe else 0.0

    max_same_club_teams_per_tournament = 0
    for slot in slots:
        club_counts: Dict[str, int] = {}
        for identity in slot.team_ids:
            club_counts[identity[0]] = club_counts.get(identity[0], 0) + 1
        if club_counts:
            max_same_club_teams_per_tournament = max(
                max_same_club_teams_per_tournament, max(club_counts.values())
            )

    dates_by_team: Dict[TeamIdentity, List[date]] = {}
    for slot in slots:
        for identity in slot.team_ids:
            dates_by_team.setdefault(identity, []).append(slot.date)
    gaps_under_7 = 0
    gaps_under_14 = 0
    min_turnaround_days: Optional[int] = None
    for dates in dates_by_team.values():
        ordered = sorted(dates)
        for prev, nxt in zip(ordered, ordered[1:]):
            gap = (nxt - prev).days
            if min_turnaround_days is None or gap < min_turnaround_days:
                min_turnaround_days = gap
            if gap < 7:
                gaps_under_7 += 1
            if gap < 14:
                gaps_under_14 += 1

    host_counts: Dict[str, int] = {}
    for slot in slots:
        host = slot.host_club or slot.arena
        if host:
            host_counts[host] = host_counts.get(host, 0) + 1
    hosting_spread = (max(host_counts.values()) - min(host_counts.values())) if host_counts else 0

    return GroupMetrics(
        pairs_meeting_3_plus=pairs_meeting_3_plus,
        max_pair_repeat=max_pair_repeat,
        concentrated_exposure_pairs=concentrated_exposure_pairs,
        max_subject_club_excess=max_subject_club_excess,
        same_club_pairing_count=same_club_pairing_count,
        max_same_club_teams_per_tournament=max_same_club_teams_per_tournament,
        gaps_under_7=gaps_under_7,
        gaps_under_14=gaps_under_14,
        hosting_spread=hosting_spread,
        unique_pairs=unique_pairs,
        unique_subject_club_pairs=unique_subject_club_pairs,
        pairwise_novelty=pairwise_novelty,
        inter_club_diversity=inter_club_diversity,
        min_turnaround_days=min_turnaround_days,
    )


def within_bounds(current: GroupMetrics, baseline: GroupMetrics) -> bool:
    """True if *current* weakly Pareto-dominates *baseline* on every metric
    :mod:`tournament_scheduler.stage3.ab` treats as protected for A/B
    promotion — not just the explicitly-named subset. A move that
    trades e.g. unique-pair diversity for fewer 3+ repeats is a real
    lexicographic tradeoff the *scorer* would flag as `regressed`, so it is
    rejected here too, not merely penalized.
    """
    if baseline.min_turnaround_days is None:
        turnaround_ok = True
    elif current.min_turnaround_days is None:
        turnaround_ok = False
    else:
        turnaround_ok = current.min_turnaround_days >= baseline.min_turnaround_days
    return (
        current.same_club_pairing_count <= baseline.same_club_pairing_count
        and current.max_same_club_teams_per_tournament <= baseline.max_same_club_teams_per_tournament
        and current.gaps_under_7 <= baseline.gaps_under_7
        and current.gaps_under_14 <= baseline.gaps_under_14
        and current.hosting_spread <= baseline.hosting_spread
        and current.concentrated_exposure_pairs <= baseline.concentrated_exposure_pairs
        and current.max_subject_club_excess <= baseline.max_subject_club_excess + 1e-9
        and current.unique_subject_club_pairs >= baseline.unique_subject_club_pairs
        and current.inter_club_diversity >= baseline.inter_club_diversity - 1e-9
        and turnaround_ok
    )


def lexicographic_score(m: GroupMetrics) -> float:
    """A single float approximating the lexicographic order for annealing.

    Primary: fewer subject x opposing-club exposures beyond the squad-supply
    expectation, then a lower worst per-subject excess. Secondary tie-breaker:
    more distinct subject x club pairs. The exact squad-pair metrics stay as
    diagnostics and never steer this search, so a label-only change is not
    treated as a new repeated opponent. The gaps between successive constant
    magnitudes assume group sizes small enough (a season age group, not the
    whole league) that a secondary-metric delta can never outweigh a one-unit
    primary-metric step; :func:`strictly_better` (exact lexicographic
    comparison, no constants) is the actual promotion gate — this score only
    steers the search.
    """
    return (
        m.concentrated_exposure_pairs * 1_000_000.0
        + m.max_subject_club_excess * 1_000.0
        - m.unique_subject_club_pairs * 1.0
    )


def strictly_better(new: GroupMetrics, baseline: GroupMetrics) -> bool:
    """True if *new* weakly dominates *baseline* (see :func:`within_bounds`)
    AND is a genuine improvement on at least the lexicographic primary
    metrics (concentrated subject-club exposures, then the worst per-subject
    excess) — or, failing that, on the distinct subject-club-pair tie-breaker.
    A candidate that only matches the baseline everywhere is not "improved";
    callers should retain the baseline in that case.
    """
    if not within_bounds(new, baseline):
        return False
    if new.concentrated_exposure_pairs != baseline.concentrated_exposure_pairs:
        return new.concentrated_exposure_pairs < baseline.concentrated_exposure_pairs
    if abs(new.max_subject_club_excess - baseline.max_subject_club_excess) > 1e-9:
        return new.max_subject_club_excess < baseline.max_subject_club_excess
    return new.unique_subject_club_pairs > baseline.unique_subject_club_pairs
