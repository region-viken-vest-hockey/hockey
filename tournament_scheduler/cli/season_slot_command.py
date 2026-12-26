"""CLI transport for the rules-first, read-only slot projection."""

from __future__ import annotations

import argparse
from datetime import date

from ..application.canonical_season.slot_search import search_slot_candidates
from ..application.canonical_season_service import CanonicalSeasonService
from ..infrastructure.canonical_season_store import SeasonStateError
from .season_canonical_commands import _console, _emit_json
from .season_slot_render import render_slot_lines


def parse_hosts(values: list[str]) -> list[tuple[str, str]]:
    pairs = []
    for value in values:
        club, separator, arena = value.partition("=")
        if not separator or not club.strip() or not arena.strip():
            raise ValueError("--host must be CLUB=ARENA")
        pairs.append((club.strip(), arena.strip()))
    return pairs


def cmd_season_slot_candidates(args: argparse.Namespace) -> int:
    try:
        result = search_slot_candidates(
            CanonicalSeasonService(root=args.root), season=args.season, tournament_id=args.tournament_id,
            hosts=parse_hosts(args.host), window_start=args.window_start, window_end=args.window_end,
            allow_cross_half=args.allow_cross_half, as_of=args.as_of or date.today(),
        )
    except (ValueError, SeasonStateError) as exc:
        _console.print(f"[red]✗[/red] {exc}")
        return 2
    if args.json:
        _emit_json(result)
    else:
        for line in render_slot_lines(result):
            _console.print(line, markup=False, highlight=False)
    return 0
