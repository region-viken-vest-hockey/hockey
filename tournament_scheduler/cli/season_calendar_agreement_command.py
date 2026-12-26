"""CLI transport for the read-only check that the season and the club calendars agree."""

from __future__ import annotations

import argparse
import contextlib
import json
import sys
from datetime import date
from typing import Any, Mapping

from tournament_scheduler.booking.calendar_agreement import STATUS_AGREES, STATUS_MISMATCH, STATUS_NOT_PROVEN
from tournament_scheduler.infrastructure.canonical_season_store import SeasonStateError

_VERDICT_TEXT = {
    STATUS_AGREES: "every upcoming tournament is in its club calendar, and no calendar tournament is missing",
    STATUS_MISMATCH: "the season and the calendars contradict each other; publishing stops",
    STATUS_NOT_PROVEN: "no contradiction was found, but the calendars could not confirm everything",
}


def _row_lines(row: Mapping[str, Any]) -> list[str]:
    what = " ".join(part for part in (row["id"], row["age_group"], row["club"], row["date"], row["start"]) if part)
    lines = [f"  {what}: {str(row['code']).replace('_', ' ')}"]
    if row["event"]:
        event = row["event"]
        lines.append(f"    calendar: {event['date']} {event['start']}-{event['end']} \"{event['title']}\"")
    if row["changes_published_season"]:
        lines.append("    the published season still shows this tournament as active")
    basis = row["booking_basis"]
    if basis:
        state = "booked" if row["recorded_as_booked"] else "no longer valid"
        source = basis["reference"] or basis["note"] or "no reference"
        lines.append(f"    {state}: {basis['authority'].replace('_', ' ')}, {basis['accepted_at'][:10]}, {source}")
    return lines


def _change_lines(changes: Mapping[str, Any] | None) -> list[str]:
    if changes is None:
        return ["Changes since the last publication: the season has not been published"]
    lines = [
        f"Changes since the last publication: {len(changes['added'])} added, {len(changes['removed'])} removed, "
        f"{len(changes['changed'])} changed; tournaments {changes['published_tournament_count']} -> "
        f"{changes['current_tournament_count']}, cancelled {changes['published_cancelled_count']} -> "
        f"{changes['current_cancelled_count']}"
    ]
    lines += [f"  added {item}" for item in changes["added"]] + [f"  removed {item}" for item in changes["removed"]]
    for tournament_id, fields in changes["changed"].items():
        what = ", ".join(
            name if isinstance(item["before"], list) else f"{name} {item['before']} -> {item['after']}"
            for name, item in fields.items()
        )
        lines.append(f"  {tournament_id}: {what}")
    return lines


def render_calendar_agreement(report: Mapping[str, Any]) -> str:
    """Render the operator view: verdict, counts, mismatches and what could not be checked."""

    lines = [
        f"Season and club calendars - {report['season']}",
        f"Verdict: {report['status']} - {_VERDICT_TEXT[report['status']]}",
        f"Upcoming tournaments found in their club calendar: "
        f"{report['in_calendar_count']} of {report['upcoming_tournament_count']}",
        *_change_lines(report["changes_since_publication"]),
    ]
    if report["clubs_not_fresh"]:
        lines.append("Calendars not read recently; later changes are not checked:")
        lines += [
            f"  {club}: read {str(report['calendars_read'].get(club) or 'unknown')[:16]}"
            for club in report["clubs_not_fresh"]
        ]
    differing = [row for row in report["in_calendar"] if row["time_differs"]]
    if differing:
        lines += ["", "SMALL TIME DIFFERENCES"]
        lines += [
            f"  {row['id']} {row['club']} {row['date']}: planned {row['planned_time']['start']}-{row['planned_time']['end']}, "
            f"calendar {row['event']['start']}-{row['event']['end']}"
            for row in differing
        ]
    for heading, key in (("MISMATCHES", "mismatches"), ("NOT CONFIRMED BY A CALENDAR", "unverified")):
        if report[key]:
            lines += ["", heading]
            for row in report[key]:
                lines += _row_lines(row)
    return "\n".join(lines)


def _cmd_season_calendar_agreement(args: argparse.Namespace) -> int:
    """Handle ``rvv-miniputt season calendar-agreement``."""

    from ..application.canonical_season.calendars.agreement import season_calendar_agreement
    from ..application.canonical_season_service import CanonicalSeasonService

    try:
        # A scrape reports progress on stdout; keep stdout for the report itself.
        with contextlib.redirect_stdout(sys.stderr) if args.refresh else contextlib.nullcontext():
            report = season_calendar_agreement(
                CanonicalSeasonService(root=args.root),
                season=args.season,
                as_of=date.fromisoformat(args.as_of) if args.as_of else None,
                refresh=args.refresh,
                input_path=args.input,
            )
    except (SeasonStateError, OSError, RuntimeError, ValueError) as exc:
        # Exit 1 means a mismatch, so a check that could not run must not use it.
        failure = {"season": args.season, "status": STATUS_NOT_PROVEN, "exit_code": 2, "error": str(exc)}
        print(json.dumps(failure, ensure_ascii=False, indent=2) if args.json else f"Verdict: {STATUS_NOT_PROVEN} - {exc}")
        return 2
    print(
        json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True)
        if args.json
        else render_calendar_agreement(report)
    )
    return int(report["exit_code"])
