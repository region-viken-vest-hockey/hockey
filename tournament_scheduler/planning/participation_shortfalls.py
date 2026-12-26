"""Teams that missed their participation target, and why."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Dict, List, Optional, Set, Tuple

from tournament_scheduler.models import SeasonPlan
from tournament_scheduler.planning.participant_roster_sizing import club_demand_shares

if TYPE_CHECKING:
    from tournament_scheduler.planning.season_planner import SeasonPlanner


def club_share_explains_shortfall(club_participation_fairness_row: Optional[Dict[str, Any]]) -> bool:
    """Does *row* (one club's `club_participation_fairness` entry
    for a given age group/period) explain an individual team's shortfall as
    a capacity-limited proportional outcome rather than a genuine defect?

    True when the club's realized share of participation slots already
    meets or exceeds its registered-demand share (``actual_share >=
    target_share``) *and* its sibling teams are rotated within a spread of
    at most 1 -- both must hold, since a fair club aggregate can still hide
    one starved sibling team (see the issue's own counter-example). A
    missing row (e.g. a single-team club, or an age group with no split
    targets computed) never explains a shortfall.
    """
    if club_participation_fairness_row is None:
        return False
    return (
        club_participation_fairness_row["actual_share"] >= club_participation_fairness_row["target_share"]
        and club_participation_fairness_row["sibling_spread"] <= 1
    )


def compute_club_participation_fairness(planner: SeasonPlanner, skipped_age_groups_set: Set[str]) -> List[Dict[str, Any]]:
    """Return per (age_group, period, club) proportional fairness evidence.

    Non-blocking evidence -- registered demand share vs
    realized share of participation slots, plus intra-club sibling
    rotation spread -- for the Rules report / LLM auditor to reason
    about whether a residual per-team shortfall reflects a genuine
    planner defect or an acceptable, capacity-limited proportional
    outcome. Uses the full registered roster (`planner.roster`), not the
    exported plan's tournaments, since a zero-participation team would
    otherwise be invisible.
    """
    periods: Tuple[Optional[str], ...] = (
        ("before_christmas", "after_christmas") if planner._has_split_tournament_targets() else (None,)
    )
    rows: List[Dict[str, Any]] = []
    for age_group in sorted({t.age_group for t in planner.roster.teams} - skipped_age_groups_set):
        teams = planner.roster.by_age_group(age_group)
        if not teams:
            continue
        for period in periods:
            shares = club_demand_shares(planner, age_group, period)
            if not shares:
                continue
            counts = (
                planner._tournament_participations_by_half.get(period, {})
                if period
                else planner._tournament_participations
            )
            club_team_counts: Dict[str, List[int]] = {}
            for team in teams:
                club_team_counts.setdefault(team.club, []).append(counts.get(planner._team_key(team), 0))
            total_invites = sum(sum(v) for v in club_team_counts.values())
            for club, per_team_counts in sorted(club_team_counts.items()):
                target_share = shares.get(club, 0.0)
                actual_slots = sum(per_team_counts)
                expected_slots = target_share * total_invites
                rows.append(
                    {
                        "age_group": age_group,
                        "period": period,
                        "club": club,
                        "teams": len(per_team_counts),
                        "target_share": target_share,
                        "actual_share": (actual_slots / total_invites) if total_invites else 0.0,
                        "expected_slots": expected_slots,
                        "actual_slots": actual_slots,
                        "delta": actual_slots - expected_slots,
                        "sibling_spread": (max(per_team_counts) - min(per_team_counts)) if per_team_counts else 0,
                    }
                )
    return rows


def compute_participation_shortfalls_and_fairness(
    planner: SeasonPlanner, plan: SeasonPlan, skipped_age_groups_set: Set[str]
) -> None:
    """Recompute ``plan.unresolved_participation_shortfalls`` and
    ``plan.club_participation_fairness`` from this planner's current
    ``_tournament_participations``/``_tournament_participations_by_half``
    counters and ``plan.same_date_capacity_evidence``.

    Split out of ``build()`` so
    ``ManualAdjustmentWorkflow._refresh_plan_metadata`` can re-run it
    after a post-export manual patch (host-club swap, date move) changes
    which teams actually got invited. Without this, the club-share
    evidence handed to the semantic auditor stayed a stale
    pre-patch snapshot while ``deterministic_verify_result.manual_participation_placements``
    (recomputed fresh at Stage 4 from the patched candidate) did not --
    the two disagreed on exactly the runs that needed a patch.
    """
    same_date_capacity_evidence = plan.same_date_capacity_evidence or []

    # When a same-date parallel-slot capacity limit (not a
    # generic shortage) is the reason a team came up short, say so
    # explicitly instead of the generic "not enough free slots" message,
    # so publication review gets concrete physical-capacity
    # evidence rather than an unexplained number.
    capacity_shortfall_age_groups = {
        entry["age_group"]
        for entry in same_date_capacity_evidence
        if entry.get("category") in ("same_date_participant_pool_capacity", "same_date_uniqueness_limit")
    }

    # Computed once, up front, so both shortfall loops below
    # can tell whether a team's individual miss coincides with its club
    # already holding its fair proportional share (evenly rotated among
    # siblings) -- a *factual* mechanism label, mirroring the same-date-
    # capacity categorization above. Whether that fact makes the
    # shortfall acceptable is left to the LLM auditor, not decided
    # here (see `rules.model._club_participation_fairness_rule`).
    club_participation_fairness_rows = planner._compute_club_participation_fairness(skipped_age_groups_set)
    club_participation_fairness_by_key = {
        (row["age_group"], row["period"], row["club"]): row for row in club_participation_fairness_rows
    }

    def _club_share_ok_category(age_group: str, period: Optional[str], club: str) -> bool:
        return club_share_explains_shortfall(
            club_participation_fairness_by_key.get((age_group, period, club))
        )

    unresolved_participation_shortfalls: List[Dict[str, str]] = []
    for team in planner.roster.teams:
        if team.age_group in skipped_age_groups_set:
            continue
        key = planner._team_key(team)
        target = planner._team_target_tournament_count(team)
        actual = planner._tournament_participations.get(key, 0)
        if actual != target:
            if actual < target and team.age_group in capacity_shortfall_age_groups:
                reason = (
                    f"{team.label} ({team.club}, {team.age_group}) deltar {actual} "
                    f"ganger, forventet {target} -- flere parallelle turneringer for "
                    f"{team.age_group} delte samme dato(er) enn det fantes unike lag "
                    "til, og det var ikke rom igjen på senere datoer."
                )
                category = "participation_under_target_same_date_capacity"
            elif actual < target and _club_share_ok_category(team.age_group, None, team.club):
                reason = (
                    f"{team.label} ({team.club}, {team.age_group}) deltar {actual} "
                    f"ganger, forventet {target} -- klubben har likevel fått sin "
                    "forholdsmessige andel av deltakelsesplassene, og søsken-lagene er "
                    "jevnt rotert."
                )
                category = "participation_under_target_club_share_ok"
            else:
                reason = (
                    f"{team.label} ({team.club}, {team.age_group}) deltar {actual} "
                    f"ganger, forventet {target} -- ikke nok ledige turneringsplasser "
                    "ble funnet denne sesongen."
                )
                category = "participation_over_target" if actual > target else "participation_under_target"
            unresolved_participation_shortfalls.append(
                {
                    "club": team.club,
                    "label": team.label,
                    "age_group": team.age_group,
                    "actual": str(actual),
                    "target": str(target),
                    "reason": reason,
                    "category": category,
                }
            )
    # A team's season-wide total can match its season-wide
    # target even when one half under-delivered and the other
    # over-delivered to compensate -- that masks a genuine half-specific
    # slot-scarcity shortfall. When a before/after-Christmas split target
    # is configured, check each half's own participation against that
    # half's own target too, independent of the season-wide check above.
    capacity_shortfall_age_group_periods = {
        (entry["age_group"], entry.get("period"))
        for entry in same_date_capacity_evidence
        if entry.get("category") in ("same_date_participant_pool_capacity", "same_date_uniqueness_limit")
    }
    if planner._has_split_tournament_targets():
        for team in planner.roster.teams:
            if team.age_group in skipped_age_groups_set:
                continue
            key = planner._team_key(team)
            has_explicit_season_target = (
                team.target_tournament_count is not None or planner.target_tournament_count is not None
            )
            for period in ("before_christmas", "after_christmas"):
                # An explicit season-wide target must be
                # compared against its deterministic per-half share here
                # too, or a team exactly on its (correct) half
                # allocation gets misreported as a half-specific
                # shortfall against the season-wide number instead (see
                # `_team_at_target`).
                if has_explicit_season_target:
                    target = planner._team_half_target_tournament_count(team, period)
                else:
                    target = planner._team_target_tournament_count(team, period)
                actual = planner._tournament_participations_by_half.get(period, {}).get(key, 0)
                if actual != target:
                    if actual < target and (team.age_group, period) in capacity_shortfall_age_group_periods:
                        reason = (
                            f"{team.label} ({team.club}, {team.age_group}) deltar {actual} "
                            f"ganger i {period}, forventet {target} -- flere parallelle "
                            f"turneringer for {team.age_group} delte samme dato(er) enn det "
                            "fantes unike lag til, og det var ikke rom igjen på senere datoer "
                            "i denne halvdelen av sesongen."
                        )
                        category = "participation_under_target_same_date_capacity"
                    elif actual < target and _club_share_ok_category(team.age_group, period, team.club):
                        reason = (
                            f"{team.label} ({team.club}, {team.age_group}) deltar {actual} "
                            f"ganger i {period}, forventet {target} -- klubben har likevel "
                            "fått sin forholdsmessige andel av deltakelsesplassene i denne "
                            "halvdelen, og søsken-lagene er jevnt rotert."
                        )
                        category = "participation_under_target_club_share_ok"
                    else:
                        reason = (
                            f"{team.label} ({team.club}, {team.age_group}) deltar {actual} "
                            f"ganger i {period} -- ikke nok ledige turneringsplasser "
                            "ble funnet i denne halvdelen av sesongen."
                        )
                        category = "participation_over_target" if actual > target else "participation_under_target"
                    unresolved_participation_shortfalls.append(
                        {
                            "club": team.club,
                            "label": team.label,
                            "age_group": team.age_group,
                            "period": period,
                            "actual": str(actual),
                            "target": str(target),
                            "reason": reason,
                            "category": category,
                        }
                    )
    plan.unresolved_participation_shortfalls = unresolved_participation_shortfalls
    planner._unresolved_participation_shortfalls = unresolved_participation_shortfalls
    plan.participation_targets_by_age_group = {
        age_group: dict(targets) for age_group, targets in planner.participation_targets_by_age_group.items()
    }
    plan.club_participation_fairness = club_participation_fairness_rows
