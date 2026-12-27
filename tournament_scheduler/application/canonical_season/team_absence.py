"""Record that one team cannot come to one tournament, in one step with one confirmation.

The team stays in its age group and keeps its other tournaments. The others play without it, and
its place may stay empty. A team that has left for the season is retired or withdrawn instead.
"""

from __future__ import annotations

from typing import Any

from tournament_scheduler.infrastructure.canonical_season_store import SeasonStateError
from tournament_scheduler.participation.tournament_shape import MIN_TEAMS

from .confirmed_step import confirmed_step, tournament_facts, tournament_in


def record_team_absence(
    service: Any,
    *,
    season: str,
    tournament_id: str,
    team: str,
    reason: str,
    confirm: str | None = None,
    actor: str | None = None,
    request_id: str | None = None,
) -> dict[str, Any]:
    """Preview the tournament without the team, or write it when *confirm* is the preview's code."""

    if not (reason := reason.strip()):
        raise SeasonStateError("Say why the team cannot come, so that it can be explained later")
    snapshot = service.load(season)
    tournament = tournament_in(snapshot.schedule["plan"], tournament_id)
    report, outcome = confirmed_step(
        service,
        season=season,
        operation={"op": "remove_participant", "tournament_id": tournament_id, "remove_team": team, "absent": True},
        reason=reason,
        confirm=confirm,
        actor=actor,
        request_id=request_id or f"absent-{tournament_id}-{team.casefold().replace(' ', '-')}",
    )
    removed = report["removals"][0]["removed_team"]
    after = next(iter(report["removed_team_consequences"].values()), {}).get("after") or {}
    playing = [str(row.get("label") or "") for row in tournament.get("teams") or [] if row.get("label") != removed["label"]]
    if len(playing) < MIN_TEAMS:
        outcome["blocked_by"] = ["There is no game to play without this team. Cancel the tournament instead"]
    return {
        **outcome,
        "tournament": tournament_facts(tournament),
        "team": removed,
        "tournaments_left": after.get("tournament_count"),
        "teams_that_play": playing,
    }


__all__ = ["record_team_absence"]
