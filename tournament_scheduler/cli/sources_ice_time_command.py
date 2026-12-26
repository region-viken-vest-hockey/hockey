"""Handler for ``rvv-miniputt sources set-ice-time``."""

from __future__ import annotations

import argparse
import json
from collections import Counter
from datetime import date, datetime, timezone
from pathlib import Path


def _cmd_sources_set_ice_time(args: argparse.Namespace) -> int:
    from ..application.ports.common import PortError
    from ..pipeline.manual_ice_time_entry import IceTimeEntry, save_entry

    if args.complete != bool(args.valid_until):
        print("Use --complete and --valid-until together: a confirmed list needs a last valid day.")
        return 2
    try:
        entry = IceTimeEntry(
            club=args.club, file=Path(args.file),
            first_day=date.fromisoformat(args.from_date), last_day=date.fromisoformat(args.to_date),
            entered_by=args.entered_by, captured_at=datetime.now(timezone.utc),
            complete_until=date.fromisoformat(args.valid_until) if args.valid_until else None,
        )
        snapshot, diff = save_entry(entry, Path(args.ice_time_dir), dry_run=args.dry_run)
    except (KeyError, OSError, ValueError, PortError) as exc:
        print(f"The ice times were not saved: {exc.args[0] if isinstance(exc, KeyError) else exc}")
        return 1
    changes = Counter(change.kind.value for change in diff.changes)
    report = {
        "source_id": snapshot.source.source_id, "venue": snapshot.scope.venue_id,
        "completeness": snapshot.completeness.value, "windows": len(snapshot.windows),
        "changes": dict(sorted(changes.items())), "changed": not diff.is_empty,
        "revision": snapshot.revision, "dry_run": args.dry_run,
    }
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True))
        return 0
    verb = "Would save" if args.dry_run else "Saved"
    print(f"{verb} {report['windows']} ice times for {report['venue']} as '{report['source_id']}'.")
    print("Changes: " + (", ".join(f"{count} {kind}" for kind, count in sorted(changes.items())) or "none") + ".")
    if not entry.complete_until:
        print("The list is not confirmed as complete, so planning will not treat the club as available. "
              "Add --complete and --valid-until when it is.")
    return 0
