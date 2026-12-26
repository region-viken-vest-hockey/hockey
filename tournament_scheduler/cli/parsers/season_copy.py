"""Parser for the one-time copy of a season to another store."""

from __future__ import annotations

import argparse


def add_season_copy_parser(season_sub: argparse._SubParsersAction) -> None:
    parser = season_sub.add_parser(
        "copy-to-store",
        help="Copy one season to a new local store and prove that every fact is equal; the source is not changed",
    )
    parser.add_argument("--season", required=True, help="Season id, e.g. 2026-2027")
    parser.add_argument("--root", default="season", help="Season root to copy from (default: season)")
    parser.add_argument("--to", required=True, help="Directory of the local store; it must not hold the season already")
    parser.add_argument("--dry-run", action="store_true", help="Show what would be copied without writing")
    parser.add_argument("--json", action="store_true", help="Print the copy report as JSON")
