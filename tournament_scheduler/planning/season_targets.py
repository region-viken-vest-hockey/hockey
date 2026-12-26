"""How many tournaments each team should play, per season and per half."""

from __future__ import annotations

import math
from datetime import date
from typing import TYPE_CHECKING, Dict, Optional, Sequence

from tournament_scheduler.models import Team
from tournament_scheduler.planning import half as planning_half

if TYPE_CHECKING:
    from tournament_scheduler.planning.season_planner import SeasonPlanner


def team_target_tournament_count(planner: SeasonPlanner, team: Team, period: Optional[str] = None) -> int:
    # An explicit per-team/global override always wins,
    # regardless of period -- those are season-wide by definition and
    # don't have a before/after-Christmas split to consult. Canonical
    # input.xlsx no longer sets these (Stage 1 rejects them);
    # they remain a lower-level API / test-fixture escape hatch only.
    if team.target_tournament_count is not None:
        return team.target_tournament_count
    if planner.target_tournament_count is not None:
        return planner.target_tournament_count

    # `participation_targets_by_age_group`'s before/after values are the
    # authoritative per-team, per-half participation target for every
    # active age group -- not a weight to split some other season-wide
    # number across halves. Use them directly.
    age_group = team.age_group
    targets = planner.participation_targets_by_age_group.get(age_group)
    if targets and targets.get("before_christmas") is not None and targets.get("after_christmas") is not None:
        # 0 is a legitimate target (e.g. the youngest age group playing
        # no tournaments before the New Year) -- not clamped to 1.
        if period in ("before_christmas", "after_christmas"):
            return int(targets[period])
        return int(targets["before_christmas"]) + int(targets["after_christmas"])

    # Fallback for age groups without a configured target (non-canonical
    # fixtures/tests only -- every active canonical age group is required
    # to have both halves configured, see stage1_helpers.validate_config).
    team_count = max(1, len(planner.roster.by_age_group(age_group)))
    capacity = max(1, planner._max_teams_for(age_group))
    tournament_count = planner._target_tournaments_for_age_group(age_group, period=period) or 1
    return max(1, math.ceil(tournament_count * capacity / team_count))


def team_at_target(planner: SeasonPlanner, team: Team, period: Optional[str] = None) -> bool:
    key = planner._team_key(team)
    # A team that has used up its season-wide participation
    # budget during the (chronologically-first) before-Christmas half
    # must not be excluded from after-Christmas selection too -- that
    # starves the second half of eligible participants even when the
    # date skeleton itself was built with a balanced half split. When a
    # half is known, compare against that half's own count/target
    # instead of the season-wide cumulative ones.
    if period in ("before_christmas", "after_christmas"):
        # An explicit per-team/global target is season-wide
        # by definition (`_team_target_tournament_count` returns it
        # unchanged regardless of period). Comparing a per-half count
        # against that same season-wide number let a team reach the
        # full target independently in *each* half (e.g. 6 before + 6
        # after for a season target of 6). The season-wide cumulative
        # total is always checked first as a hard cap, and only the
        # remaining half comparison uses a deterministic before/after
        # split of that same target so the halves can never sum above
        # it. Age-group-inferred targets (no explicit override) already
        # vary correctly by period via `_target_tournaments_for_age_group`,
        # so they keep using `_team_target_tournament_count(team, period)`
        # directly.
        has_explicit_season_target = (
            team.target_tournament_count is not None or planner.target_tournament_count is not None
        )
        if has_explicit_season_target:
            season_target = planner._team_target_tournament_count(team)
            if planner._tournament_participations.get(key, 0) >= season_target:
                return True
            half_target = planner._team_half_target_tournament_count(team, period)
            participations = planner._tournament_participations_by_half.get(period, {})
            return participations.get(key, 0) >= half_target
        participations = planner._tournament_participations_by_half.get(period, {})
        return participations.get(key, 0) >= planner._team_target_tournament_count(team, period)
    return planner._tournament_participations.get(key, 0) >= planner._team_target_tournament_count(team)


def team_half_target_tournament_count(planner: SeasonPlanner, team: Team, period: str) -> int:
    """Deterministic before/after split of an *explicit* season-wide target.

    Only reached for a team with an explicit per-team or
    global `target_tournament_count` override (see `_team_at_target`) --
    those are season-wide by definition and have no half of their own, so
    this splits that single number into a before/after pair, keeping
    `before_actual + after_actual <= season_target` without hardcoding an
    even 3+3 split. The proportions come from the age group's authoritative
    `participation_targets_by_age_group` before/after values when
    configured (used here purely as a split ratio for the override, not as
    the target itself -- the target itself is `season_target`), falling
    back to an even split when the age group has no configured values.
    """
    key = planner._team_key(team)
    cached = planner._team_half_target_cache.get(key)
    if cached is None:
        season_target = planner._team_target_tournament_count(team)
        age_group = team.age_group
        targets = planner.participation_targets_by_age_group.get(age_group, {})
        before_weight = targets.get("before_christmas") or 0
        after_weight = targets.get("after_christmas") or 0
        total_weight = before_weight + after_weight
        if total_weight <= 0:
            before = season_target // 2
        else:
            before = int(round(season_target * before_weight / total_weight))
        before = max(0, min(season_target, before))
        after = season_target - before
        cached = {"before_christmas": before, "after_christmas": after}
        planner._team_half_target_cache[key] = cached
    return cached[period]


def christmas_split_date(window_start: date, window_end: date) -> Optional[date]:
    return planning_half.christmas_split_date(window_start, window_end)


def has_split_tournament_targets(planner: SeasonPlanner) -> bool:
    return any(
        targets.get("before_christmas") is not None or targets.get("after_christmas") is not None
        for targets in planner.participation_targets_by_age_group.values()
    )


def split_tournament_counts_for_age_groups(
    planner: SeasonPlanner,
    age_groups: Sequence[str],
    free_dates: Sequence[date],
    split_date: date,
) -> tuple[Dict[str, int], Dict[str, int]]:
    """Deterministically derive each half's tournament-volume need.

    Before/after Christmas tournament volume must be
    derived independently per half from `team_count * target_per_team /
    capacity` -- not by splitting one combined season-wide total using
    the before/after values as a ratio. `_target_tournaments_for_age_group`
    already does exactly that per-half derivation (see
    `planning.participant_selection.target_tournaments_for_age_group`), so this
    just calls it once per half instead of computing and re-splitting a
    combined total. `free_dates`/`split_date` are accepted for call-site
    symmetry with the date-schedule builders that call this but are not
    needed for the volume derivation itself.
    """
    before_counts: Dict[str, int] = {}
    after_counts: Dict[str, int] = {}
    for age_group in age_groups:
        before_counts[age_group] = planner._target_tournaments_for_age_group(age_group, period="before_christmas")
        after_counts[age_group] = planner._target_tournaments_for_age_group(age_group, period="after_christmas")

    return before_counts, after_counts
