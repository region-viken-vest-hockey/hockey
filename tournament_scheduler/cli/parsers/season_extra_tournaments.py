"""Parser for ``season extra-tournament-candidates``."""

from __future__ import annotations

from typing import Any


def add_extra_tournament_parser(season_sub: Any) -> None:
    extra = season_sub.add_parser(
        "extra-tournament-candidates",
        help="Read-only solver search for extra tournaments that give teams the tournaments they are missing (never writes)",
    )
    extra.add_argument("--season", required=True, help="Season id, e.g. 2026-2027")
    extra.add_argument("--root", default="season", help="Canonical season-state root (default: season)")
    extra.add_argument("--age-group", default=None, help="Only shortages in this age group")
    extra.add_argument("--host", action="append", default=[], metavar="CLUB", help="Only this host club (repeatable; default: every club)")
    extra.add_argument("--after", default=None, metavar="YYYY-MM-DD", help="Only use days after this date (default: today)")
    extra.add_argument("--max-new", type=int, default=10, help="Most extra tournaments in one proposal (default: 10)")
    extra.add_argument("--max-per-host", type=int, default=3, help="Most extra tournaments at one host (default: 3)")
    extra.add_argument(
        "--rest-days", type=int, default=14,
        help="Fewest days between two tournaments for a team (default: 14; with fewer, a person must accept the shorter rest)")
    extra.add_argument("--window-start", default="09:00", help="Earliest start, not arena opening hours (default: 09:00)")
    extra.add_argument("--window-end", default="20:00", help="Latest end (default: 20:00)")
    extra.add_argument(
        "--include-unconfirmed-hosts", action="store_true",
        help="Also use hosts whose calendar cannot show free ice; each such tournament needs the host's confirmation")
    extra.add_argument("--work", type=float, default=20.0, help="Solver work limit, the same on every machine (default: 20)")
    extra.add_argument("--output", default=None, metavar="PATH", help="Write the proposal as a scenario file for season preview")
    extra.add_argument("--json", action="store_true", help="Print the full result as JSON")


__all__ = ["add_extra_tournament_parser"]
