"""Teams that lose a tournament so that another club's team can have the place.

A replacement names the team that goes out, but that does not mean that anybody asked for it.
A club that asked for nothing may not lose a place silently: the operator must decide it, and the
reason is stored with the change. A club that puts in another of its own teams keeps its place.
"""

from __future__ import annotations

from collections import Counter
from typing import Any, Iterable, Mapping, Sequence

TeamIdentity = tuple[str, str, str]

NEXT_STEP = "ask the operator before a team that nobody asked to remove loses its place"


def _tournament_counts(plan: Mapping[str, Any]) -> tuple[Counter[TeamIdentity], Counter[tuple[str, str]]]:
    teams: Counter[TeamIdentity] = Counter()
    clubs: Counter[tuple[str, str]] = Counter()
    for tournament in plan.get("tournaments") or []:
        if tournament.get("cancelled"):
            continue
        for team in tournament.get("teams") or []:
            if team.get("guest"):
                continue
            club = str(team.get("club") or "")
            age_group = str(team.get("age_group") or tournament.get("age_group") or "")
            teams[(club, str(team.get("label") or ""), age_group)] += 1
            clubs[(club, age_group)] += 1
    return teams, clubs


def places_lost(
    before_plan: Mapping[str, Any], candidate_plan: Mapping[str, Any], removed: Iterable[Sequence[str]]
) -> list[dict[str, Any]]:
    """The *removed* teams that end with fewer tournaments, in a club that does too."""

    teams_before, clubs_before = _tournament_counts(before_plan)
    teams_after, clubs_after = _tournament_counts(candidate_plan)
    lost = []
    for club, label, age_group in sorted({(str(c), str(t), str(a)) for c, t, a in removed}):
        identity, pool = (club, label, age_group), (club, age_group)
        if teams_after[identity] < teams_before[identity] and clubs_after[pool] < clubs_before[pool]:
            lost.append(
                {
                    "club": club,
                    "label": label,
                    "age_group": age_group,
                    "tournaments_before": teams_before[identity],
                    "tournaments_after": teams_after[identity],
                }
            )
    return lost


def describe_places_lost(lost: Iterable[Mapping[str, Any]]) -> str:
    return ", ".join(
        f"{team['label']} ({team['club']}, {team['age_group']}) goes from "
        f"{team['tournaments_before']} to {team['tournaments_after']} tournaments"
        for team in lost
    )


def batch_places_lost(
    before_plan: Mapping[str, Any], candidate_plan: Mapping[str, Any], replacements: Sequence[Mapping[str, Any]]
) -> tuple[list[dict[str, Any]], list[str]]:
    """The places lost in a batch, and a refusal for those without a ``removal_reason``."""

    lost = places_lost(before_plan, candidate_plan, [item["removed_identity"] for item in replacements])
    unexplained = {tuple(item["removed_identity"]) for item in replacements if not item.get("removal_reason")}
    open_places = [team for team in lost if (team["club"], team["label"], team["age_group"]) in unexplained]
    if not open_places:
        return lost, []
    return lost, [
        f"{describe_places_lost(open_places)}, and no removal_reason says who decided it; {NEXT_STEP}"
    ]


__all__ = ["NEXT_STEP", "batch_places_lost", "describe_places_lost", "places_lost"]
