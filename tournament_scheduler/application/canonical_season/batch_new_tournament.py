"""``add_tournament`` operation for the atomic canonical batch: one extra tournament.

The canonical verifier and the other batch gates judge the final candidate, exactly as for a
tournament that was planned from the start. This module only refuses an extra tournament that has
no single meaning, and records enough for the published season to be reconciled with it later.
"""

from __future__ import annotations

import copy
import re
from collections.abc import Collection, Iterable, Mapping, Sequence
from typing import Any

from tournament_scheduler.clubs.distances import arena_to_club
from tournament_scheduler.infrastructure.canonical_season_store import SeasonStateError
from tournament_scheduler.participation.targets import LATE_ENTRY_KEY
from tournament_scheduler.publication.projection_guard import tournament_projection
from tournament_scheduler.season.change_protections import build_move_protections
from tournament_scheduler.season.request_constraints import team_identity

from .move_target import resolve_arena, resolve_start_time
from .shared import _parse_iso_date_for_move, _placement_snapshot, _regenerate_tournament_games

ADD_TOURNAMENT = "add_tournament"
_TEXT_FIELDS = ("tournament_id", "age_group", "host_club", "arena", "date", "start_time")
_TOURNAMENT_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]*")


def normalize_new_tournament(raw: Mapping[str, Any]) -> dict[str, Any]:
    """Validate the shape of one ``add_tournament`` operation."""

    unknown = sorted(set(raw) - {"op", "teams", *_TEXT_FIELDS})
    if unknown:
        raise SeasonStateError(f"A batch add_tournament operation has unknown fields: {', '.join(unknown)}")
    operation: dict[str, Any] = {"op": ADD_TOURNAMENT}
    operation.update({field: str(raw.get(field) or "").strip() for field in _TEXT_FIELDS})
    teams = raw.get("teams")
    missing = [field for field in _TEXT_FIELDS if not operation[field]]
    if not isinstance(teams, list) or not teams or not all(isinstance(t, str) and t.strip() for t in teams):
        missing.append("teams (a list of team labels)")
    if missing:
        raise SeasonStateError("A batch add_tournament operation requires " + ", ".join(missing))
    # One spelling of a day and a time: both are compared as text elsewhere.
    operation["date"] = _parse_iso_date_for_move(operation["date"], "date").isoformat()
    operation["start_time"] = resolve_start_time(operation["start_time"])
    return {**operation, "teams": [team.strip() for team in teams or []]}


def used_tournament_ids(plan: Mapping[str, Any], decisions: Mapping[str, Any]) -> set[str]:
    """Every tournament id the season has ever used; an id is never given to a second tournament."""

    known = set((plan.get("identity_registry") or {}).get("known_tournament_ids") or [])
    known |= {str(tournament.get("id") or "") for tournament in plan.get("tournaments") or []}
    known |= set(decisions.get("decisions") or {})
    known |= {str(event.get("tournament_id") or "") for event in decisions.get("history") or []}
    return known - {""}


def new_tournament_ids(
    operations: Iterable[Mapping[str, Any]], *, plan: Mapping[str, Any], decisions: Mapping[str, Any]
) -> frozenset[str]:
    """The ids the batch creates. No other operation may use one of them.

    A changed new tournament would have two meanings in the history: what was added, and the change.
    """

    created = [str(op["tournament_id"]) for op in operations if op["op"] == ADD_TOURNAMENT]
    if not created:
        return frozenset()
    used = used_tournament_ids(plan, decisions)
    named = [
        str(value) for op in operations if op["op"] != ADD_TOURNAMENT
        for key in ("tournament_id", "tournament_a", "tournament_b") if (value := op.get(key))
    ]
    for tournament_id in created:
        if not _TOURNAMENT_ID.fullmatch(tournament_id):
            raise SeasonStateError(f"Refusing canonical batch: {tournament_id!r} is not a valid tournament id")
        if tournament_id in used or created.count(tournament_id) > 1:
            raise SeasonStateError(f"Refusing canonical batch: tournament id {tournament_id} is already used")
        if tournament_id in named:
            raise SeasonStateError(
                f"Refusing canonical batch: {tournament_id} is added in this batch, so describe it completely there "
                "instead of changing it with another operation")
    return frozenset(created)


def apply_new_tournament(
    candidate_plan: dict[str, Any], operation: Mapping[str, Any], *, problem: Mapping[str, Any] | None
) -> dict[str, Any]:
    """Add one complete tournament to the in-memory candidate and describe it."""

    if problem is None:
        raise SeasonStateError("A batch add_tournament operation requires a promoted verification-context problem")
    tournament_id, age_group = str(operation["tournament_id"]), str(operation["age_group"])
    try:
        operation = {**operation, "arena": resolve_arena(str(operation["arena"]), candidate_plan)}
    except SeasonStateError as exc:
        raise SeasonStateError(f"Refusing canonical batch: {tournament_id} names an {exc}") from exc
    _check_place(candidate_plan, operation, problem)
    teams = [_registered_team(problem, label, age_group, str(operation["date"])) for label in operation["teams"]]
    if len({team_identity(team, age_group) for team in teams}) != len(teams):
        raise SeasonStateError(f"Refusing canonical batch: {tournament_id} names the same team twice")
    tournament = {
        "id": tournament_id,
        **{field: operation[field] for field in ("age_group", "date", "arena", "host_club", "start_time")},
        "teams": teams,
        "games": [],
    }
    _regenerate_tournament_games(tournament, problem)
    candidate_plan.setdefault("tournaments", []).append(tournament)
    if isinstance(registry := candidate_plan.get("identity_registry"), dict):
        registry["known_tournament_ids"] = sorted({*(registry.get("known_tournament_ids") or []), tournament_id})
    return {
        "tournament_id": tournament_id,
        # The published season is compared as this projection, so the history keeps the same facts.
        "record": tournament_projection({"tournaments": [tournament]}, problem)[tournament_id],
        "teams": [dict(zip(("club", "label", "age_group"), team_identity(team, age_group), strict=True))
                  for team in teams],
    }


def _check_place(plan: Mapping[str, Any], operation: Mapping[str, Any], problem: Mapping[str, Any]) -> None:
    tournament_id, host, arena = (str(operation[field]) for field in ("tournament_id", "host_club", "arena"))
    day = str(operation["date"])
    first, last = (plan.get(field) or problem.get(field) for field in ("start_date", "end_date"))
    if first and last and not str(first) <= day <= str(last):
        raise SeasonStateError(
            f"Refusing canonical batch: {tournament_id} is on {day}, outside the season {first} to {last}")
    if operation["age_group"] not in (problem.get("age_groups") or []):
        raise SeasonStateError(f"Refusing canonical batch: unknown age group {operation['age_group']!r}")
    if host not in (problem.get("clubs") or {}):
        raise SeasonStateError(f"Refusing canonical batch: unknown host club {host!r}")
    owner = arena_to_club(arena)
    if owner and owner != host:
        raise SeasonStateError(f"Refusing canonical batch: arena {arena!r} belongs to {owner}, not to host {host}")


def _registered_team(problem: Mapping[str, Any], label: str, age_group: str, day: str) -> dict[str, Any]:
    found = [
        team for team in problem.get("teams") or []
        if str(team.get("label") or "") == label and str(team.get("age_group") or "") == age_group
    ]
    if len(found) != 1:
        reason = "is not a registered" if not found else "is ambiguous as a registered"
        raise SeasonStateError(f"Refusing canonical batch: team {label!r} {reason} {age_group} participant")
    if str(found[0].get(LATE_ENTRY_KEY) or "") > day:
        raise SeasonStateError(
            f"Refusing canonical batch: {label!r} enters the season on {found[0][LATE_ENTRY_KEY]}, after {day}")
    return copy.deepcopy(found[0])


def new_tournament_memberships(created: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """One addition for each team, so that every team in a new tournament is judged as one that joins."""

    return [
        {"tournament_id": item["tournament_id"], "added_identity": [team["club"], team["label"], team["age_group"]]}
        for item in created for team in item["teams"]
    ]


def new_tournament_protections(
    candidate_plan: Mapping[str, Any], created: Collection[str], **provenance: Any
) -> list[dict[str, Any]]:
    """Protect the agreed place and time of each new tournament, as for an accepted move."""

    return [
        {**protection, "source_event": ADD_TOURNAMENT}
        for tournament in candidate_plan.get("tournaments") or [] if str(tournament.get("id") or "") in created
        for protection in build_move_protections(
            tournament_id=str(tournament["id"]), changed_fields=_placement_snapshot(tournament), **provenance)
    ]


__all__ = [
    "ADD_TOURNAMENT",
    "apply_new_tournament",
    "new_tournament_ids",
    "new_tournament_memberships",
    "new_tournament_protections",
    "normalize_new_tournament",
    "used_tournament_ids",
]
