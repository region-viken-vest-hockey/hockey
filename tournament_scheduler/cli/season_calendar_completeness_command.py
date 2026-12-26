"""CLI transport for the read-only calendar-to-plan completeness audit."""

from __future__ import annotations

import argparse
import contextlib
import json
import sys
from collections import Counter
from datetime import date
from typing import Any, Mapping

from tournament_scheduler.booking.calendar_completeness import AMBIGUOUS, DISPOSITIONS, NOT_CHECKABLE, NOT_RVV, UNMATCHED
from tournament_scheduler.booking.tournament_event_signals import REASON_COMPETITION_LENGTH
from tournament_scheduler.infrastructure.canonical_season_store import SeasonStateError

_LABELS = {
    "matched_to_plan": "Matched to plan",
    AMBIGUOUS: "Ambiguous",
    UNMATCHED: "Unmatched calendar events",
    NOT_RVV: "Not an RVV tournament",
    NOT_CHECKABLE: "Not checkable",
}
_VERDICT_TEXT = {
    "COMPLETE": "every tournament event in the calendars is accounted for by the plan",
    "INCOMPLETE": "calendar events need review before the plan can be called complete",
    "NOT_CHECKABLE": "nothing unexplained was found, but the calendars cannot prove that nothing is missing",
}


def _words(code: str) -> str:
    return str(code).replace("_", " ")


def _source_lines(source: Mapping[str, Any]) -> list[str]:
    scraped = [str(row.get("last_scraped_at") or "unknown")[:16] for row in source["provenance"]]
    ages = [f"{row['age_hours']:.0f}h old" for row in source["provenance"] if row.get("age_hours") is not None]
    evidence = f"scraped {', '.join(scraped) or 'unknown'}" + (f" ({', '.join(ages)})" if ages else "")
    state = "complete" if source["complete"] else "NOT CHECKABLE: " + ", ".join(_words(b) for b in source["blockers"])
    lines = [f"  {source['club']}: {state}; {source['event_count']} events; {evidence}"]
    observed = source.get("observed_window") or {}
    lines.append(
        f"    integrity {source['source_integrity']}, coverage proven: {'yes' if source['coverage_proven'] else 'no'}, "
        f"observed {observed.get('start') or '?'} to {observed.get('end') or '?'}"
    )
    if source["calendar_publishes_tournaments"] is False:
        lines.append("    this calendar does not list tournament bookings, so it cannot reveal a missing one")
    return lines


def _event_lines(row: Mapping[str, Any]) -> list[str]:
    lines = [
        f"  {row['club']} | {row['date']} {row['start']}-{row['end']} | \"{row['title']}\" | {row['event_fingerprint'][:12]}",
        f"    {_words(row['reason'])}",
    ]
    for item in row["tournaments"]:
        cancelled = " (CANCELLED)" if item["tournament_id"] in row["cancelled_tournament_ids"] else ""
        lines.append(
            f"    plan: {item['tournament_id']} {item['age_group']} {item['date']} {item['start_time']}{cancelled}"
        )
    return lines


def render_calendar_completeness(report: Mapping[str, Any]) -> str:
    """Render the operator view: verdict, sources, counts and each exception."""

    if report.get("error"):
        return f"Calendar completeness audit - {report['season']}\nVerdict: {report['status']} - {report['error']}"
    active = [row for row in report["events"] if not row["completed"]]
    lines = [
        f"Calendar completeness audit - {report['season']}",
        f"Verdict: {report['status']} - {_VERDICT_TEXT[report['status']]}",
        f"Evidence: {_words(report['evidence_origin'])}; events before {report['as_of']} do not affect the verdict",
        "",
        "Sources:",
    ]
    for source in report["sources"]:
        lines += _source_lines(source)
    lines += ["", f"Calendar events from {report['as_of']}: {len(active)}"]
    lines += [f"  {_LABELS[name]}: {report['counts'][name]}" for name in DISPOSITIONS]
    past = report["completed_counts"]
    lines.append("  Before that date: " + ", ".join(f"{_LABELS[name].lower()} {past[name]}" for name in DISPOSITIONS))

    for disposition in (UNMATCHED, AMBIGUOUS):
        rows = [row for row in active if row["disposition"] == disposition]
        if rows:
            lines += ["", _LABELS[disposition].upper()]
            for row in rows:
                lines += _event_lines(row)
    usable = {source["club"] for source in report["sources"] if source["events_usable"]}
    unreadable = Counter(row["club"] for row in active if row["disposition"] == NOT_CHECKABLE and row["club"] not in usable)
    unidentified = [row for row in active if row["disposition"] == NOT_CHECKABLE and row["club"] in usable]
    if unreadable or unidentified:
        lines += ["", _LABELS[NOT_CHECKABLE].upper()]
        lines += [f"  {club}: {count} events from a source that is not usable as evidence" for club, count in unreadable.items()]
        for row in unidentified:
            lines += _event_lines(row)
    reviewed = [row for row in active if row["review"]]
    if reviewed:
        lines += ["", "RULED OUT BY REVIEW"]
        for row in reviewed:
            lines += [_event_lines(row)[0], f"    {row['review']['reason']} ({row['review']['actor']})"]
    ruled_out = [row for row in active if row["disposition"] == NOT_RVV and not row["review"]]
    if ruled_out:
        lines += ["", "NOT AN RVV TOURNAMENT (by rule, not by operator review; every title is in --json)"]
        reasons = Counter(row["reason"] for row in ruled_out)
        lines += [f"  {count} {_words(reason)}" for reason, count in reasons.most_common()]
        # The one rule that sets aside a competition title: name each so a person can object.
        competitions = [row for row in ruled_out if row["reason"] == REASON_COMPETITION_LENGTH]
        lines += [f"    {row['club']} {row['date']} {row['start']}-{row['end']} \"{row['title']}\"" for row in competitions]
    return "\n".join(lines)


def _cmd_season_audit_calendar_completeness(args: argparse.Namespace) -> int:
    """Handle ``rvv-miniputt season audit-calendar-completeness``."""

    from ..application.canonical_season.calendars.completeness import (
        calendar_completeness_audit,
        calendar_completeness_failure,
    )
    from ..application.canonical_season_service import CanonicalSeasonService

    try:
        # A scrape reports progress on stdout; keep stdout for the audit itself.
        with contextlib.redirect_stdout(sys.stderr) if args.refresh else contextlib.nullcontext():
            report = calendar_completeness_audit(
                CanonicalSeasonService(root=args.root),
                season=args.season,
                as_of=date.fromisoformat(args.as_of) if args.as_of else None,
                refresh=args.refresh,
                input_path=args.input,
            )
    except (SeasonStateError, OSError, RuntimeError, ValueError) as exc:
        # A failed audit must stay distinguishable from one that found omissions.
        report = calendar_completeness_failure(season=args.season, message=str(exc))
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True))
    else:
        print(render_calendar_completeness(report))
    return int(report["exit_code"])


def _cmd_season_review_calendar_event(args: argparse.Namespace) -> int:
    """Handle ``rvv-miniputt season review-calendar-event``."""

    from ..application.canonical_season.calendars.event_reviews import review_calendar_event
    from ..application.canonical_season_service import CanonicalSeasonService

    result = review_calendar_event(
        CanonicalSeasonService(root=args.root),
        season=args.season,
        event_fingerprint=args.event,
        reason=args.reason,
        actor=args.actor,
        withdraw=args.withdraw,
        expected_revision=args.expected_revision,
        dry_run=args.dry_run,
    )
    print(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True))
    return 0
