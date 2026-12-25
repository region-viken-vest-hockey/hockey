"""Parser for the read-only calendar-to-plan completeness audit."""

from __future__ import annotations

import argparse


def _iso_date(value: str) -> str:
    from datetime import date

    try:
        return date.fromisoformat(value).isoformat()
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"expected YYYY-MM-DD, got {value!r}") from exc


def add_season_calendar_completeness_parser(season_sub: argparse._SubParsersAction) -> None:
    parser = season_sub.add_parser(
        "audit-calendar-completeness",
        help=(
            "Read-only check that every tournament event in the club calendars is accounted for by the plan; "
            "exits 0 complete, 1 incomplete, 2 not checkable"
        ),
    )
    parser.add_argument("--season", required=True, help="Season id, e.g. 2026-2027")
    parser.add_argument("--root", default="season", help="Canonical season-state root (default: season)")
    parser.add_argument(
        "--refresh",
        action="store_true",
        help="Force-refresh every configured calendar and audit that scrape without writing canonical state",
    )
    parser.add_argument("--input", default="input.xlsx", help="Workbook with the configured sources (with --refresh)")
    parser.add_argument(
        "--as-of",
        type=_iso_date,
        default=None,
        help="YYYY-MM-DD reference day; earlier events are reported but do not affect the verdict (default: today)",
    )
    parser.add_argument("--json", action="store_true", help="Print the stable audit report as JSON")
