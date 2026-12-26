"""``rvv-miniputt season extra-tournament-candidates``: where extra tournaments could go.

Discovery only. Preview the proposed scenario with ``season preview --operation batch``, and apply
it as one reviewed ``season batch``.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from ..application.canonical_season.extra_tournament_search import search_extra_tournaments
from ..application.canonical_season_service import CanonicalSeasonService
from ..infrastructure.canonical_season_store import SeasonStateError
from .season_canonical_commands import _console, _emit_json


def _cmd_season_extra_tournament_candidates(args: argparse.Namespace) -> int:
    """Handle ``rvv-miniputt season extra-tournament-candidates``; never writes canonical state."""
    try:
        result = search_extra_tournaments(
            CanonicalSeasonService(root=args.root), season=args.season, after=args.after, age_group=args.age_group,
            hosts=args.host, include_unconfirmed_hosts=args.include_unconfirmed_hosts, max_new=args.max_new,
            max_per_host=args.max_per_host, rest_days=args.rest_days, window_start=args.window_start,
            window_end=args.window_end, work=args.work)
    except ImportError as exc:
        _console.print(f"[red]✗[/red] This search needs the optional solver package (the cpsat extra): {exc}")
        return 2
    except (ValueError, SeasonStateError) as exc:
        _console.print(f"[red]✗[/red] {exc}")
        return 2
    if args.output and result["scenario"]:
        Path(args.output).write_text(json.dumps(result["scenario"], ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if args.json:
        _emit_json(result)
        return 0
    _print(result)
    return 0


def _print(result: dict) -> None:
    _console.print(
        f"{len(result['tournaments'])} extra tournaments for {result['season']}: missing places go from "
        f"{result['missing_before']} to {result['missing_after']} (revision {result['canonical_state_revision']})")
    for item in result["tournaments"]:
        note = ", the host must confirm" if item["needs_host_confirmation"] else ""
        _console.print(
            f"  {item['tournament_id']}: {item['age_group']} at {item['host_club']} {item['date']} "
            f"{item['start_time']}-{item['end_time']}{note}: {', '.join(item['teams'])}")
    if result["hosts_without_evidence"]:
        _console.print(f"  Left out, because their calendar cannot show free ice: {', '.join(result['hosts_without_evidence'])}")
    for blocker in result["review"]["blockers"]:
        _console.print(f"  [red]Refused:[/red] {blocker}")
    if result["review"]["shorter_rest"]:
        _console.print(f"  A person must accept shorter rest for {len(result['review']['shorter_rest'])} teams")
