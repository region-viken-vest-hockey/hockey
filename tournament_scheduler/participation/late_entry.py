"""Project registered-team entry dates onto the planning problem.

A team registered mid-season (``registered_team_additions`` provenance) has no
opportunities before its ``effective_from``. The projection stamps that date on
the matching problem team so the canonical target owner
(:mod:`tournament_scheduler.participation.targets`) can pro-rate. It is a
read-only view; nothing is persisted.
"""

from __future__ import annotations

from typing import Any, Mapping

from tournament_scheduler.participation.targets import LATE_ENTRY_KEY


def project_late_entries_into_problem(
    problem: Mapping[str, Any], schedule: Mapping[str, Any]
) -> dict[str, Any]:
    """Return *problem* with ``entry_effective_from`` stamped on late teams.

    ``schedule`` is the canonical schedule whose verification context holds the
    ``registered_team_additions`` provenance.
    """

    context = schedule.get("verification_context")
    additions = context.get("registered_team_additions") if isinstance(context, Mapping) else None
    entries: dict[tuple[str, str, str], str] = {}
    for addition in additions or []:
        if not isinstance(addition, Mapping) or not addition.get("effective_from"):
            continue
        key = (
            str(addition.get("club") or ""),
            str(addition.get("label") or addition.get("team") or ""),
            str(addition.get("age_group") or ""),
        )
        entries[key] = str(addition["effective_from"])
    if not entries:
        return dict(problem)
    teams = []
    for team in problem.get("teams") or []:
        key = (str(team.get("club") or ""), str(team.get("label") or ""), str(team.get("age_group") or ""))
        teams.append({**team, LATE_ENTRY_KEY: entries[key]} if key in entries else team)
    return {**problem, "teams": teams}


__all__ = ["project_late_entries_into_problem"]
