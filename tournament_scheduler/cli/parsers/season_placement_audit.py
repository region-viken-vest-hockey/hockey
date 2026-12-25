"""Parser for the read-only placement audit."""

from __future__ import annotations

import argparse


def add_season_placement_audit_parser(season_sub: argparse._SubParsersAction) -> None:
    parser = season_sub.add_parser(
        "audit-placements",
        help=(
            "Read-only status of every placed tournament's ice: PASS, AUTHORIZED_EXCEPTION, REVIEW_REQUIRED or "
            "BLOCKED, plus recorded placement exceptions that no longer apply"
        ),
    )
    parser.add_argument("--season", required=True, help="Season id, e.g. 2026-2027")
    parser.add_argument("--root", default="season", help="Canonical season-state root (default: season)")
    parser.add_argument("--json", action="store_true", help="Print the stable audit report as JSON")
