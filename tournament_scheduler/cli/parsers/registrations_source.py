"""Commands that choose where the registered-team list comes from."""

from __future__ import annotations

import argparse

DEFAULT_LIST = "inputs/registrations/registered-teams.csv"


def add_registrations_source_parsers(sub: argparse._SubParsersAction) -> None:
    importer = sub.add_parser("import", help="Replace the registered-team list with the complete list in a CSV file")
    importer.add_argument("source", help="CSV file with club, label and age_group for every team")
    importer.add_argument("--supplied-by", required=True, help="Who supplied the file; a role is enough, and the list may be public")
    importer.add_argument(
        "--take-over", action="store_true",
        help="Let the file replace a list that belongs to SharePoint. SharePoint syncs are then refused",
    )
    source = sub.add_parser("set-source", help="Give the registered-team list back to SharePoint; the teams stay as they are")
    source.add_argument("owner", choices=["sharepoint"], help="The source that may replace the list from now on")
    for parser in (importer, source):
        parser.add_argument("--list", default=DEFAULT_LIST, help=f"The team list to replace (default: {DEFAULT_LIST})")
        mode = parser.add_mutually_exclusive_group(required=True)
        mode.add_argument("--dry-run", action="store_true", help="Show the change and its token; writes nothing")
        mode.add_argument("--apply", action="store_true", help="Save the change that --reviewed-token names")
        parser.add_argument("--reviewed-token", help="Token from the reviewed --dry-run (required for --apply)")
        parser.add_argument("--json", action="store_true", help="Print the result as JSON")
