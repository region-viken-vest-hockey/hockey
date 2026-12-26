"""Accepted calendar-event ownership, read in both directions for the completeness audit."""

from __future__ import annotations

from collections import defaultdict
from typing import Any

from tournament_scheduler.booking.calendar_associations import active_associations, valid_active_associations
from tournament_scheduler.booking.calendar_evidence import iter_events
from tournament_scheduler.booking.calendar_source_ids import edited_events


class AcceptedOwnership:
    """Accepted event/tournament links, split into settled and contested ones."""

    def __init__(
        self, *, events: Any, problem: Any, plan: Any, decisions: Any, cancelled_ids: set[str]
    ) -> None:
        self.active: dict[str, set[str]] = defaultdict(set)
        for record in active_associations(decisions):
            self.active[str(record.get("event_fingerprint") or "")].add(str(record.get("tournament_id") or ""))
        # event fingerprint -> tournaments whose accepted event this is, edited by the club since
        self.edited: dict[str, set[str]] = defaultdict(set)
        for record, event in edited_events(active_associations(decisions), iter_events(problem)):
            self.edited[str(event["fingerprint"])].add(str(record.get("tournament_id") or ""))
        self.valid: dict[str, str] = {}
        events_by_tournament: dict[str, set[str]] = defaultdict(set)
        for record in valid_active_associations(decisions, problem=problem, plan=plan):
            fingerprint, tournament_id = str(record["event_fingerprint"]), str(record.get("tournament_id") or "")
            if tournament_id not in cancelled_ids:
                self.valid[fingerprint] = tournament_id
                events_by_tournament[tournament_id].add(fingerprint)
        self.owned = set(events_by_tournament)
        self.contested_tournaments = {tid for tid, fps in events_by_tournament.items() if len(fps) > 1}
        # The accepted booking stands although its event was retitled or removed.
        self.missing_event = {tid for tid, fps in events_by_tournament.items() if not fps & set(events)}
