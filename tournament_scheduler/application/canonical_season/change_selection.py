"""Find the recorded schedule changes an operator refers to.

A change is named by the request id it was applied under, or by the canonical revision
it started from (the revision a preview was reviewed against). Both are recorded facts;
a revision that no recorded change started from or produced is reported as unknown
instead of being matched to a nearby change.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping

from .change_evidence import CHANGE_EVENTS, EVIDENCE_KEY, EVIDENCE_SCHEMA
from .changes import UNKNOWN_REQUEST_ID, _history_request_id, _index_protections

_BEFORE_REVISION_KEYS = ("before_canonical_revision", "expected_canonical_revision")


@dataclass(frozen=True)
class RecordedChange:
    """One applied schedule change from decision history."""

    index: int
    event: Mapping[str, Any]
    request_id: str

    @property
    def details(self) -> Mapping[str, Any]:
        details = self.event.get("details")
        return details if isinstance(details, Mapping) else {}

    @property
    def evidence(self) -> Mapping[str, Any] | None:
        """The usable evidence, or ``None`` when it is missing, unavailable or unknown."""

        value = self.event.get(EVIDENCE_KEY)
        if not isinstance(value, Mapping) or value.get("schema") != EVIDENCE_SCHEMA or "unavailable" in value:
            return None
        return value

    @property
    def not_checkable_reason(self) -> str:
        value = self.event.get(EVIDENCE_KEY)
        if not isinstance(value, Mapping):
            return "it was applied before change evidence was recorded"
        if value.get("schema") != EVIDENCE_SCHEMA:
            return f"its evidence uses an unsupported format ({value.get('schema')})"
        return f"its evidence could not be recorded when it was applied ({value.get('unavailable')})"

    @property
    def before_revision(self) -> str:
        if self.evidence is not None:
            return str(self.evidence.get("before_revision") or "")
        return next((str(self.details[key]) for key in _BEFORE_REVISION_KEYS if self.details.get(key)), "")

    @property
    def tournament_ids(self) -> list[str]:
        if self.evidence is not None:
            return sorted(self.evidence.get("tournaments") or {})
        for key in ("changed_tournament_ids", "affected_tournament_ids"):
            if self.details.get(key):
                return sorted(str(item) for item in self.details[key])
        single = str(self.event.get("tournament_id") or "")
        return [single] if single else []


@dataclass(frozen=True)
class ChangeSelection:
    """The selected changes, the changes applied after them, and why none was found."""

    selected: list[RecordedChange] = field(default_factory=list)
    later: list[RecordedChange] = field(default_factory=list)
    problem: tuple[str, str] | None = None


def select_changes(
    decisions: Mapping[str, Any],
    current_revision: str,
    *,
    request_id: str | None = None,
    since_revision: str | None = None,
) -> ChangeSelection:
    """Select recorded changes by request id, or every change since one revision."""

    history = [event for event in decisions.get("history") or [] if isinstance(event, Mapping)]
    protections = _index_protections(decisions)
    request_ids = [_known(_history_request_id(event, protections)[0]) for event in history]
    changes = [
        RecordedChange(index, event, request_ids[index])
        for index, event in enumerate(history)
        if event.get("event") in CHANGE_EVENTS
    ]
    if request_id:
        selected = [change for change in changes if change.request_id == request_id]
        if not selected:
            if request_id in request_ids:
                return ChangeSelection(
                    problem=("no_schedule_change", f"request {request_id} is recorded but changed no tournament")
                )
            return ChangeSelection(problem=("unknown_request_id", f"no recorded change has request id {request_id}"))
    else:
        start = _start_of(changes, str(since_revision or ""))
        if start is None:
            if since_revision == current_revision:
                return ChangeSelection(problem=("no_change_since_revision", "nothing was applied since that revision"))
            return ChangeSelection(
                problem=("unknown_revision", f"no recorded change starts from or produced revision {since_revision}")
            )
        selected = changes[start:]
        if not selected:
            return ChangeSelection(
                problem=("no_change_since_revision", "no schedule change was applied since that revision")
            )
    last = selected[-1].index
    return ChangeSelection(selected=selected, later=[change for change in changes if change.index > last])


def _known(request_id: str) -> str:
    return "" if request_id == UNKNOWN_REQUEST_ID else request_id


def _start_of(changes: list[RecordedChange], revision: str) -> int | None:
    if not revision:
        return None
    # The same content can be reached twice; the latest occurrence is the state that
    # an operator who just reviewed it is asking about.
    for position in range(len(changes) - 1, -1, -1):
        change = changes[position]
        if change.evidence is not None and change.evidence.get("after_revision") == revision:
            return position + 1
        if change.before_revision == revision:
            return position
    return None


__all__ = ["ChangeSelection", "RecordedChange", "select_changes"]
