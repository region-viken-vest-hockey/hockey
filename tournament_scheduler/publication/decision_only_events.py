"""History events that record a decision and never change a published tournament.

Replaying a sealed season's history stops on an event it does not know, and then refuses
every later change. A new event that changes no tournament must therefore be named here;
one that does needs its own replay step in ``mutation_history``.
"""

from __future__ import annotations

DECISION_ONLY_EVENTS = frozenset(
    {
        "add_request_constraint",
        "allow_holiday_date",
        "approve",
        "ban_date",
        "clear_manual_booking_assertion",
        "disallow_holiday_date",
        "mark_export_fresh",
        "reconcile_calendar_bookings",
        "record_calendar_event_verdict",
        "record_placement_infeasibility",
        "refresh_calendar_evidence",
        "registered_team_added",
        "reject_booking_evidence",
        "release_calendar_booking",
        "release_change_protection",
        "release_participation_withdrawal",
        "release_placement_infeasibility",
        "release_request_constraint",
        "review_calendar_event",
        "remove_private_details",
        "season_baseline_advance",
        "season_baseline_create",
        "season_baseline_replace",
        "set_club_booking_source",
        "set_ice_time_minutes",
        "unapprove",
        "unban_date",
        "withdraw_calendar_event_review",
    }
)

__all__ = ["DECISION_ONLY_EVENTS"]
