"""CLI transport for the rules-first, read-only slot projection."""
from __future__ import annotations

import argparse

from ..application.canonical_season.slot_search import search_slot_candidates
from ..application.canonical_season_service import CanonicalSeasonService
from ..infrastructure.canonical_season_store import SeasonStateError
from .season_canonical_commands import _console, _emit_json


def cmd_season_slot_candidates(args: argparse.Namespace) -> int:
    try:
        hosts = {}
        for value in args.host:
            host, separator, arena = value.partition("=")
            if not separator or not host.strip() or not arena.strip():
                raise ValueError("--host must be CLUB=ARENA")
            hosts[host.strip()] = arena.strip()
        result = search_slot_candidates(
            CanonicalSeasonService(root=args.root), season=args.season,
            tournament_id=args.tournament_id, hosts=hosts,
            window_start=args.window_start, window_end=args.window_end,
        )
    except (ValueError, SeasonStateError) as exc:
        _console.print(f"[red]✗[/red] {exc}")
        return 2
    if args.json:
        _emit_json(result)
        return 0
    _console.print(f"Slot candidates: {len(result['feasible_slots'])} feasible; revision {result['canonical_state_revision']}")
    _console.print(f"Horizon: {result['search_horizon']}; starts: {result['start_policy']}")
    _console.print(f"Ranking: {result['ranking_policy']}")
    for candidate in result["feasible_slots"]:
        _console.print(f"  feasible: {candidate['date']} {candidate['start_time']} {candidate['arena']} (requires unapprove: {candidate['requires_unapprove']})")
        _console.print(f"    consequences: {candidate['consequences']}")
    _console.print("Calendar windows (a gap alone is not availability):")
    for window in result["windows"]:
        evidence = window["evidence"]
        _console.print(f"  {window['date']} {window['host_club']} {window['free_interval']}: evidence {evidence}")
        for reason in window.get("reasons", []):
            _console.print(f"    {reason['code']}: {reason['message']}")
        for candidate in window["candidates"]:
            _console.print(f"    {candidate['start_time']}: {'feasible' if candidate['feasible'] else 'rejected'}")
            for reason in candidate["reasons"]:
                _console.print(f"      {reason.get('code')}: {reason['message']}")
            if candidate["verdict"]["status"] == "no_change":
                _console.print("      no change: this is the current placement")
    return 0
