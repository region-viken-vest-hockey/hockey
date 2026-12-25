"""Parser for making the plan follow the club calendars."""

from __future__ import annotations

import argparse


def add_season_follow_calendar_parser(season_sub: argparse._SubParsersAction) -> None:
    parser = season_sub.add_parser(
        "follow-calendar",
        help=(
            "Adopt the club calendar's time for every tournament that is on a trusted calendar; "
            "refresh-calendars runs this too"
        ),
    )
    parser.add_argument("--season", required=True, help="Season id, e.g. 2026-2027")
    parser.add_argument("--root", default="season", help="Canonical season-state root (default: season)")
    parser.add_argument("--club", default=None, help="Only this canonical host club")
    parser.add_argument("--actor", default=None, help="Operator identity for provenance")
    parser.add_argument("--note", default="", help="Note for decisions history")
    parser.add_argument("--dry-run", action="store_true", help="Show the changes without writing canonical state")
    parser.add_argument("--json", action="store_true", help="Print the result as JSON")
