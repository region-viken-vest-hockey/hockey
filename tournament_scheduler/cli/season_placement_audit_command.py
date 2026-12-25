"""CLI transport for the read-only placement audit."""

from __future__ import annotations

import argparse
import json
from typing import Any, Mapping


def render_placement_audit(report: Mapping[str, Any]) -> str:
    """Render the counts, every tournament that is not a plain pass, and stale exceptions."""

    lines = [
        f"Placement audit - {report['season']} (revision {report['canonical_state_revision'][:12]})",
        "Read-only: bookings, locks and publication are not affected",
        *(f"  {status}: {count}" for status, count in report["counts"].items()),
        f"  ({report['pass_explained_by_booking']} of the passes rest on a confirmed booking, not on proven free calendar time)",
    ]
    for status in ("BLOCKED", "REVIEW_REQUIRED", "AUTHORIZED_EXCEPTION"):
        rows = [row for row in report["tournaments"] if row["status"] == status]
        if rows:
            lines += ["", status]
        for row in rows:
            slot = row["placement"]
            lines.append(
                f"  {row['tournament_id']} {row['age_group']} {slot['date']} {slot['start_time']} "
                f"{slot['host_club']} / {slot['arena']} (booking: {row['booking_status'] or 'none'})"
            )
            for finding in row["findings"]:
                conflicts = f" [{', '.join(finding['conflicts'])}]" if finding["conflicts"] else ""
                lines.append(f"    {finding['state']}: {finding['message']}{conflicts}")
    stale = [row for row in report["exceptions"] if row["state"] == "stale"]
    if stale:
        lines += ["", "EXCEPTIONS THAT NO LONGER APPLY (kept for review; they authorize nothing now)"]
        lines += [f"  {row['id']} {row['tournament_id']}: {', '.join(row['reasons'])} - {row['reason']}" for row in stale]
    return "\n".join(lines)


def _cmd_season_audit_placements(args: argparse.Namespace) -> int:
    """Handle ``rvv-miniputt season audit-placements``."""

    from ..application.canonical_season.placement_audit import placement_audit
    from ..application.canonical_season_service import CanonicalSeasonService

    report = placement_audit(CanonicalSeasonService(root=args.root), season=args.season)
    print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) if args.json else render_placement_audit(report))
    return 0
