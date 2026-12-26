"""Checks a candidate can fail on its own: who plays where, and rounds without a game."""

from __future__ import annotations

from datetime import date
from typing import Any, Dict, List, Mapping, Tuple

from tournament_scheduler.planning.candidate_findings import Findings
from tournament_scheduler.planning.candidate_identity import TeamIdentity, _display_label, _parse_date, _team_identity
from tournament_scheduler.shape.effective_shape import NO_BYE_EXACT_TEAM_COUNT_BY_AGE_GROUP
from tournament_scheduler.shape.guest_slots import (
    capacity_places as _capacity_places,
    has_open_guest_slots as _has_open_guest_slots,
    is_guest_team as _is_guest_team,
)

# The hard ceiling on teams from one club in one tournament.
# Distinct from the separate, lower `max_club_teams_per_tournament`/
# `same_club_excess_over_2` *preference* (normally 2) that every
# planning engine still strongly prefers when feasible -- this is the
# absolute maximum no planning engine, verifier or publication gate may ever
# cross, regardless of fairness/host/objective trade-offs.
HARD_MAX_CLUB_TEAMS_PER_TOURNAMENT = 3



def check_rosters(
    tournaments: List[Dict[str, Any]],
    duplicate_labels: "set[str]",
    findings: Findings,
    *,
    registered_pool_known: bool,
) -> Dict[str, int]:
    """Check every roster and return the number of rounds with a rest per tournament id.

    The rounds are returned only when the registered pool is known. The caller then judges them
    against the shape that pool supports.
    """
    team_dates: Dict[TeamIdentity, List[Tuple[date, str]]] = {}
    bye_round_shapes: Dict[str, int] = {}
    for t in tournaments:
        t_id = t.get("id", "?")
        t_date = _parse_date(t.get("date"))
        if t_date is None:
            findings.violate("invalid_date", f"Tournament {t_id} has a missing/invalid date", t_id)
            continue
        club_counts = _check_participants(t, t_id, t_date, duplicate_labels, team_dates, findings)
        rest_rounds = 0 if _has_open_guest_slots(t) else _rest_round_count(t)
        if registered_pool_known:
            bye_round_shapes.setdefault(t_id, rest_rounds)
        else:
            _check_shape_without_pool(t, t_id, rest_rounds, findings)
        _check_club_ceiling(t_id, club_counts, findings)
    _check_same_date(team_dates, duplicate_labels, findings)
    return bye_round_shapes


def _check_participants(
    t: Mapping[str, Any],
    t_id: str,
    t_date: date,
    duplicate_labels: "set[str]",
    team_dates: Dict[TeamIdentity, List[Tuple[date, str]]],
    findings: Findings,
) -> Dict[str, int]:
    """Check each team in one tournament and return how many teams each club has there."""
    seen_identities: set[TeamIdentity] = set()
    club_counts_this_tournament: Dict[str, int] = {}
    for team in t.get("teams", []):
        if not team.get("label"):
            continue
        identity = _team_identity(team)
        display = _display_label(identity, duplicate_labels)
        if identity in seen_identities:
            findings.violate(
                "duplicate_team_in_tournament",
                f"Team {display!r} appears twice in tournament {t_id}",
                t_id,
            )
        seen_identities.add(identity)
        if team.get("age_group") and team.get("age_group") != t.get("age_group"):
            findings.violate(
                "age_group_mismatch",
                f"Team {display!r} ({team.get('age_group')}) does not match tournament "
                f"{t_id} age group {t.get('age_group')}",
                t_id,
            )
        # A filled guest place is a real game participant but not an RVV
        # season participant: it must not count toward participation
        # fairness, same-date double-booking or the club-team ceiling.
        if _is_guest_team(team):
            continue
        team_dates.setdefault(identity, []).append((t_date, t_id))
        club = identity[0]
        if club:
            club_counts_this_tournament[club] = club_counts_this_tournament.get(club, 0) + 1
    return club_counts_this_tournament


def _rest_round_count(t: Mapping[str, Any]) -> int:
    """Rounds in which at least one team has no game."""
    team_labels = [
        str(team.get("label"))
        for team in t.get("teams", [])
        if isinstance(team, dict) and team.get("label")
    ]
    played_by_round: Dict[int, set[str]] = {}
    for game in t.get("games", []) or []:
        try:
            round_number = int(game.get("round_number") or 0)
        except (AttributeError, TypeError, ValueError):
            continue
        if round_number <= 0:
            continue
        for side in ("home", "away"):
            label = game.get(side)
            if label:
                played_by_round.setdefault(round_number, set()).add(str(label))
    return sum(
        any(label not in playing for label in team_labels) for playing in played_by_round.values()
    )


def _check_shape_without_pool(t: Mapping[str, Any], t_id: str, rest_rounds: int, findings: Findings) -> None:
    """Require an even, complete field when the registered pool is unknown.

    Avoidable and input-constrained scarcity cannot be told apart without the pool. An open
    reservation leaves a place unfilled on purpose, so its rests are not counted by the caller.
    """
    # Every active guest place counts, open or filled: it adds no RVV team but occupies a place.
    team_count = _capacity_places(t)
    required_team_count = NO_BYE_EXACT_TEAM_COUNT_BY_AGE_GROUP.get(str(t.get("age_group") or ""))
    invalid_exact_count = required_team_count is not None and team_count != required_team_count
    if team_count % 2 == 1 or rest_rounds or invalid_exact_count:
        requirement = (
            f"exactly {required_team_count} teams"
            if required_team_count is not None
            else "an even number of teams"
        )
        findings.violate(
            "bye_team_not_allowed",
            f"Tournament {t_id} ({t.get('age_group')}) has {team_count} teams; "
            f"tournaments must have {requirement} and no pause/bye rounds",
            t_id,
        )


def _check_club_ceiling(t_id: str, club_counts_this_tournament: Mapping[str, int], findings: Findings) -> None:
    # A hard ceiling, independent of any fairness/host/
    # objective trade-off -- 4+ teams from one club in one tournament is
    # never valid, unlike the separate 2-team soft preference.
    for club, count in club_counts_this_tournament.items():
        if count > HARD_MAX_CLUB_TEAMS_PER_TOURNAMENT:
            findings.violate(
                "club_hard_max_exceeded",
                f"Tournament {t_id} has {count} teams from club {club!r}, "
                f"exceeding the hard maximum of {HARD_MAX_CLUB_TEAMS_PER_TOURNAMENT}",
                t_id,
            )


def _check_same_date(
    team_dates: Mapping[TeamIdentity, List[Tuple[date, str]]], duplicate_labels: "set[str]", findings: Findings,
) -> None:
    for identity, entries in team_dates.items():
        display = _display_label(identity, duplicate_labels)
        by_date: Dict[date, List[str]] = {}
        for t_date, t_id in entries:
            by_date.setdefault(t_date, []).append(t_id)
        for t_date, ids in by_date.items():
            distinct_ids = sorted(set(ids))
            # A team appearing twice in *one* tournament is already reported as
            # ``duplicate_team_in_tournament``; only two or more distinct
            # tournaments on the same date are a genuine double-booking. The
            # structured team/date/tournament evidence lets a repair provider
            # route a stable finding without parsing the message.
            if len(distinct_ids) > 1:
                findings.violate(
                    "duplicate_participation_same_date",
                    f"Team {display!r} is scheduled in {len(distinct_ids)} tournaments on {t_date.isoformat()}: {distinct_ids}",
                    team=list(identity),
                    date=t_date.isoformat(),
                    tournament_ids=distinct_ids,
                )
