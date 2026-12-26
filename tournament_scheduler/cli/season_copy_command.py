"""Handler for ``rvv-miniputt season copy-to-store``."""

from __future__ import annotations

import argparse
import json


def _cmd_season_copy_to_store(args: argparse.Namespace) -> int:
    from ..application.canonical_season.season_copy import copy_season

    report = copy_season(args.season, source_root=args.root, destination_root=args.to, dry_run=args.dry_run)
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True))
        return 0
    verb = "Would copy" if args.dry_run else "Copied"
    print(
        f"{verb} season {report['season']} to {args.to}: {report['tournaments']} tournaments, "
        f"{report['history_events']} history events, {report['evidence_files']} evidence files."
    )
    if not args.dry_run:
        print(f"All {report['compared_facts']} compared facts are equal. Revision {report['canonical_revision']}.")
    return 0
