"""Public projection of what one publication changed.

The retained publication evidence (``republish_delta`` and ``decision_changes``)
is the only source of what changed. The immutable published projections on both
sides supply the unchanged facts that make a tournament recognisable (host, age
group, arena and date). Nothing is compared again here.

The result goes to a public website, so it is built from an allowlist: free text
such as notes and cancellation reasons, and all actors, request ids and
fingerprints, are dropped. Known reasons and sources become fixed codes that the
renderer labels.
"""

from __future__ import annotations

import re
from collections import Counter
from typing import Any, Iterable, Mapping

from tournament_scheduler.publication.baseline import participant_parts

_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_TIME_RE = re.compile(r"^\d{2}:\d{2}$")
_TEXT_FACTS = ("arena", "host_club", "age_group")
PUBLIC_FACTS: tuple[str, ...] = ("date", "start_time", "end_time", "duration_minutes", *_TEXT_FACTS)
GUEST_SLOT_STATUSES: tuple[str, ...] = ("open", "filled", "released")

_INTERVAL_FACTS = frozenset({"date", "start_time", "end_time", "duration_minutes"})
_CALENDAR_ASSOCIATION_REASONS = frozenset(
    {"operator_confirmed_calendar_booking_association", "explicit_calendar_booking_association"}
)
# The documented prefix for request ids that record feedback received from a club.
_CLUB_REQUEST_PREFIX = "club-feedback:"
_RETIREMENT = "team_retirement"

SOURCE_CALENDAR = "calendar"
SOURCE_CLUB_REQUEST = "club_request"
SOURCE_TEAM_RETIREMENT = "team_retirement"
FINDING_PLAYING_TIME = "playing_time"


def _mapping(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _rows(value: Any) -> list[Mapping[str, Any]]:
    return [entry for entry in value if isinstance(entry, Mapping)] if isinstance(value, list) else []


def _fact(field: str, value: Any) -> Any:
    """One public fact, or ``None`` when the value does not have the expected form."""

    if field == "duration_minutes":
        return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else None
    if not isinstance(value, str):
        return None
    if field == "date":
        return value if _DATE_RE.match(value) else None
    if field in ("start_time", "end_time"):
        return value if _TIME_RE.match(value) else None
    return value.strip() or None


def _facts(entry: Mapping[str, Any]) -> dict[str, Any]:
    return {field: _fact(field, entry.get(field)) for field in PUBLIC_FACTS}


def _team_name(key: Any) -> str:
    club, label, _age_group = participant_parts(str(key))
    if not label or label.startswith(club):
        return label or club
    return f"{label} ({club})"


def _participant_change(change: Mapping[str, Any]) -> dict[str, list[str]]:
    sides = {
        side: set(change[side]) if isinstance(change.get(side), list) else set() for side in ("before", "after")
    }
    return {
        "joined": sorted(_team_name(key) for key in sides["after"] - sides["before"]),
        "left": sorted(_team_name(key) for key in sides["before"] - sides["after"]),
    }


def _guest_counts(slots: Any) -> dict[str, int]:
    counts = Counter(str(slot.get("status") or "open") for slot in _rows(slots))
    return {status: counts[status] for status in GUEST_SLOT_STATUSES if counts[status]}


def _sources(
    tournament_id: str,
    fields: Mapping[str, Any],
    decision_changes: Mapping[str, Any],
    club_requested: frozenset[str],
) -> list[str]:
    sources: list[str] = []
    if _INTERVAL_FACTS & set(fields):
        for change in _rows(decision_changes.get("booking_changes")):
            if change.get("tournament_id") != tournament_id:
                continue
            known = {entry.get("event_fingerprint") for entry in _rows(change.get("before"))}
            if any(
                entry.get("status") == "confirmed_booked"
                and entry.get("reason") in _CALENDAR_ASSOCIATION_REASONS
                and entry.get("event_fingerprint") not in known
                for entry in _rows(change.get("after"))
            ):
                sources.append(SOURCE_CALENDAR)
                break
    if tournament_id in club_requested:
        sources.append(SOURCE_CLUB_REQUEST)
    if _mapping(fields.get("cancellation_reason")).get("after") == _RETIREMENT:
        sources.append(SOURCE_TEAM_RETIREMENT)
    return sources


def _club_requested(
    decision_changes: Mapping[str, Any], protections: Iterable[Mapping[str, Any]]
) -> frozenset[str]:
    """Tournaments with a protection recorded for this publication on behalf of a club."""

    added = _mapping(decision_changes.get("change_protections")).get("added")
    added_ids = {str(value) for value in added} if isinstance(added, list) else set()
    return frozenset(
        str(entry.get("tournament_id") or "")
        for entry in protections
        if isinstance(entry, Mapping)
        and str(entry.get("id") or "") in added_ids
        and str(entry.get("request_id") or "").startswith(_CLUB_REQUEST_PREFIX)
    )


def _changed_item(
    tournament_id: str, fields: Mapping[str, Any], published: Mapping[str, Any]
) -> dict[str, Any]:
    changes = {str(field): _mapping(change) for field, change in fields.items()}
    after = _facts({**published, **{field: change.get("after") for field, change in changes.items()}})
    before = _facts({**published, **{field: change.get("before") for field, change in changes.items()}})
    event = "changed"
    if "cancelled" in changes:
        event = "cancelled" if changes["cancelled"].get("after") else "restored"
    item: dict[str, Any] = {
        "tournament_id": tournament_id,
        "event": event,
        "before": before,
        "after": after,
        "changed_facts": [field for field in PUBLIC_FACTS if field in changes],
    }
    if "participants" in changes:
        item["participants"] = _participant_change(changes["participants"])
    if "guest_slots" in changes:
        item["guest_slots"] = {
            side: _guest_counts(changes["guest_slots"].get(side)) for side in ("before", "after")
        }
    if "cancellation_reason" in changes and "cancelled" not in changes:
        item["cancellation_updated"] = True
    return item


def public_publication_changes(
    record: Mapping[str, Any],
    *,
    before: Mapping[str, Mapping[str, Any]],
    after: Mapping[str, Mapping[str, Any]],
    protections: Iterable[Mapping[str, Any]] = (),
    playing_time_findings: Iterable[str] = (),
) -> dict[str, Any] | None:
    """Return the public change list of one publication, or ``None`` without a trustworthy delta.

    *record* is a publication evidence record. *before* and *after* are the published
    projections on each side, keyed by tournament id. *playing_time_findings* names
    the tournaments that canonical verification retained a playing-time shortfall for.
    """

    republish_delta = record.get("republish_delta")
    if republish_delta is None and not record.get("previous_publication"):
        return {"first_publication": True, "compared_with": "", "items": []}
    delta = _mapping(_mapping(republish_delta).get("delta"))
    added, removed = delta.get("added_tournament_ids"), delta.get("removed_tournament_ids")
    field_changes = delta.get("field_changes")
    if not (isinstance(added, list) and isinstance(removed, list) and isinstance(field_changes, list)):
        return None
    if delta.get("schema_errors"):
        return None

    items: list[dict[str, Any]] = [
        {"tournament_id": str(tid), "event": "added", "before": None, "after": _facts(_mapping(after.get(str(tid))))}
        for tid in added
    ]
    items += [
        {"tournament_id": str(tid), "event": "removed", "before": _facts(_mapping(before.get(str(tid)))), "after": None}
        for tid in removed
    ]
    decision_changes = _mapping(record.get("decision_changes"))
    club_requested = _club_requested(decision_changes, protections)
    findings = {str(value) for value in playing_time_findings}
    for change in _rows(field_changes):
        tournament_id = str(change.get("tournament_id") or "")
        fields = _mapping(change.get("fields"))
        # Fields outside the delta are equal on both sides, so either projection supplies them.
        published = _mapping(after.get(tournament_id) or before.get(tournament_id))
        item = _changed_item(tournament_id, fields, published)
        item["sources"] = _sources(tournament_id, fields, decision_changes, club_requested)
        if tournament_id in findings and _INTERVAL_FACTS & set(fields):
            item["findings"] = [FINDING_PLAYING_TIME]
        items.append(item)

    def _order(item: Mapping[str, Any]) -> tuple[str, str, str]:
        facts = item["after"] or item["before"] or {}
        return (facts.get("date") or "9999", facts.get("start_time") or "", item["tournament_id"])

    return {
        "first_publication": False,
        "compared_with": str(_mapping(record.get("previous_publication")).get("published_at") or ""),
        "items": sorted(items, key=_order),
    }


__all__ = [
    "FINDING_PLAYING_TIME",
    "GUEST_SLOT_STATUSES",
    "PUBLIC_FACTS",
    "SOURCE_CALENDAR",
    "SOURCE_CLUB_REQUEST",
    "SOURCE_TEAM_RETIREMENT",
    "public_publication_changes",
]
