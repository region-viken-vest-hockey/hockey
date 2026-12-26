"""Revision-bound booking report with canonical (not pipeline-cache) provenance."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Mapping, Sequence

from tournament_scheduler.booking.calendar_bookings import booking_status_report as build_report
from tournament_scheduler.booking.calendar_evidence import club_calendar_evidence_diagnostic
from tournament_scheduler.booking.calendar_observations import calendar_evidence_change_diagnostic
from tournament_scheduler.booking.evidence_freshness import evidence_freshness
from tournament_scheduler.clubs.registry import club_for_source_name
from tournament_scheduler.season.state import canonical_state_revision

from ..shared import _resolve_plan_problem


def _source_rows(context: Mapping[str, Any], club: str, *, now: datetime) -> list[dict[str, Any]]:
    evidence = context.get("calendar_evidence") or {}
    policy = evidence.get("source_policy") or context.get("source_policy") or {}
    sources = evidence.get("sources") or []
    configured = policy.get("sources") or sources
    rows = []
    for source in configured:
        name = str(source.get("name") or "")
        if (source.get("club") or club_for_source_name(name) or name) != club:
            continue
        # Full identity matters: two configured rows may share a source name.
        observed = next((item for item in sources if all(
            str(item.get(key) or "") == str(source.get(key) or "")
            for key in ("name", "type", "url")
        )), {})
        rows.append({
            "name": name, "type": source.get("type"), "url": source.get("url"),
            "in_canonical_evidence": bool(observed),
            **evidence_freshness(observed.get("fetched_at"), now=now),
        })
    return rows


calendar_source_rows = _source_rows


def source_attention(rows: Sequence[Mapping[str, Any]]) -> list[str]:
    """Advisory provenance/age messages shared by booking-status and slot discovery."""

    messages = []
    if not rows:
        messages.append("Canonical per-source scrape provenance is unavailable (age unknown)")
    for source in rows:
        if not source["in_canonical_evidence"]:
            messages.append(f"{source['name']}: configured source missing from canonical snapshot")
        if source["freshness_reason"] != "fresh":
            messages.append(f"{source['name']}: {source['freshness_reason']}")
    return messages


def _attention(row: Mapping[str, Any], problem: Mapping[str, Any], club: str) -> list[str]:
    messages = []
    status = (problem.get("club_calendar_status") or {}).get(club, "missing")
    if status != "known":
        messages.append(f"Calendar source status: {status}; not proof of absence")
    fabricated = club_calendar_evidence_diagnostic(problem, club)
    if fabricated:
        messages.append(f"Untrusted normalized calendar evidence: {fabricated}")
    detail = (problem.get("club_source_integrity_details") or {}).get(club) or {}
    messages.extend(str(reason) for reason in detail.get("reasons") or [])
    if row.get("calendar_covers_window") is False:
        comparison = row.get("interval_comparison") or {}
        if comparison.get("observed"):
            messages.append("Calendar event found; the calendar does not prove what else is free in this window")
        else:
            messages.append("Calendar does not cover this tournament window; not proof of absence")
    reasons = set(row.get("stale_reasons") or []) | set(row.get("follow_up_reasons") or [])
    if "calendar_evidence_changed" in reasons:
        record = row.get("calendar_evidence") or row.get("evidence") or {}
        cause = calendar_evidence_change_diagnostic(record, problem=problem, club=club)
        message = "Calendar evidence changed since the recorded check"
        messages.append(f"{message}: {cause}" if cause else message)
    return messages


def booking_status_report(service, *, season: str, problem: dict[str, Any] | None = None, host_club: str | None = None) -> dict[str, Any]:
    now = datetime.now(timezone.utc)
    snapshot = service.load(season)
    resolved = _resolve_plan_problem(snapshot.schedule, problem, snapshot.decisions) or {}
    report = build_report(problem=resolved, plan=snapshot.schedule.get("plan") or {}, decisions=snapshot.decisions, host_club=host_club)
    context = snapshot.schedule.get("verification_context") or {}
    for row in report["tournaments"]:
        club = str(row.get("host_club") or "")
        row["calendar_sources"] = _source_rows(context, club, now=now)
        row["calendar_attention"] = _attention(row, resolved, club)
        row["calendar_attention"].extend(source_attention(row["calendar_sources"]))
        # Advisory freshness does not invalidate accepted authority or alter the
        # domain needs_attention counts/audit buckets and publication policy.
    report["season"] = season
    report["canonical_state_revision"] = canonical_state_revision(snapshot.schedule, snapshot.decisions)
    return report
