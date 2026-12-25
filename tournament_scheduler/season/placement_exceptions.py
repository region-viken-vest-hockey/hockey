"""Scoped operator exceptions for one exact no-go placement.

An exception is a durable operator decision that one tournament may occupy one
exact slot (date, interval, host, arena) although named placement rules object.
It authorizes nothing else: another tournament, slot, duration or rule needs its
own exception. It is separate from booking confirmation, which records that a
club booked the ice, and is stored with the other canonical decisions.

Only an operator-supplied specification creates a record. Search, repair
discovery and audits read these facts but never create or apply one.
"""

from __future__ import annotations

from typing import Any, Iterable, Mapping

from tournament_scheduler.booking.placement_conflicts import FIXED, MOVABLE, exact_placement, overlapping_calendar_events
from tournament_scheduler.pipeline.fingerprints import stable_payload_sha256
from tournament_scheduler.season.acceptability import (
    CATEGORY_FIXED_BUSY_PLACEMENT,
    CATEGORY_HOST_CONFIRMATION_DEPENDENCY,
    PROFILE_CATEGORIES,
)
from tournament_scheduler.season.state import PLACEMENT_EXCEPTIONS_KEY

ACTIVE = "active"
RECORD_TYPE = "scoped_placement_exception"
PLACEMENT_FIELDS = ("date", "start_time", "end_time", "minutes", "host_club", "arena")
_SPEC_KEYS = {
    "tournament": "tournament_id",
    "date": "date",
    "start": "start_time",
    "minutes": "minutes",
    "host": "host_club",
    "arena": "arena",
    "rules": "rules",
    "reviewed": "reviewed_revision",
}
_CALENDAR_RULES = {CATEGORY_FIXED_BUSY_PLACEMENT: FIXED, CATEGORY_HOST_CONFIRMATION_DEPENDENCY: MOVABLE}


class PlacementExceptionError(ValueError):
    """An operator-supplied exception specification is incomplete or malformed."""


def placement_fingerprint(tournament_id: str, placement: Mapping[str, Any]) -> str:
    """Identity of one tournament on one exact slot, including its duration."""

    return stable_payload_sha256(
        {"tournament_id": str(tournament_id), **{field: placement.get(field) for field in PLACEMENT_FIELDS}}
    )


def format_specification(tournament_id: str, placement: Mapping[str, Any], rules: Iterable[str], revision: str) -> str:
    """Return the exact text an operator passes back to authorize this placement."""

    values = {**placement, "tournament_id": tournament_id, "rules": ",".join(rules), "reviewed_revision": revision}
    return ";".join(f"{key}={values[field]}" for key, field in _SPEC_KEYS.items())


def parse_specification(text: str, *, reason: str, source: str) -> dict[str, Any]:
    """Parse one specification produced by :func:`format_specification`."""

    parsed: dict[str, Any] = {}
    for part in str(text).split(";"):
        key, separator, value = part.partition("=")
        field = _SPEC_KEYS.get(key.strip())
        if not separator or field is None or field in parsed:
            raise PlacementExceptionError(f"invalid placement exception part {part!r}; copy the value from the preview")
        parsed[field] = value.strip()
    return normalize_request({**parsed, "reason": reason, "source": source})


def normalize_request(raw: Mapping[str, Any]) -> dict[str, Any]:
    """Validate one supplied exception; every scoping fact is required."""

    if not isinstance(raw, Mapping):
        raise PlacementExceptionError("a placement exception must name its exact scope")
    rules = raw.get("rules") or []
    rule_ids = sorted({str(rule).strip() for rule in (rules.split(",") if isinstance(rules, str) else rules)} - {""})
    unknown = [rule for rule in rule_ids if rule not in PROFILE_CATEGORIES]
    if unknown:
        raise PlacementExceptionError(f"unknown placement rule {', '.join(unknown)}")
    request = {field: str(raw.get(field) or "").strip() for field in (*_SPEC_KEYS.values(), "reason", "source")}
    missing = [field for field, value in request.items() if not value]
    if missing or not rule_ids:
        raise PlacementExceptionError(f"a placement exception needs {', '.join(missing or ['rules'])}")
    if not request["minutes"].isdigit() or int(request["minutes"]) <= 0:
        raise PlacementExceptionError(f"invalid placement exception minutes {request['minutes']!r}")
    return {**request, "minutes": int(request["minutes"]), "rules": rule_ids}


def rule_evidence(
    tournament_id: str,
    placement: Mapping[str, Any],
    rules: Iterable[str],
    problem: Mapping[str, Any] | None,
    plan: Mapping[str, Any] | None,
) -> dict[str, list[str]]:
    """Return the overlapped calendar intervals behind each named rule (empty when it has none)."""

    evidence: dict[str, list[str]] = {}
    for rule in rules:
        availability = _CALENDAR_RULES.get(rule)
        events = (
            overlapping_calendar_events(tournament_id, placement, problem, plan, availability=availability)
            if availability is not None
            else []
        )
        evidence[rule] = sorted({f"{event['start']}-{event['end']}" for event in events})
    return evidence


def new_exception_record(
    request: Mapping[str, Any],
    placement: Mapping[str, Any],
    evidence: Mapping[str, list[str]],
    *,
    actor: str,
    request_id: str,
    now: str,
) -> dict[str, Any]:
    """Build the durable record for one matched operator request."""

    tournament_id = str(request["tournament_id"])
    fingerprint = placement_fingerprint(tournament_id, placement)
    identity = stable_payload_sha256(
        {"placement": fingerprint, "rules": request["rules"], "evidence": evidence, "revision": request["reviewed_revision"]}
    )
    return {
        "id": f"placement-exception:{identity[:16]}",
        "type": RECORD_TYPE,
        "status": ACTIVE,
        "tournament_id": tournament_id,
        "placement": {field: placement[field] for field in PLACEMENT_FIELDS},
        "placement_fingerprint": fingerprint,
        "rules": list(request["rules"]),
        "evidence": {rule: list(evidence.get(rule) or []) for rule in request["rules"]},
        "actor": actor,
        "reason": request["reason"],
        "source": request["source"],
        "request_id": request_id,
        "reviewed_revision": request["reviewed_revision"],
        "created_at": now,
    }


def exception_records(decisions: Mapping[str, Any] | None) -> list[dict[str, Any]]:
    """Return the active durable exceptions, in recorded order."""

    return [
        dict(record)
        for record in (decisions or {}).get(PLACEMENT_EXCEPTIONS_KEY) or []
        if isinstance(record, Mapping) and str(record.get("status") or ACTIVE) == ACTIVE
    ]


def record_covers_rule(record: Mapping[str, Any], fingerprint: str, rule: str, evidence: Iterable[str]) -> bool:
    """Whether a durable exception still authorizes *rule* for this exact placement and conflict.

    The fingerprint is recomputed from the stored placement, so an edited record
    cannot claim another slot. A conflict the operator never saw is not covered.
    """

    stored = placement_fingerprint(str(record.get("tournament_id") or ""), record.get("placement") or {})
    accepted = set((record.get("evidence") or {}).get(rule) or [])
    return stored == fingerprint and rule in (record.get("rules") or []) and set(evidence) <= accepted


def append_exception_records(decisions: dict[str, Any], records: Iterable[Mapping[str, Any]]) -> None:
    """Append new records copy-on-write; an identical decision is not duplicated."""

    existing = list(decisions.get(PLACEMENT_EXCEPTIONS_KEY) or [])
    known = {str(record.get("id")) for record in existing}
    added = [dict(record) for record in records if str(record.get("id")) not in known]
    if added:
        decisions[PLACEMENT_EXCEPTIONS_KEY] = existing + added


__all__ = [
    "PlacementExceptionError",
    "append_exception_records",
    "exact_placement",
    "exception_records",
    "format_specification",
    "new_exception_record",
    "normalize_request",
    "parse_specification",
    "placement_fingerprint",
    "record_covers_rule",
    "rule_evidence",
]
