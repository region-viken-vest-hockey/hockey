"""Parsers for the changes to one tournament that are previewed and then confirmed with a code."""

from __future__ import annotations

import argparse


def add_season_confirmed_step_parsers(season_sub: argparse._SubParsersAction) -> None:
    cancel = season_sub.add_parser(
        "cancel-tournament",
        help="Cancel one tournament that will not be played: shows what happens, then writes it with --confirm",
    )
    cancel.add_argument("--reason", required=True, help="Why it is cancelled; the published plan shows this text")
    absent = season_sub.add_parser(
        "team-absent",
        help="One team cannot come to one tournament but stays in the season: shows what happens, then writes it with --confirm",
    )
    absent.add_argument("--team", required=True, help="The team that cannot come, as it is named in the tournament")
    absent.add_argument("--reason", required=True, help="Why the team cannot come")
    for parser in (cancel, absent):
        parser.add_argument("--season", required=True, help="Season id, e.g. 2026-2027")
        parser.add_argument("--root", default="season", help="Canonical season-state root (default: season)")
        parser.add_argument("--tournament-id", required=True, help="The tournament, e.g. rvv-0095")
        parser.add_argument("--confirm", metavar="CODE", help="The code from the preview; without it nothing is written")
        parser.add_argument("--actor", default=None, help="Operator identity for provenance")
        parser.add_argument("--request-id", default=None, help="Stable request id (default: made from the change)")
        parser.add_argument("--json", action="store_true", help="Print the result as JSON")
