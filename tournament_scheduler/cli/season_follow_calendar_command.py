"""CLI transport for making the plan follow the club calendars."""

from __future__ import annotations

import argparse
import json
from typing import Any, Mapping

_REASONS = {
    "club_time_is_pinned": "the club's stated time is pinned",
    "club_says_not_booked_or_statements_conflict": "the club said it is not booked, or its statements conflict",
    "several_calendar_events_could_be_this_tournament": "several calendar events could be this tournament",
    "calendar_lists_this_age_group_at_another_time_the_same_day": "the calendar lists it at another time the same day",
    "club_moved_this_calendar_event_to_another_date": "the club moved its calendar event to another date",
    "club_renamed_this_calendar_event": "the club renamed its calendar event to something else",
    "another_calendar_event_overlaps": "another calendar event overlaps it",
    "too_little_time_before_the_next_calendar_event": "too little time for the games before the next calendar event",
    "calendar_time_refused": "the calendar time breaks another rule",
}


def render_follow_calendar(result: Mapping[str, Any]) -> str:
    """Render the adjusted tournaments, the ones left for review and the skipped calendars."""

    verb = "Would follow" if result["dry_run"] else "Followed"
    lines = [f"{verb} the club calendars for {result['season']}: {len(result['adjusted'])} tournament(s)"]
    for row in result["adjusted"]:
        planned, calendar = row["planned"], row["calendar"]
        new = f"{calendar['start']}-{calendar['end']}"
        change = f"{planned['start']}-{planned['end']} becomes {new}" if row["time_changed"] else f"{new} confirmed"
        lines.append(f"  {_name(row)}: {change} ({_events(row)})")
        lines += [f"    check: {warning}" for warning in row["warnings"]]
    if result["review"]:
        lines.append("Needs review, not changed:")
    for row in result["review"]:
        reason = _REASONS.get(row["reason"], row["reason"])
        detail = f": {row['detail']}" if row.get("detail") else ""
        lines.append(f"  {_name(row)} {row['planned']['start']}-{row['planned']['end']}: {reason}{detail} ({_events(row)})")
    if result["untrusted_calendars"]:
        lines.append(f"Not followed, calendar not trusted: {', '.join(result['untrusted_calendars'])}")
    return "\n".join(lines)


def _name(row: Mapping[str, Any]) -> str:
    return f"{row['tournament_id']} {row['age_group']} {row['host_club']} {row['date']}"


def _events(row: Mapping[str, Any]) -> str:
    return "; ".join(
        f"'{event['title']}' {'' if event['date'] == row['date'] else event['date'] + ' '}{event['start']}-{event['end']}"
        for event in row["calendar_events"]
    )


def _cmd_season_follow_calendar(args: argparse.Namespace) -> int:
    """Handle ``rvv-miniputt season follow-calendar``."""

    from ..application.canonical_season.calendars.follow_calendar import follow_calendar
    from ..application.canonical_season_service import CanonicalSeasonService

    result = follow_calendar(
        CanonicalSeasonService(root=args.root),
        season=args.season,
        club=args.club,
        actor=args.actor,
        note=args.note,
        dry_run=args.dry_run,
    )
    print(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True) if args.json else render_follow_calendar(result))
    return 0
