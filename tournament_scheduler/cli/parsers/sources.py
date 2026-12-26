"""Calendar source health commands: status, sources and calendars."""

from __future__ import annotations

import argparse


def add_source_health_parsers(sub: argparse._SubParsersAction) -> None:
    # status
    status = sub.add_parser("status", help="Show checkpoint/log status for the pipeline work directory")
    status.add_argument(
        "--work-dir",
        default=".pipeline",
        help="Pipeline work directory (default: .pipeline)",
    )
    status.add_argument(
        "--json",
        action="store_true",
        help="Print the AI-operator run manifest as JSON instead of the human-readable summary",
    )

    # sources
    sources = sub.add_parser("sources", help="Calendar source health commands")
    sources_sub = sources.add_subparsers(dest="sources_command")
    sources_status = sources_sub.add_parser(
        "status",
        help="Show per-source health: reachability, event counts, cache age, and suggested recovery actions",
    )
    sources_status.add_argument(
        "--work-dir",
        default=".pipeline",
        help="Pipeline work directory (default: .pipeline)",
    )
    sources_status.add_argument(
        "--json",
        action="store_true",
        help="Print source health as a JSON array of capability results instead of a human-readable summary",
    )

    ice_time = sources_sub.add_parser(
        "set-ice-time",
        help="Save a club's ice times from a CSV/XLSX file, for a source of type manual_ice_time",
    )
    ice_time.add_argument("--club", required=True, help="Club name, e.g. Skien")
    ice_time.add_argument("--file", required=True, help="CSV or XLSX with columns date,start,end and optionally kind,venue_id")
    ice_time.add_argument("--from", dest="from_date", required=True, help="First day the list covers (YYYY-MM-DD)")
    ice_time.add_argument("--to", dest="to_date", required=True, help="Last day the list covers (YYYY-MM-DD)")
    ice_time.add_argument("--entered-by", required=True, help="Who vouches for the list")
    ice_time.add_argument(
        "--complete", action="store_true",
        help="Confirm that the list holds all ice the club offers in the period; everything else is then unavailable",
    )
    ice_time.add_argument("--valid-until", help="Last day the confirmation is valid (YYYY-MM-DD); required with --complete")
    ice_time.add_argument("--ice-time-dir", default="ice_time", help="Directory of saved ice times (default: ice_time)")
    ice_time.add_argument("--dry-run", action="store_true", help="Check the file and show the changes without saving")
    ice_time.add_argument("--json", action="store_true", help="Print the result as JSON")

    # calendars
    cal = sub.add_parser("calendars", help="Calendar viewer commands")
    cal.add_argument(
        "--refresh",
        action="store_true",
        help="Force full re-scrape: clear all caches, re-scrape, regenerate HTML",
    )
    cal.add_argument(
        "--work-dir",
        default=".pipeline",
        help="Pipeline work directory (default: .pipeline)",
    )
