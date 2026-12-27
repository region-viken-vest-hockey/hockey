"""CLI transport for recording that a rink is closed, with the tournaments that this hits."""

from __future__ import annotations

import argparse
import json
from typing import Any, Mapping


def render_close_rink(result: Mapping[str, Any]) -> str:
    """Render the closed rink, the tournaments planned there and what to do with them."""

    request = result["request"]
    first, last = request["date_from"], request["date_to"]
    days = first if first == last else f"{first} to {last}"
    state = "Recorded" if result["recorded"] else "Already recorded" if result["already_recorded"] else "Would record"
    lines = [
        f"{state}: {request['arena']} is closed {days}",
        "No tournament can be planned or moved there on those days. Other rinks and the clubs' teams are not affected.",
    ]
    hit = [tournament for conflict in result["conflicts"] for tournament in conflict["tournaments"]]
    if not hit:
        lines.append("No planned tournament is affected.")
    else:
        lines.append(f"{len(hit)} planned tournament(s) must be moved or cancelled:")
        lines += [
            f"  {row['id']} {row['age_group']} {row['date']} {row['start_time'] or 'no time yet'} (host {row['host_club']})"
            for row in hit
        ]
        lines += [
            "Nothing is moved yet. For each one:",
            "  find another day:  season slot-candidates --tournament-id <id>",
            "  or cancel it:      season cancel-tournament --tournament-id <id> --reason \"<why>\"",
        ]
    if result["already_recorded"]:
        lines.append(f"The reason that was given then: {result['reason']}")
    if result["recorded"] or result["already_recorded"]:
        lines.append(f"If the rink opens after all: season release-constraint --constraint-id {result['constraint_id']}")
    else:
        lines.append("Nothing is recorded yet. Run the same command without --dry-run to record it.")
    return "\n".join(lines)


def _cmd_season_close_rink(args: argparse.Namespace) -> int:
    """Handle ``rvv-miniputt season close-rink``."""

    from ..application.canonical_season.rink_closures import close_rink
    from ..application.canonical_season_service import CanonicalSeasonService

    result = close_rink(
        CanonicalSeasonService(root=args.root),
        season=args.season,
        arena=args.arena,
        date_from=args.date_from,
        date_to=args.date_to,
        reason=args.reason,
        actor=args.actor,
        request_id=args.request_id,
        dry_run=args.dry_run,
    )
    print(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True) if args.json else render_close_rink(result))
    return 0
