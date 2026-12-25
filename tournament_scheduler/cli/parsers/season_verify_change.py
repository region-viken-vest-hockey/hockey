"""Parser for the read-only ``season verify-change`` command."""

from __future__ import annotations

import argparse


def add_season_verify_change_parser(season_sub: argparse._SubParsersAction) -> None:
    parser = season_sub.add_parser(
        "verify-change",
        help=(
            "Read-only check of an applied change: did it take effect, which findings did it resolve, introduce or "
            "worsen, and does the season still verify; exits 0 verified, 1 regressed or not verified, 2 not checkable"
        ),
    )
    parser.add_argument("--season", required=True, help="Season id, e.g. 2026-2027")
    parser.add_argument("--root", default="season", help="Canonical season-state root (default: season)")
    selector = parser.add_mutually_exclusive_group(required=True)
    selector.add_argument("--request-id", default=None, help="Request id the change was applied under")
    selector.add_argument(
        "--since-revision",
        default=None,
        help="Canonical revision reviewed before applying; checks every change applied since",
    )
    parser.add_argument(
        "--finding",
        action="append",
        default=None,
        metavar="ID",
        help=(
            "Finding or request-constraint id the change was meant to resolve (repeatable); "
            "a repair's own finding is always included"
        ),
    )
    parser.add_argument("--json", action="store_true", help="Print the canonical-change-verification/1 report as JSON")
