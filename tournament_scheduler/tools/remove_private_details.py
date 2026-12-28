"""Remove private names and addresses from stored season data, old exports and site pages.

New data is cleaned when it is read, so this is only needed for files written before that, or
after a word is taken off the list of public title words. It can be repeated::

    python -m tournament_scheduler.tools.remove_private_details \\
        [--season 2026-2027] [--files export] [--files <gh-pages checkout>] [--dry-run]

It changes files only. Reviewing, committing and publishing the result stay separate steps, and
what an earlier Git commit holds is not touched.
"""

from __future__ import annotations

import argparse
import json
import sys

from tournament_scheduler.application.canonical_season.private_details import remove_private_details
from tournament_scheduler.application.canonical_season_service import CanonicalSeasonService
from tournament_scheduler.infrastructure.canonical_season_store import DEFAULT_SEASON_ROOT, CanonicalSeasonStore
from tournament_scheduler.pipeline.private_details_files import remove_private_details_from_files


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Remove private names and addresses from files already written")
    parser.add_argument("--season", help="Clean this stored season")
    parser.add_argument("--root", default=str(DEFAULT_SEASON_ROOT), help="Directory that holds the seasons")
    parser.add_argument("--files", action="append", default=[], help="Clean the exports or site pages in this directory")
    parser.add_argument("--dry-run", action="store_true", help="Report what would change and write nothing")
    args = parser.parse_args(argv)
    if not args.season and not args.files:
        parser.error("name a --season, a --files directory, or both")
    report: dict[str, object] = {}
    if args.season:
        service = CanonicalSeasonService(CanonicalSeasonStore(args.root))
        report["season"] = remove_private_details(service, season=args.season, dry_run=args.dry_run)
    for directory in args.files:
        report[directory] = remove_private_details_from_files(directory, dry_run=args.dry_run)
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
