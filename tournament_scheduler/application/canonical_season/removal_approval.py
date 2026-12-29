"""Teams that a change takes out of a tournament, and the approval that a published season needs.

Before publication the planner may move and replace teams as long as every rule still passes.
After publication the teams have their schedules and have planned for them, so each team that
leaves a tournament needs a person's approval. The approval is stored with the change. This is
judged on the plan before and after, so it does not matter which operations took the team out.
"""

from __future__ import annotations

from collections import Counter
from typing import Any, Iterable, Mapping, Sequence

from tournament_scheduler.infrastructure.canonical_season_store import SeasonStateError
from tournament_scheduler.publication.baseline import active_baseline, is_published_sealed

NEXT_STEP = "the season is published, so ask the operator to approve each team that leaves"

_Identity = tuple[str, str, str]


def teams_have_their_schedule(decisions: Mapping[str, Any] | None) -> bool:
    """True once the season is published, also when planning has been reopened since."""

    return is_published_sealed(decisions) or active_baseline(decisions) is not None


def _rosters(plan: Mapping[str, Any]) -> dict[str, dict[_Identity, Any]]:
    """The own teams of each tournament that is not cancelled; guest places have their own rules."""

    return {
        str(tournament.get("id") or ""): {
            (
                str(team.get("club") or ""),
                str(team.get("label") or ""),
                str(team.get("age_group") or tournament.get("age_group") or ""),
            ): tournament.get("date")
            for team in tournament.get("teams") or []
            if not team.get("guest")
        }
        for tournament in plan.get("tournaments") or []
        if not tournament.get("cancelled")
    }


def teams_removed(before_plan: Mapping[str, Any], candidate_plan: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Each team that leaves a tournament that is still played. A cancellation is its own decision."""

    before, after = _rosters(before_plan), _rosters(candidate_plan)
    counts_before = Counter(identity for roster in before.values() for identity in roster)
    counts_after = Counter(identity for roster in after.values() for identity in roster)
    return [
        {
            "tournament_id": tournament_id,
            "date": roster[identity],
            "club": identity[0],
            "label": identity[1],
            "age_group": identity[2],
            "tournaments_before": counts_before[identity],
            "tournaments_after": counts_after[identity],
        }
        for tournament_id, roster in sorted(before.items())
        if tournament_id in after
        for identity in sorted(roster.keys() - after[tournament_id].keys())
    ]


def describe_removed(removed: Iterable[Mapping[str, Any]]) -> str:
    return ", ".join(
        f"{team['label']} ({team['club']}, {team['age_group']}) leaves {team['tournament_id']} on {team['date']} "
        f"and goes from {team['tournaments_before']} to {team['tournaments_after']} tournaments"
        for team in removed
    )


def _approved(operations: Iterable[Mapping[str, Any]]) -> set[tuple[str, str]]:
    """The (tournament, team) pairs with a reason. An absence or a withdrawal is itself the reason."""

    approved: set[tuple[str, str]] = set()
    for operation in operations:
        if not (operation.get("removal_reason") or operation.get("absent") or operation.get("reconcile_withdrawal")):
            continue
        if operation["op"] == "swap_participants":
            approved |= {(operation[f"tournament_{side}"], operation[f"team_{side}"]) for side in ("a", "b")}
        else:
            approved.add((operation["tournament_id"], operation["remove_team"]))
    return approved


def batch_removals(
    before_plan: Mapping[str, Any],
    candidate_plan: Mapping[str, Any],
    decisions: Mapping[str, Any],
    operations: Sequence[Mapping[str, Any]],
) -> tuple[list[dict[str, Any]], list[str]]:
    """The teams removed by a batch, and a refusal for those a published season needs approval for."""

    removed = teams_removed(before_plan, candidate_plan)
    if not teams_have_their_schedule(decisions):
        return removed, []
    approved = _approved(operations)
    missing = [team for team in removed if (team["tournament_id"], team["label"]) not in approved]
    if not missing:
        return removed, []
    return removed, [f"{describe_removed(missing)}, and no removal_reason says who approved it; {NEXT_STEP}"]


def removal_facts(
    before_plan: Mapping[str, Any], candidate_plan: Mapping[str, Any], decisions: Mapping[str, Any]
) -> dict[str, Any]:
    """What a preview says about the teams that leave, and whether a person must approve it."""

    removed = teams_removed(before_plan, candidate_plan)
    return {"teams_removed": removed, "approval_required": bool(removed) and teams_have_their_schedule(decisions)}


def require_removal_note(
    before_plan: Mapping[str, Any], candidate_plan: Mapping[str, Any], decisions: Mapping[str, Any], note: str, action: str
) -> None:
    """Refuse one single-operation write that takes a team out without a note that says who approved it."""

    if note.strip() or not teams_have_their_schedule(decisions):
        return
    if removed := teams_removed(before_plan, candidate_plan):
        raise SeasonStateError(
            f"Refusing canonical participant {action}: {describe_removed(removed)}, "
            f"and no note says who approved it; {NEXT_STEP}"
        )


__all__ = [
    "NEXT_STEP", "batch_removals", "describe_removed", "removal_facts", "require_removal_note",
    "teams_have_their_schedule", "teams_removed",
]
