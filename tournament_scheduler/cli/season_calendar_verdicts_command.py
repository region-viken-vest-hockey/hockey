"""CLI transport for judging whether a changed calendar event is a planned tournament."""

from __future__ import annotations

import argparse
import json
from datetime import date
from pathlib import Path
from typing import Any, Mapping


def render_questions(report: Mapping[str, Any]) -> str:
    lines = [f"Calendar events to judge - {report['season']}: {report['open_count']} open case(s)"]
    for case in report["cases"]:
        item = case["tournament"]
        lines.append(
            f"  {item['tournament_id']} {item['age_group']} {item['host_club']} {item['date']} "
            f"{item['start']}-{item['end']}: {case['outcome'].replace('_', ' ')}"
        )
        for event in case["candidates"]:
            verdict = event["verdict"]
            answer = f"{verdict['verdict'].replace('_', ' ')} ({verdict['judged_by']}): {verdict['reason']}" if verdict else "open"
            lines.append(f"    {event['date']} {event['start']}-{event['end']} \"{event['title']}\": {answer}")
    if report["open_count"]:
        lines.append("Use --json for the facts and the basis that each verdict must repeat.")
    return "\n".join(lines)


def _cmd_season_judge_calendar_events(args: argparse.Namespace) -> int:
    """Handle ``rvv-miniputt season judge-calendar-events``."""

    from ..application.canonical_season.calendars.event_verdicts import calendar_questions, record_calendar_verdicts
    from ..application.canonical_season_service import CanonicalSeasonService
    from ..infrastructure.canonical_season_store import SeasonStateError
    from .season_follow_calendar_command import render_follow_calendar

    service = CanonicalSeasonService(root=args.root)
    as_of = date.fromisoformat(args.as_of) if args.as_of else None
    if not args.verdicts:
        result = calendar_questions(service, season=args.season, as_of=as_of)
        print(json.dumps(result, ensure_ascii=False, indent=2) if args.json else render_questions(result))
        return 0
    try:
        payload = json.loads(Path(args.verdicts).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise SeasonStateError(f"Cannot read the verdicts in {args.verdicts}: {exc}") from exc
    verdicts = payload.get("verdicts") if isinstance(payload, dict) else payload
    if not isinstance(verdicts, list):
        raise SeasonStateError("The verdicts file must hold a list of verdicts")
    result = record_calendar_verdicts(
        service, season=args.season, verdicts=verdicts, judged_by=args.judged_by or "", actor=args.actor, as_of=as_of,
        dry_run=args.dry_run,
    )
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True))
        return 0
    print(f"{'Would record' if args.dry_run else 'Recorded'} {len(result['recorded'])} verdict(s)")
    if result["followed_calendar"] is not None:
        print(render_follow_calendar(result["followed_calendar"]))
    return 0


__all__ = ["render_questions"]
