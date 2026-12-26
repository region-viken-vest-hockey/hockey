"""Human-readable host-club view of ``season booking-status --host-club``.

Pure rendering over the booking-status projection: it adds no rule, status or
classification of its own, so the text can never disagree with ``--json``.
"""

from __future__ import annotations

import argparse
import json
from datetime import date
from typing import Any, Mapping


def _signed(minutes: int) -> str:
    return f"{minutes:+d} min"


def _comparison_line(comparison: Mapping[str, Any]) -> str:
    effective = comparison.get("effective_canonical") or {}
    effective_text = f"{effective.get('date')} {effective.get('start')}-{effective.get('end')}"
    status = comparison.get("status")
    if status == "matches":
        return f"effective canonical {effective_text} | calendar matches"
    observed = comparison.get("observed") or {}
    if status == "no_observed_interval" or not observed:
        return f"effective canonical {effective_text} | calendar: no matched observation"
    observed_text = f"{observed.get('date')} {observed.get('start')}-{observed.get('end')}"
    if status == "not_comparable":
        return f"effective canonical {effective_text} | calendar {observed_text} | not comparable (unparseable time)"
    deltas = f"start {_signed(comparison['start_delta_minutes'])}, end {_signed(comparison['end_delta_minutes'])}"
    if not comparison.get("same_date"):
        deltas = f"different date, {deltas}"
    return f"effective canonical {effective_text} | calendar {observed_text} | differs: {deltas}"


_AUDIT_LABELS = (
    ("confirmed_matching", "confirmed, interval matches"),
    ("accepted_uncheckable", "accepted, calendar uncheckable (not a mismatch)"),
    ("accepted_identity_review", "accepted, no matching event on checkable calendar (review; authority kept)"),
    ("material_mismatch", "material mismatch"),
    ("proposed_interval_correction", "proposed correction (planned, unstated interval disagrees with calendar; not a contradiction)"),
    ("unconfirmed_ambiguous", "needs review: unresolved calendar identity (accepted bookings keep authority)"),
    ("no_calendar_coverage", "no calendar coverage (not proof of absence)"),
    ("explicit_not_booked", "explicitly not booked"),
    ("cancelled_historical", "cancelled/historical (outside active totals)"),
)


def _audit_lines(audit: Mapping[str, Any]) -> list[str]:
    """Render the calendar audit contract from the projection's own buckets."""

    counts = audit.get("counts") or {}
    lines = [f"Calendar audit: {audit.get('active_total', 0)} active"]
    for key, label in _AUDIT_LABELS:
        lines.append(f"  {label}: {counts.get(key, 0)}")
    for detail in audit.get("material_mismatches") or []:
        if not isinstance(detail, Mapping):
            continue
        if detail.get("kind") == "interval_change":
            lines.append(f"  {detail.get('tournament_id')}: {_comparison_line({**detail, 'status': 'differs'})}")
        else:
            lines.append(f"  {detail.get('tournament_id')}: explicit conflict between accepted booking and calendar evidence")
    return lines


# Operator wording for the projection's action. Each one says what the operator
# may or may not do; an accepted booking keeps its authority under every action.
_ACTION_LABELS = {
    "refresh_source": "refresh calendar source; booking stays as recorded",
    "optional_identity_rebind": "optional identity rebind; booking stays booked",
    "explicit_booking_change_approval": "booking change needs explicit approval; no change made",
    "confirm_calendar_interval": "confirm the calendar interval via confirm-calendar-booking; no change made until confirmed",
    "resolve_candidate": "resolve candidate events; no booking change made",
}


def _row_lines(row: Mapping[str, Any], action: str | None = None) -> list[str]:
    lines = [
        f"{row.get('tournament_id')}  {row.get('age_group')}  {row.get('date')} {row.get('start_time')}  {row.get('arena')}",
        f"  state: {row.get('operational_state')} (status {row.get('status')}, authority {row.get('authority') or 'none'})",
    ]
    for source in row.get("calendar_sources") or []:
        age = source.get("age_hours")
        age_text = f"{age:g}h" if age is not None else "unknown"
        lines.append(
            f"  source {source.get('name')}: last scrape {source.get('last_scraped_at') or 'unknown'}, "
            f"age {age_text}, {source.get('freshness_reason')} "
            f"(warning after {source.get('stale_after_hours'):g}h)"
        )
    for message in row.get("calendar_attention") or []:
        lines.append(f"  calendar attention: {message}")
    comparison = row.get("interval_comparison")
    if isinstance(comparison, Mapping):
        lines.append(f"  interval: {_comparison_line(comparison)}")
    classification = row.get("booking_assessment_classification")
    if classification:
        lines.append(f"  assessment: {classification}")
    stale = [str(reason) for reason in row.get("stale_reasons") or []]
    if stale:
        lines.append(f"  stale: {', '.join(stale)}")
    follow_up = [str(reason) for reason in row.get("follow_up_reasons") or []]
    if follow_up:
        lines.append(f"  follow-up: {', '.join(follow_up)}")
    if row.get("completed"):
        lines.append("  already played: no follow-up")
    elif row.get("rejected_booking_evidence"):
        lines.append(f"  rejected evidence: {len(row['rejected_booking_evidence'])} record(s) need resolution")
    accepted = row.get("accepted_evidence")
    if isinstance(accepted, Mapping):
        interval = accepted.get("accepted_interval")
        if isinstance(interval, Mapping):
            interval_text = f"{interval.get('date')} {interval.get('start')}-{interval.get('end')}"
        else:
            interval_text = "unknown interval"
        accepted_on = str(accepted.get("accepted_at") or "")[:10]
        lines.append(
            f"  accepted: {interval_text} by {accepted.get('accepted_by') or 'unknown'} "
            f"on {accepted_on} ({accepted.get('note') or 'no note'})"
        )
    for earlier in row.get("acceptance_history") or []:
        if isinstance(earlier, Mapping):
            reference = earlier.get("reference") or earlier.get("note") or "no reference"
            ended = f" {str(earlier.get('ended_at') or '')[:10]}".rstrip()
            lines.append(
                f"  earlier: {earlier.get('kind')} by {earlier.get('accepted_by') or 'unknown'} "
                f"on {str(earlier.get('accepted_at') or '')[:10]} ({reference}), "
                f"{earlier.get('status')}{ended}"
            )
    if action and action in _ACTION_LABELS:
        lines.append(f"  operator action: {_ACTION_LABELS[action]}")
    return lines


def _scope_line(source_scope: Mapping[str, Any] | None) -> str:
    # An unknown or partial scope is never presented as a complete calendar refresh (#853).
    if source_scope is None:
        return "Source snapshot scope: unknown (cache predates scope recording)"
    missing_sources = source_scope.get("missing_sources") or []
    if source_scope.get("complete") is True and not missing_sources:
        return "Source snapshot scope: complete"
    missing = ", ".join(str(item) for item in missing_sources) or "unrecorded"
    return f"Source snapshot scope: partial, missing sources: {missing}"


def format_host_club_booking_status(report: Mapping[str, Any], source_scope: Mapping[str, Any] | None = None) -> str:
    """Render one host club's booking status and effective-canonical-vs-observed intervals."""

    rows = [row for row in report.get("tournaments") or [] if isinstance(row, Mapping)]
    covered = sum(1 for row in rows if row.get("calendar_covers_window") is True)
    lines = [
        f"Booking status for host club {report.get('host_club')} ({report.get('season')})",
        f"Canonical revision: {report.get('canonical_state_revision')}",
        _scope_line(source_scope),
        f"Calendar window coverage: {covered}/{len(rows)} tournaments fully covered; "
        "absence is proof only where covered.",
        "Read-only projection: no booking, placement or approval was changed.",
        "",
    ]
    if not rows:
        lines.append("No tournaments are hosted by this club.")
    audit = report.get("calendar_audit")
    actions = audit.get("actions") or {} if isinstance(audit, Mapping) else {}
    for row in rows:
        lines.extend(_row_lines(row, actions.get(str(row.get("tournament_id")))))
        lines.append("")
    audit = report.get("calendar_audit")
    if isinstance(audit, Mapping):
        lines.extend(_audit_lines(audit))
        lines.append("")
    unresolved = [event for event in report.get("unresolved_calendar_events") or [] if isinstance(event, Mapping)]
    lines.append(f"Calendar events without one clear tournament match: {len(unresolved)}")
    for event in unresolved:
        lines.append(
            f"  {event.get('date')} {event.get('start')}-{event.get('end')} "
            f"{event.get('title') or '(untitled)'} ({event.get('availability')}; {event.get('reason')})"
        )
    lines.append("")
    counts = report.get("counts") or {}
    lines.append(
        f"Tournaments: {len(rows)} | needs attention: {counts.get('needs_attention', 0)} "
        f"| manual queue: {len(report.get('manual_booking_queue') or [])}"
    )
    return "\n".join(lines)


def print_booking_status(args: argparse.Namespace) -> None:
    """Print the booking-status projection: host-club text, otherwise JSON.

    ``--host-club`` without ``--json`` gives the human-readable view; every other
    invocation keeps the structured JSON it always printed.
    """

    from ..application.canonical_season.store_facade import booking_status_report
    from ..booking.completed_follow_up import without_completed_follow_up

    report = booking_status_report(season=args.season, root=args.root, host_club=args.host_club)
    # Nobody can confirm a day that has passed, so follow-up starts today.
    report = without_completed_follow_up(report, args.as_of or date.today()) or {}
    if args.host_club and not args.json:
        from ..pipeline.source_health import snapshot_scope

        print(format_host_club_booking_status(report, source_scope=snapshot_scope()))
    else:
        print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True))
