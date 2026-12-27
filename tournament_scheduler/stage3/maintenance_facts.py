"""Canonical facts projected into a maintenance problem (locks, pins, pool).

Kept apart from :mod:`maintenance_problem` so the problem type stays small and
the projection of canonical state has one obvious home.
"""

from __future__ import annotations

from typing import Any, Collection, Dict, List, Mapping, Optional, Tuple

from tournament_scheduler.participation.withdrawals import withdrawn_team_identities_for_tournament
from tournament_scheduler.planning.contract import _team_identity
from tournament_scheduler.season.change_protections import (
    MUST_NOT_PARTICIPATE,
    MUST_PARTICIPATE,
    active_change_protections,
    team_identity,
)
from tournament_scheduler.shape.guest_slots import rvv_teams

TeamId = Tuple[str, str, str]
Memberships = Dict[str, Tuple[str, ...]]


def participant_fixed_reasons(problem: Optional[Mapping[str, Any]]) -> Dict[str, str]:
    """Tournament ids whose *roster* is fixed by canonical state, with the reason.

    A participant lock fixes the roster, and so does a tournament that has been
    played (its lock carries that reason). An operator pin fixes it too. A
    placement-only lock fixes placement only, so it must not appear here --
    but the planning-problem contract folds every canonical lock into
    ``manual_adjustments.pinned_tournament_ids``, so canonical-derived pins are
    subtracted again and only participant locks and genuine operator pins stay.
    """
    problem = problem or {}
    locks = (problem.get("canonical_baseline") or {}).get("locks") or {}
    reasons: Dict[str, str] = {}
    placement_only: set[str] = set()
    for tournament_id, lock in locks.items():
        lock = lock or {}
        if lock.get("participants"):
            reasons[str(tournament_id)] = str(lock.get("reason") or "participants_locked")
        elif lock.get("placement"):
            placement_only.add(str(tournament_id))
    for value in (problem.get("manual_adjustments") or {}).get("pinned_tournament_ids") or []:
        tournament_id = str(value)
        if tournament_id in placement_only or tournament_id in reasons:
            continue
        reasons[tournament_id] = "operator_pinned"
    return reasons


def accepted_memberships(
    candidate: Mapping[str, Any], problem: Optional[Mapping[str, Any]], tournament_ids: Collection[str]
) -> Tuple[Memberships, Memberships]:
    """Teams that an accepted change puts in, and keeps out of, each of *tournament_ids*.

    Only a roster that may change needs them: a fixed roster is copied as it is. A team that has
    left or is absent does not have to play, whatever change once brought it in.
    ``protection_violations`` stays the judge of whether a result keeps the change.
    """
    tournaments = {str(t.get("id") or ""): t for t in candidate.get("tournaments") or []}
    found: Dict[str, Dict[str, set[str]]] = {MUST_PARTICIPATE: {}, MUST_NOT_PARTICIPATE: {}}
    for protection in active_change_protections(problem or {}):
        members = found.get(str(protection.get("kind") or ""))
        tournament_id = str(protection.get("tournament_id") or "")
        if members is None or tournament_id not in tournament_ids:
            continue
        tournament = tournaments.get(tournament_id) or {}
        age_group = str(tournament.get("age_group") or "")
        identity = team_identity(protection.get("team") or {}, age_group)
        if members is found[MUST_PARTICIPATE] and identity in withdrawn_team_identities_for_tournament(
            problem, tournament_id, age_group, tournament.get("date")
        ):
            continue
        members.setdefault(tournament_id, set()).add(":".join(identity))
    required, barred = (
        {tournament_id: tuple(sorted(teams)) for tournament_id, teams in sorted(found[kind].items())}
        for kind in (MUST_PARTICIPATE, MUST_NOT_PARTICIPATE)
    )
    return required, barred


def registered_pool(candidate: Mapping[str, Any], problem: Optional[Mapping[str, Any]]) -> Dict[str, List[TeamId]]:
    pool: Dict[str, set[TeamId]] = {}
    for raw in (problem or {}).get("teams", []) or []:
        if isinstance(raw, Mapping):
            identity = _team_identity(dict(raw))
            pool.setdefault(identity[2], set()).add(identity)
    for tournament in candidate.get("tournaments", []) or []:
        for raw in rvv_teams(tournament):
            if isinstance(raw, Mapping):
                identity = _team_identity(dict(raw))
                pool.setdefault(identity[2], set()).add(identity)
    return {group: sorted(members) for group, members in pool.items()}
