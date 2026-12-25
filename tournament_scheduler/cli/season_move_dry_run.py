"""Compact output for ``rvv-miniputt season move --dry-run`` (``--verbose`` keeps the full payload)."""

from __future__ import annotations

import argparse
import json
from typing import Any

from ..application.canonical_season.move_summary import render_move_summary_lines, summarize_move_dry_run
from ..application.canonical_season_service import CanonicalSeasonService
from .placement_exception_input import placement_exceptions_from_args, required_exception_lines


def print_move_dry_run_summary(args: argparse.Namespace, *, problem: dict[str, Any] | None) -> int:
    """Run the move as a read-only dry-run and print its verdict summary as text or JSON."""

    summary = summarize_move_dry_run(
        CanonicalSeasonService(root=args.root),
        season=args.season,
        tournament_id=args.tournament_id,
        date=args.date,
        arena=args.arena,
        host_club=args.host_club,
        start_time=args.start_time,
        actor=args.actor,
        note=args.note,
        problem=problem,
        allow_cross_half=args.allow_cross_half,
        request_id=args.request_id,
        placement_exceptions=placement_exceptions_from_args(args),
        expected_revision=args.expected_revision,
    )
    if args.json:
        print(json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True))
    else:
        for line in render_move_summary_lines(summary):
            print(line)
        for line in required_exception_lines(summary):
            print(line)
    return 0
