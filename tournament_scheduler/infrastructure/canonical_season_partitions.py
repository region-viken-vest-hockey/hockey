"""Ownership of top-level canonical ``decisions`` keys by partition file.

Every top-level decisions key belongs to exactly one partition. A key that is
not assigned here is refused on write by the layout encoder, so partitioning can
never silently drop durable state.
"""

from __future__ import annotations

from dataclasses import dataclass

OPERATIONS_FILE_NAME = "decisions/operations.json"


@dataclass(frozen=True)
class DecisionsPartition:
    """One ownership/lifecycle group of top-level ``decisions`` keys."""

    name: str
    path: str
    keys: frozenset[str]


# Every top-level decisions key belongs to exactly one partition. A key that is
# not assigned here is refused on write, so partitioning can never silently drop
# durable state.
DECISIONS_PARTITIONS: tuple[DecisionsPartition, ...] = (
    DecisionsPartition(
        "operations",
        OPERATIONS_FILE_NAME,
        frozenset(
            {
                "actor",
                "canonical_state_revision",
                "created_at",
                "decisions",
                "export_state",
                "schedule_fingerprint",
                "schema_version",
                "season",
                "season_lifecycle",
                "updated_at",
            }
        ),
    ),
    DecisionsPartition("history", "decisions/history.json", frozenset({"history"})),
    DecisionsPartition(
        "booking_evidence",
        "decisions/booking_evidence.json",
        frozenset(
            {
                "calendar_booking_associations",
                "calendar_event_verdicts",
                "club_booking_source_assertions",
                "manual_booking_assertions",
                "rejected_booking_evidence",
                "reviewed_calendar_events",
                "tournament_booking_evidence",
            }
        ),
    ),
    DecisionsPartition(
        "protections",
        "decisions/protections.json",
        frozenset(
            {
                "banned_dates",
                "change_protections",
                "holiday_date_exceptions",
                "ice_time_minutes_overrides",
                "participation_acceptances",
                "participation_withdrawals",
                "placement_exceptions",
                "placement_infeasibility_proofs",
                "request_constraints",
                "season_baseline",
                "season_baseline_history",
            }
        ),
    ),
)
