"""Parser for cancelling one tournament of the canonical season."""

from __future__ import annotations

import argparse


def add_season_cancel_tournament_parser(season_sub: argparse._SubParsersAction) -> None:
    parser = season_sub.add_parser(
        "cancel-tournament",
        help="Cancel one tournament that will not be played: shows what happens, then writes it with --confirm",
    )
    parser.add_argument("--season", required=True, help="Season id, e.g. 2026-2027")
    parser.add_argument("--root", default="season", help="Canonical season-state root (default: season)")
    parser.add_argument("--tournament-id", required=True, help="The tournament to cancel, e.g. rvv-0095")
    parser.add_argument("--reason", required=True, help="Why it is cancelled; the published plan shows this text")
    parser.add_argument("--confirm", metavar="CODE", help="The code from the preview; without it nothing is written")
    parser.add_argument("--actor", default=None, help="Operator identity for provenance")
    parser.add_argument("--request-id", default=None, help="Stable request id (default: cancel-<tournament id>)")
    parser.add_argument("--json", action="store_true", help="Print the result as JSON")
