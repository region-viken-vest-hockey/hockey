"""``replace_participant`` operation for the atomic canonical batch."""

from __future__ import annotations

from typing import Any, Mapping, Sequence

from tournament_scheduler.infrastructure.canonical_season_store import SeasonStateError

from .replacement import _apply_replace_participant_to_plan
from .replacement_refusals import ReplacementRefusal
from .replacement_regressions import replacement_regressions


def apply_batch_replacement(
    candidate_plan: dict[str, Any],
    operation: Mapping[str, Any],
    *,
    problem: Mapping[str, Any] | None,
) -> dict[str, Any]:
    """Apply one replacement to the in-memory candidate and describe it."""

    if problem is None:
        raise SeasonStateError(
            "A batch replace_participant operation requires a promoted verification-context problem"
        )
    try:
        result = _apply_replace_participant_to_plan(
            candidate_plan,
            tournament_id=operation["tournament_id"],
            remove_team_label=operation["remove_team"],
            add_team_label=operation["add_team"],
            problem=problem,
        )
    except ReplacementRefusal as exc:
        raise SeasonStateError(f"Refusing canonical batch: {exc}") from exc
    removed, added = result["removed_identity"], result["added_identity"]
    return {
        "tournament_id": operation["tournament_id"],
        "date": result["tournament"].get("date"),
        "age_group": result["age_group"],
        "removed_team": result["removed_team"],
        "added_team": result["added_team"],
        "removed_identity": list(removed),
        "added_identity": list(added),
        **({"removal_reason": operation["removal_reason"]} if operation.get("removal_reason") else {}),
    }


def replacement_batch_consequences(
    before_plan: Mapping[str, Any],
    candidate_plan: Mapping[str, Any],
    replacements: Sequence[Mapping[str, Any]],
    *,
    problem: Mapping[str, Any] | None,
) -> dict[str, Any]:
    """Before -> final consequence per displaced and added team, once each.

    A plain addition is a record without a removed team.

    A team displaced in one tournament and added in another is analysed once
    against the net result, so chained replacements are judged on their final
    state, not on transient intermediate rosters.
    """

    from tournament_scheduler.participation.team_schedule_quality import (
        compare_team_schedule_consequence,
    )

    roles: dict[tuple[str, str, str], list[str]] = {}
    for replacement in replacements:
        for key, role in (("removed_identity", "removed_team"), ("added_identity", "added_team")):
            if key in replacement:
                roles.setdefault(tuple(replacement[key]), []).append(role)
    consequences: dict[str, Any] = {}
    for identity, identity_roles in sorted(roles.items()):
        analysis = dict(compare_team_schedule_consequence(before_plan, candidate_plan, identity, problem=problem))
        # Only a team that is purely displaced or purely added gets the
        # directional exemption; a team that both loses and gains is judged
        # on every regression.
        role = identity_roles[0] if len(set(identity_roles)) == 1 else None
        analysis["material_regressions"] = (
            replacement_regressions(role, analysis) if role else list(analysis.get("material_regressions") or [])
        )
        analysis["acceptable"] = not analysis["material_regressions"]
        analysis["replacement_roles"] = sorted(set(identity_roles))
        consequences["|".join(identity)] = analysis
    return consequences
