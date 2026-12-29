"""``rvv-miniputt season shortage-candidates``: roster changes for teams with too few tournaments.

Discovery only. Apply the proposed changes as one reviewed ``season batch``.
"""

from __future__ import annotations

import argparse

from ..application.canonical_season.shortage_search import search_shortage_changes
from ..application.canonical_season_service import CanonicalSeasonService
from ..infrastructure.canonical_season_store import SeasonStateError
from .season_canonical_commands import _console, _emit_json


def _cmd_season_shortage_candidates(args: argparse.Namespace) -> int:
    """Handle ``rvv-miniputt season shortage-candidates``; never writes canonical state."""
    try:
        result = search_shortage_changes(
            CanonicalSeasonService(root=args.root), season=args.season, after=args.after, club=args.club,
            age_group=args.age_group, skip_tournament_ids=args.skip_tournament_ids, max_changes=args.max_changes)
    except (ValueError, SeasonStateError) as exc:
        _console.print(f"[red]✗[/red] {exc}")
        return 2
    if args.json:
        _emit_json(result)
        return 0
    counts = ", ".join(f"{count} {status}" for status, count in result["counts"].items()) or "none"
    _console.print(f"shortages for {args.season}: {counts} (revision {result['canonical_state_revision']})")
    if result["finished_shortage_count"]:
        _console.print(f"  {result['finished_shortage_count']} more are from a period that is over. "
                       "Nothing can be done about them.")
    for operation in result["changes"]:
        leaves = f", {operation['remove_team']} leaves" if "remove_team" in operation else ""
        _console.print(f"  {operation['tournament_id']}: {operation['add_team']} joins{leaves}")
    if any("remove_team" in operation for operation in result["changes"]):
        _console.print("  In a published season, ask the operator to approve each team that leaves, and give the answer as its removal_reason.")
    for row in result["shortages"]:
        if row["missing_after"]:
            _console.print(f"  {row['club']} {row['age_group']} {row['scope']}: {row['missing_after']} missing. "
                           f"{row['explanation']}")
    return 0
