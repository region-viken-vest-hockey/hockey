"""``add_participant`` operation for the atomic canonical batch: a team takes an open place.

Capacity, same-date play, club limits and the round shape stay with the canonical verifier, which
judges the final candidate. This module only refuses an addition that has no single meaning.
"""

from __future__ import annotations

import copy
from typing import Any, Mapping, Sequence

from tournament_scheduler.infrastructure.canonical_season_store import SeasonStateError
from tournament_scheduler.season.change_protections import build_participant_replacement_protections
from tournament_scheduler.season.request_constraints import team_identity

from .removal_policy import evaluate_removal_consequences
from .replacement_regressions import replacement_regressions
from .withdrawal import _apply_add_participant_to_plan


def apply_batch_addition(
    candidate_plan: dict[str, Any],
    operation: Mapping[str, Any],
    *,
    problem: Mapping[str, Any] | None,
) -> dict[str, Any]:
    """Add one registered team to the in-memory candidate and describe it."""

    tournament_id, label = str(operation["tournament_id"]), str(operation["add_team"])
    target = next((t for t in candidate_plan.get("tournaments") or [] if str(t.get("id") or "") == tournament_id), None)
    if target is None:
        raise SeasonStateError(f"Unknown tournament id in canonical schedule: {tournament_id}")
    age_group = str(target.get("age_group") or "")
    registered = [
        team for team in (problem or {}).get("teams") or []
        if str(team.get("label") or "") == label and str(team.get("age_group") or "") == age_group
    ]
    if len(registered) != 1:
        found = "is not a registered" if not registered else "is ambiguous as a registered"
        raise SeasonStateError(f"Refusing canonical batch: incoming team {label!r} {found} {age_group} participant")
    identity = team_identity(registered[0], age_group)
    if any(team_identity(team, age_group) == identity for team in target.get("teams") or []):
        raise SeasonStateError(f"Refusing canonical batch: {label!r} already participates in {tournament_id}")
    _apply_add_participant_to_plan(candidate_plan, tournament_id=tournament_id, team=registered[0], problem=problem)
    # Keep the registered record, exactly as a replacement does.
    target["teams"][-1] = copy.deepcopy(registered[0])
    return {
        "tournament_id": tournament_id,
        "date": target.get("date"),
        "age_group": age_group,
        "added_team": dict(zip(("club", "label", "age_group"), identity, strict=True)),
        "added_identity": list(identity),
    }


def addition_protections(additions: Sequence[Mapping[str, Any]], **provenance: str) -> list[dict[str, Any]]:
    return [
        record
        for addition in additions
        for record in build_participant_replacement_protections(
            removed_team=None, added_team=addition["added_team"], tournament_id=addition["tournament_id"], **provenance
        )
    ]


def addition_batch_consequences(
    before_plan: Mapping[str, Any],
    candidate_plan: Mapping[str, Any],
    additions: Sequence[Mapping[str, Any]],
    *,
    problem: Mapping[str, Any] | None,
) -> dict[str, Any]:
    """Before -> final consequence for each added team and for the teams it joins.

    More teams can mean fewer games or a rest round for those already there, so they are judged
    as in a removal. The added team is expected to play and travel more; nothing else is exempt.
    """

    if not additions:
        return {}
    _, consequences = evaluate_removal_consequences(
        before_plan, candidate_plan, problem=problem, removed_identities=[],
        tournament_ids=[addition["tournament_id"] for addition in additions],
    )
    for key in {"|".join(addition["added_identity"]) for addition in additions} & set(consequences):
        analysis = dict(consequences[key])
        analysis["material_regressions"] = replacement_regressions("added_team", analysis)
        analysis["acceptable"] = not analysis["material_regressions"]
        consequences[key] = analysis
    return consequences


__all__ = ["addition_batch_consequences", "addition_protections", "apply_batch_addition"]
