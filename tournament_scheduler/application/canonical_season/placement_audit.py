"""Read-only placement audit: is every placed tournament on ice it may use?

Each placed tournament gets one status:

``PASS``                  no placement finding, or a confirmed booking explains it;
``AUTHORIZED_EXCEPTION``  a finding is covered by a recorded scoped exception;
``REVIEW_REQUIRED``       a finding is possible to accept, but nobody has;
``BLOCKED``               a tournament without an accepted booking sits on known unusable ice.

A confirmed booking is booked reality: it is never reported as ``BLOCKED``. The
audit changes no schedule, decision, booking or lock and feeds no publication
gate; it reads the verifier's findings and does not re-derive them.
"""

from __future__ import annotations

from collections import Counter
from typing import Any, Mapping

from tournament_scheduler.booking.booking_vocabulary import BOOKING_CONFIRMED_BOOKED, BOOKING_MANUALLY_BOOKED, STALE
from tournament_scheduler.booking.calendar_bookings import booking_status_report
from tournament_scheduler.booking.placement_conflicts import FIXED, is_own_booking_event, overlapping_calendar_events
from tournament_scheduler.planning.verification import verify_canonical_candidate
from tournament_scheduler.season.acceptability import (
    CATEGORY_FIXED_BUSY_PLACEMENT,
    CATEGORY_HOST_CONFIRMATION_DEPENDENCY,
    CATEGORY_MANUAL_CALENDAR_PLACEMENT,
    CATEGORY_UNRESOLVED_PLACEMENT_OBLIGATION,
    PROFILE_CATEGORIES,
    operational_placement_profile,
)
from tournament_scheduler.season.placement_exceptions import (
    exact_placement,
    exception_records,
    placement_fingerprint,
    record_covers_rule,
    rule_evidence,
)
from tournament_scheduler.season.state import canonical_state_revision

from .shared import _attributable_blockers, _resolve_plan_problem

PLACEMENT_AUDIT_SCHEMA_VERSION = 1
PASS = "PASS"
AUTHORIZED_EXCEPTION = "AUTHORIZED_EXCEPTION"
REVIEW_REQUIRED = "REVIEW_REQUIRED"
BLOCKED = "BLOCKED"
STATUSES = (PASS, AUTHORIZED_EXCEPTION, REVIEW_REQUIRED, BLOCKED)

OPEN = "open"
AUTHORIZED = "authorized"
EXPLAINED = "explained_by_booking"

IN_USE = "in_use"
NOT_NEEDED = "not_needed"
STALE_EXCEPTION = "stale"
CONFLICT_CHANGED = "calendar_conflict_changed"

_MESSAGES = {
    CATEGORY_FIXED_BUSY_PLACEMENT: "overlaps known fixed_busy time in the host calendar",
    CATEGORY_MANUAL_CALENDAR_PLACEMENT: "the host calendar is not trustworthy, so free ice cannot be verified",
    CATEGORY_UNRESOLVED_PLACEMENT_OBLIGATION: "the planner found no legal slot and left the placement to a person",
    CATEGORY_HOST_CONFIRMATION_DEPENDENCY: "uses a host-controlled interval the host has to confirm",
}
_BOOKED = (BOOKING_CONFIRMED_BOOKED, BOOKING_MANUALLY_BOOKED)


def placement_audit(service: Any, *, season: str) -> dict[str, Any]:
    """Return the placement status of every placed tournament at the current revision."""

    snapshot = service.load(season)
    schedule, decisions = snapshot.schedule, snapshot.decisions
    plan = schedule.get("plan") or {}
    problem = _resolve_plan_problem(schedule, None, decisions) or {}
    verification = verify_canonical_candidate(dict(plan), problem)
    profile = operational_placement_profile(plan, verification)
    bookings = {
        str(row["tournament_id"]): row
        for row in booking_status_report(problem=problem, plan=plan, decisions=decisions)["tournaments"]
    }
    records = exception_records(decisions)
    context = _Context(problem, plan, verification, profile, bookings, records)
    placed = [item for item in plan.get("tournaments") or [] if item.get("id") and not item.get("cancelled")]
    rows = [_audit_row(tournament, context) for tournament in placed]
    exceptions = [_exception_row(record, context) for record in records]
    counts = Counter(row["status"] for row in rows)
    return {
        "schema_version": PLACEMENT_AUDIT_SCHEMA_VERSION,
        "season": season,
        "canonical_state_revision": canonical_state_revision(schedule, decisions),
        "writes_canonical_state": False,
        "affects_publication": False,
        "counts": {status: counts[status] for status in STATUSES},
        "pass_explained_by_booking": sum(row["status"] == PASS and bool(row["findings"]) for row in rows),
        "tournaments": rows,
        "exceptions": exceptions,
        "stale_exception_ids": [row["id"] for row in exceptions if row["state"] == STALE_EXCEPTION],
    }


class _Context:
    """The facts of one revision, shared by every row."""

    def __init__(self, problem, plan, verification, profile, bookings, records) -> None:
        self.problem = problem
        self.plan = plan
        self.verification = verification
        self.bookings = bookings
        self.records = records
        self.rules: dict[str, list[str]] = {}
        for rule in PROFILE_CATEGORIES:
            for tournament_id in profile[rule]:
                self.rules.setdefault(tournament_id, []).append(rule)
        self.placements = {
            str(item["id"]): exact_placement(item, problem)
            for item in plan.get("tournaments") or []
            if item.get("id") and not item.get("cancelled")
        }

    def evidence(self, tournament_id: str) -> dict[str, list[str]]:
        placement, rules = self.placements.get(tournament_id), self.rules.get(tournament_id, [])
        if placement is None:
            return {rule: [] for rule in rules}
        return rule_evidence(tournament_id, placement, rules, self.problem, self.plan)


def _audit_row(tournament: Mapping[str, Any], context: _Context) -> dict[str, Any]:
    tournament_id = str(tournament["id"])
    placement = context.placements[tournament_id]
    booking = context.bookings.get(tournament_id) or {}
    booking_status = str(booking.get("status") or "")
    booked = booking_status in _BOOKED
    evidence = context.evidence(tournament_id)
    findings, used = [], []
    for rule in context.rules.get(tournament_id, []):
        cover = _covering_record(context.records, tournament_id, placement, rule, evidence[rule])
        finding = {"rule": rule, "message": _MESSAGES[rule], "state": OPEN, "conflicts": evidence[rule]}
        if cover is not None:
            finding.update(state=AUTHORIZED, exception_id=cover["id"])
            used.append(cover["id"])
        elif booked and _booking_explains(rule, tournament, placement, context):
            finding["state"] = EXPLAINED
        findings.append(finding)
    hard, _unresolved = _attributable_blockers(context.verification, tournament_id)
    findings += [{"rule": str(item.get("code") or ""), "message": str(item.get("message") or ""), "state": OPEN, "conflicts": []} for item in hard]

    return {
        "tournament_id": tournament_id,
        "status": _status(findings, {str(item.get("code") or "") for item in hard}, booked or booking_status == STALE, _has_changed_conflict(tournament_id, context)),
        "age_group": str(tournament.get("age_group") or ""),
        "placement": placement
        or {field: tournament.get(field) for field in ("date", "start_time", "host_club", "arena")},
        "booking_status": booking_status or None,
        "findings": findings,
        "exception_ids": sorted(set(used)),
    }


def _status(findings: list[dict[str, Any]], hard_codes: set[str], accepted_booking: bool, was_authorized: bool) -> str:
    open_rules = {item["rule"] for item in findings if item["state"] == OPEN}
    if not open_rules:
        return AUTHORIZED_EXCEPTION if any(item["state"] == AUTHORIZED for item in findings) else PASS
    unusable = open_rules & ({CATEGORY_FIXED_BUSY_PLACEMENT} | hard_codes)
    return BLOCKED if unusable and not accepted_booking and not was_authorized else REVIEW_REQUIRED


def _covering_record(records, tournament_id, placement, rule, evidence) -> dict[str, Any] | None:
    if placement is None:
        return None
    fingerprint = placement_fingerprint(tournament_id, placement)
    return next((record for record in records if record_covers_rule(record, fingerprint, rule, evidence)), None)


def _booking_explains(rule: str, tournament: Mapping[str, Any], placement: Mapping[str, Any] | None, context: _Context) -> bool:
    """A confirmed booking settles missing evidence; it does not hide somebody else's event."""

    if rule != CATEGORY_FIXED_BUSY_PLACEMENT:
        return True
    if placement is None:
        return False
    events = overlapping_calendar_events(str(tournament["id"]), placement, context.problem, context.plan, availability=FIXED)
    age_group = str(tournament.get("age_group") or "")
    return bool(events) and all(is_own_booking_event(event, placement, age_group) for event in events)


def _has_changed_conflict(tournament_id: str, context: _Context) -> bool:
    return any(
        CONFLICT_CHANGED in _exception_row(record, context)["reasons"]
        for record in context.records
        if record.get("tournament_id") == tournament_id
    )


def _exception_row(record: Mapping[str, Any], context: _Context) -> dict[str, Any]:
    tournament_id = str(record.get("tournament_id") or "")
    placement = context.placements.get(tournament_id)
    reasons: list[str] = []
    state = NOT_NEEDED
    if tournament_id not in context.placements:
        reasons.append("tournament_not_placed")
    elif placement is None or placement_fingerprint(tournament_id, placement) != record.get("placement_fingerprint"):
        reasons.append("placement_changed")
    else:
        evidence = context.evidence(tournament_id)
        fingerprint = placement_fingerprint(tournament_id, placement)
        relevant = [rule for rule in record.get("rules") or [] if rule in evidence]
        if any(not record_covers_rule(record, fingerprint, rule, evidence[rule]) for rule in relevant):
            reasons.append(CONFLICT_CHANGED)
        elif relevant:
            state = IN_USE
    return {**record, "state": STALE_EXCEPTION if reasons else state, "reasons": reasons}


__all__ = ["AUTHORIZED_EXCEPTION", "BLOCKED", "PASS", "REVIEW_REQUIRED", "STATUSES", "placement_audit"]
