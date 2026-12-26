"""CP-SAT slot/team setup helpers, split out of `stage3/cpsat.py`.

These functions build the immutable inputs `_solve_slot_group` optimizes
over (the fixed-skeleton tournament slots, the participant universe, and
per-half/per-team target resolution) -- a distinct, standalone concern from
the model-building/solving itself, and each is a pure function of its
explicit parameters (no shared solver-local closures).
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from itertools import combinations
from typing import Any, Dict, Iterable, Optional, Tuple

from tournament_scheduler.planning import half as planning_half
from tournament_scheduler.shape.game_generation import generate_tournament_games
from tournament_scheduler.shape.guest_slots import active_guest_slot_count, guest_teams, rvv_teams
from tournament_scheduler.models import Team
from tournament_scheduler.planning.contract import _parse_date, _team_identity

TeamIdentity = Tuple[str, str, str]


@dataclass(frozen=True)
class _TournamentSlot:
    index: int
    tournament_id: str
    age_group: str
    on_date: date
    host_club: str
    roster_size: int
    baseline_team_ids: tuple[TeamIdentity, ...]
    pinned: bool
    # External teams hold a place but are never assigned by the solver.
    guests: tuple[Dict[str, Any], ...] = ()
    guest_places: int = 0


def _registered_team_map(
    candidate: Dict[str, Any], problem: Optional[Dict[str, Any]]
) -> Dict[TeamIdentity, Dict[str, Any]]:
    """Return the participant universe, preserving original team payloads."""
    result: Dict[TeamIdentity, Dict[str, Any]] = {}
    if problem:
        for raw in problem.get("teams", []) or []:
            if isinstance(raw, dict):
                result[_team_identity(raw)] = dict(raw)
    for tournament in candidate.get("tournaments", []) or []:
        for raw in rvv_teams(tournament):
            if isinstance(raw, dict):
                result.setdefault(_team_identity(raw), dict(raw))
    return result


def _active_slots(candidate: Dict[str, Any], problem: Optional[Dict[str, Any]]) -> list[_TournamentSlot]:
    pinned_ids = {
        str(value)
        for value in (((problem or {}).get("manual_adjustments") or {}).get("pinned_tournament_ids", []) or [])
    }
    slots: list[_TournamentSlot] = []
    for index, tournament in enumerate(candidate.get("tournaments", []) or []):
        if tournament.get("cancelled"):
            continue
        on_date = _parse_date(tournament.get("date"))
        if on_date is None:
            continue
        baseline = tuple(_team_identity(team) for team in rvv_teams(tournament))
        tournament_id = str(tournament.get("id", index))
        slots.append(
            _TournamentSlot(
                index=index,
                tournament_id=tournament_id,
                age_group=str(tournament.get("age_group", "")),
                on_date=on_date,
                host_club=str(tournament.get("host_club") or ""),
                roster_size=len(baseline),
                baseline_team_ids=baseline,
                pinned=tournament_id in pinned_ids,
                guests=tuple(guest_teams(tournament)),
                guest_places=active_guest_slot_count(tournament),
            )
        )
    return slots


def _baseline_duplicate_date_conflicts(
    slots: "list[_TournamentSlot]", slots_by_age_date: "dict[tuple[str, date], list[int]]"
) -> "list[Dict[str, Any]]":
    """Baseline teams already playing two same-age-group tournaments on one date.

    Unlike the other structural constraints this one is *not* automatically
    satisfied by a baseline built from its own slots, so a conflicting
    baseline is reported as exactly which invariant conflicts (issue #298)
    rather than as an opaque INFEASIBLE.
    """
    found: "dict[tuple[str, str, str], Dict[str, Any]]" = {}
    for slot in slots:
        indexes = slots_by_age_date.get((slot.age_group, slot.on_date), [])
        for identity in slot.baseline_team_ids:
            same_date = sorted(
                {o.tournament_id for o in slots if o.index in indexes and identity in o.baseline_team_ids}
            )
            if len(same_date) > 1 and not all(o.pinned for o in slots if o.tournament_id in same_date):
                key = (":".join(identity), slot.age_group, slot.on_date.isoformat())
                found[key] = {
                    "team": key[0],
                    "age_group": key[1],
                    "date": key[2],
                    "tournament_ids": same_date,
                }
    return list(found.values())


def _baseline_same_club_pairings(slots: Iterable[_TournamentSlot]) -> int:
    """Count same-club round-robin games implied by baseline rosters."""
    total = 0
    for slot in slots:
        for left, right in combinations(slot.baseline_team_ids, 2):
            if left[0] == right[0]:
                total += 1
    return total


def _parallel_games(tournament: Dict[str, Any], problem: Optional[Dict[str, Any]]) -> int:
    if problem:
        configured = (problem.get("parallel_games") or {}).get(tournament.get("age_group"))
        if isinstance(configured, int) and configured > 0:
            return configured
    games = tournament.get("games", []) or []
    if games:
        return max(int(game.get("parallel_slot", 0)) for game in games) + 1
    return 1


def _team_dict(identity: TeamIdentity, source: Dict[TeamIdentity, Dict[str, Any]]) -> Dict[str, Any]:
    raw = source.get(identity)
    if raw is not None:
        return dict(raw)
    club, label, age_group = identity
    return {"club": club, "label": label, "age_group": age_group}


def _games_to_dicts(
    teams: list[Team],
    parallel_games: int,
    rounds_per_tournament: int | None = None,
) -> list[Dict[str, Any]]:
    return [
        {
            "home": game.home.label,
            "away": game.away.label,
            "parallel_slot": game.parallel_slot,
            "round_number": game.round_number,
        }
        for game in generate_tournament_games(teams, parallel_games, rounds_per_tournament)
    ]


def _resolve_participation_target(
    identity: TeamIdentity,
    team_map: Dict[TeamIdentity, Dict[str, Any]],
    problem: Optional[Dict[str, Any]],
    half_label: str,
) -> Optional[int]:
    """Resolve the authoritative participation target for *identity* in this half.

    Thin delegate to the canonical participation resolvers
    (:func:`~tournament_scheduler.participation.targets.resolve_half_target` for
    a half, :func:`~tournament_scheduler.participation.targets.resolve_season_target`
    for the ``combined`` season solve), so CP-SAT, the verifier and the rules
    report share one target precedence instead of each re-deriving it. Returns
    ``None`` when no target is configured (non-canonical age group), signalling
    the caller should fall back to the legacy baseline-lock behavior for that
    identity.
    """
    from tournament_scheduler.participation.targets import (
        HALVES,
        resolve_half_target,
        resolve_season_target,
    )

    team = team_map.get(identity)
    if half_label not in HALVES:
        # Non-decomposed (``combined``) solves target the season total. The
        # half resolver has no value for that label unless an explicit season
        # override exists, so an ordinary before/after age group would resolve
        # to ``None`` and lock the team to its baseline count (#451).
        return resolve_season_target(identity, problem, team=team)
    return resolve_half_target(identity, problem, half_label, team=team)


def _resolve_split_date(
    problem: Optional[Dict[str, Any]], slots: "list[_TournamentSlot]"
) -> Optional[date]:
    """Resolve the shared Christmas-half boundary for *slots* (issue #298).

    Prefers ``problem["christmas_split_date"]`` -- the single boundary every
    engine already agrees on (:mod:`planning.half`) -- and only falls back to
    deriving it from the slot dates themselves when no problem contract is
    available (e.g. a bare candidate/tests).
    """
    raw = (problem or {}).get("christmas_split_date")
    if raw:
        parsed = _parse_date(raw)
        if parsed is not None:
            return parsed
    dates = [slot.on_date for slot in slots]
    if not dates:
        return None
    return planning_half.christmas_split_date(min(dates), max(dates))


def _group_slots_by_half(
    slots: "list[_TournamentSlot]", split_date: Optional[date]
) -> "list[tuple[str, list[_TournamentSlot]]]":
    """Partition *slots* into independent before/after-Christmas solver groups.

    Uses the shared :mod:`planning.half` contract from issue #293 as the
    solver boundary (issue #298 Phase 2): each half is solved as its own
    smaller participant-assignment model instead of one monolithic Oct-Apr
    model, which shrinks the assignment/pair-variable count and keeps a
    half-2 registration change from perturbing half-1's solve. Empty halves
    are dropped rather than solved as a no-op.
    """
    groups: "dict[str, list[_TournamentSlot]]" = defaultdict(list)
    for slot in slots:
        groups[planning_half.tournament_half(slot.on_date, split_date)].append(slot)
    ordered_labels = ["before_christmas", "after_christmas", "unsplit"]
    return [(label, groups[label]) for label in ordered_labels if groups.get(label)]
