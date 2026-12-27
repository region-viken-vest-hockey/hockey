"""CLI transport for recording that one team cannot come to one tournament."""

from __future__ import annotations

import argparse
import json
from typing import Any, Mapping

from ..participation.tournament_shape import MIN_TEAMS
from .confirmed_step_text import also_worse_lines


def render_team_absence(result: Mapping[str, Any]) -> str:
    """Render the preview with its confirmation code, or what is left to do."""

    tournament, team = result["tournament"], result["team"]
    what = " ".join(tournament[key] for key in ("id", "age_group", "date", "start_time", "arena") if tournament[key])
    lines = [
        f"{team['label']} {'is taken out of' if result['applied'] else 'cannot come to'} {what} (host {tournament['host_club']})",
        f"  Reason: {result['reason']}",
        f"  These {len(result['teams_that_play'])} teams play: {', '.join(result['teams_that_play'])}",
        "  The games are drawn again for them. Date, time and rink stay the same.",
        f"  {team['label']} stays in {team['age_group']} with {result['tournaments_left']} tournaments this season.",
        *also_worse_lines(result),
    ]
    if result["can_apply"] and len(result["teams_that_play"]) == MIN_TEAMS:
        lines.append(f"  Only {MIN_TEAMS} teams are left. Think about cancelling it: season cancel-tournament")
    if not result["can_apply"]:
        return "\n".join([*lines, "It cannot be done now:", *(f"  - {reason}" for reason in result["blocked_by"])])
    if not result["applied"]:
        return "\n".join([*lines, f"Nothing is changed yet. To do it, run the same command with --confirm {result['confirm']}"])
    return "\n".join([
        *lines,
        "Still to do:",
        f"  - Tell the host {tournament['host_club']} and the teams that the games have changed.",
        "  - Publish the season. Until then the public plan still shows the old games.",
    ])


def _cmd_season_team_absent(args: argparse.Namespace) -> int:
    """Handle ``rvv-miniputt season team-absent``."""

    from ..application.canonical_season.team_absence import record_team_absence
    from ..application.canonical_season_service import CanonicalSeasonService

    result = record_team_absence(
        CanonicalSeasonService(root=args.root),
        season=args.season,
        tournament_id=args.tournament_id,
        team=args.team,
        reason=args.reason,
        confirm=args.confirm,
        actor=args.actor,
        request_id=args.request_id,
    )
    print(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True) if args.json else render_team_absence(result))
    return 0 if result["can_apply"] else 3
