"""CLI transport for cancelling one tournament of the canonical season."""

from __future__ import annotations

import argparse
import json
from typing import Any, Mapping


def render_cancel_tournament(result: Mapping[str, Any]) -> str:
    """Render the preview with its confirmation code, or what is left to do after the cancellation."""

    tournament = result["tournament"]
    what = " ".join(tournament[key] for key in ("id", "age_group", "date", "start_time", "arena") if tournament[key])
    lines = [
        f"{'Cancelled' if result['applied'] else 'Cancel this tournament?'} {what} (host {tournament['host_club']})",
        f"  Reason: {result['reason']}",
        *(["  It was held back until now. This cancels it for good."] if result["was_held_back"] else []),
        "  Teams that were to play:" if result["was_held_back"] else "  Teams that lose this tournament:",
        *(f"    {_team(team)}" for team in result["teams"]),
    ]
    if result["also_worse"]:
        lines.append("  This also gets worse for them:")
        lines += [f"    {row['team']}: {row['text']}" for row in result["also_worse"]]
    if result["approval_withdrawn"]:
        lines.append("  The approval of the tournament is withdrawn.")
    if result["earlier_changes_set_aside"]:
        lines.append("  Earlier agreed changes for this tournament no longer apply:")
        lines += [f"    {_change(item)}" for item in result["earlier_changes_set_aside"]]
    if not result["can_apply"]:
        return "\n".join([*lines, "It cannot be cancelled now:", *(f"  - {reason}" for reason in result["blocked_by"])])
    if not result["applied"]:
        return "\n".join([
            *lines,
            "Be sure before you cancel. The ice may be gone if you want the tournament back later.",
            f"Nothing is changed yet. To cancel it, run the same command with --confirm {result['confirm']}",
        ])
    return "\n".join([
        *lines,
        "Still to do:",
        "  - Tell the teams above. They do not hear it from us automatically.",
        *(f"  - {text}" for text in result["people_to_tell"]),
        "  - Publish the season. Until then the public plan still shows the tournament.",
        "The calendar check shows it as waiting for the club until the club has removed it.",
    ])


def _team(team: Mapping[str, Any]) -> str:
    if team["guest"]:
        return f"{team['label']} (guest)"
    counts = "" if team["after"] in (None, team["before"]) else f" ({team['before']} tournaments this season, now {team['after']})"
    return f"{team['label']}{counts}"


def _change(item: Mapping[str, Any]) -> str:
    kept = f"{str(item['field']).replace('_', ' ')} {item['value']}" if item["field"] else str(item["kind"]).replace("_", " ")
    return " - ".join(str(part) for part in (kept, item["request_id"], item["note"]) if part)


def _cmd_season_cancel_tournament(args: argparse.Namespace) -> int:
    """Handle ``rvv-miniputt season cancel-tournament``."""

    from ..application.canonical_season.cancel_tournament import cancel_tournament
    from ..application.canonical_season_service import CanonicalSeasonService

    result = cancel_tournament(
        CanonicalSeasonService(root=args.root),
        season=args.season,
        tournament_id=args.tournament_id,
        reason=args.reason,
        confirm=args.confirm,
        actor=args.actor,
        request_id=args.request_id,
    )
    print(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True) if args.json else render_cancel_tournament(result))
    return 0 if result["can_apply"] else 3
