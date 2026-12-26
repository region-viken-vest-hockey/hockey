"""Check each hall interval against the other tournaments and against the host's calendar."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Mapping

from tournament_scheduler.booking.calendar_availability import CalendarAvailability
from tournament_scheduler.planning.calendar_interpretations import apply_calendar_interpretations
from tournament_scheduler.planning.calendar_windows import external_calendar_conflict, movable_calendar_opportunity
from tournament_scheduler.planning.candidate_facts import SeasonFacts
from tournament_scheduler.planning.candidate_findings import Findings
from tournament_scheduler.planning.club_profile_contract import profile_allocation_record


@dataclass
class IceUse:
    """Placements that need a person to look at them. None of them blocks the candidate."""

    #: The host has a real external event at that time, and the planner found no way around it.
    external_conflicts: List[Dict[str, str]] = field(default_factory=list)
    #: The host controls the event at that time and must confirm that it can be moved.
    movable: List[Dict[str, Any]] = field(default_factory=list)
    #: The club profile says that the host controls the ice, but no scraped event shows it.
    club_controlled: List[Dict[str, Any]] = field(default_factory=list)


def check_ice_use(candidate: Mapping[str, Any], facts: SeasonFacts, findings: Findings) -> IceUse:
    """Compare full intervals, because a hall often has several age groups on one day."""
    from tournament_scheduler.booking.arena_conflicts import find_arena_interval_collisions, tournament_interval
    from tournament_scheduler.serialization.season_plan import tournament_from_dict

    used = IceUse()
    ice_time_minutes = facts.of("ice_time_minutes") or facts.of("round_length_minutes")
    calendar_status = facts.of("club_calendar_status")
    club_busy_intervals = apply_calendar_interpretations(
        facts.of("club_busy_intervals"), candidate.get("calendar_interpretations"),
    )
    try:
        tournament_objs = [tournament_from_dict(t) for t in candidate.get("tournaments", []) if not t.get("cancelled")]
        for collision in find_arena_interval_collisions(
            tournament_objs,
            ice_time_minutes,
            overrides_by_tournament=facts.ice_time_overrides,
        ):
            findings.violate(
                "arena_interval_conflict",
                collision["message"],
                collision.get("tournament_id"),
            )
        # A "known" calendar status only proves the host club
        # was scraped this run -- it does NOT prove every candidate start
        # time on a given date is free. Independently check each
        # tournament's actual hall interval against the host's real busy
        # windows, so a host/date/time combination the candidate's own
        # planner never validated against real evidence (e.g. a v2 optimizer
        # move) is still caught here rather than only by re-running the
        # planner that produced it.
        for tournament_obj in tournament_objs:
            interval = tournament_interval(
                tournament_obj,
                ice_time_minutes,
                overrides_by_tournament=facts.ice_time_overrides,
            )
            if interval is None or not interval.host_club:
                continue
            if (
                calendar_status
                and calendar_status.get(interval.host_club, "unknown") != "known"
            ):
                continue  # already surfaced in manual_calendar_placements below
            duration_minutes = int((interval.end - interval.start).total_seconds() // 60)
            if external_calendar_conflict(
                club_busy_intervals,
                interval.host_club,
                interval.start.date(),
                interval.start.strftime("%H:%M"),
                duration_minutes,
                tournament_id=interval.tournament_id,
                problem=facts.problem,
            ):
                # Non-blocking: a genuine external double-booking is real,
                # but the optimizer can't always route around it within its
                # search budget. Surfaced for manual placement instead of
                # hard-blocking the whole candidate (mirrors
                # manual_calendar_placements/unresolved_hosting_obligations).
                used.external_conflicts.append(
                    {
                        "tournament_id": interval.tournament_id,
                        "host_club": interval.host_club,
                        "age_group": interval.age_group,
                        "date": interval.date,
                    }
                )
            elif (opportunity := movable_calendar_opportunity(
                club_busy_intervals,
                interval.host_club,
                interval.start.date(),
                interval.start.strftime("%H:%M"),
                duration_minutes,
            )) is not None:
                # A movable interval is a candidate placement for
                # the responsible host, never a fixed external conflict. It
                # is feasible but displaces an existing host-controlled event
                # (e.g. open ice), so it carries an explicit
                # host-confirmation requirement instead of silently becoming
                # "unconditionally free".
                used.movable.append(
                    {
                        "tournament_id": interval.tournament_id,
                        "host_club": interval.host_club,
                        "age_group": interval.age_group,
                        "date": interval.date,
                        "interval": interval.interval_label,
                        "availability": CalendarAvailability.MOVABLE_BUSY.value,
                        "classification_source": opportunity.get("classification_source")
                        or "configured",
                        "calendar_event": opportunity.get("calendar_event", ""),
                        "reason": opportunity.get("reason")
                        or "host-controlled interval may be moved or replaced for an RVV tournament",
                        "requires_host_confirmation": True,
                    }
                )
            else:
                controlled = profile_allocation_record(interval, duration_minutes)
                if controlled is not None:
                    used.club_controlled.append(controlled)
    except (KeyError, ValueError) as exc:
        findings.violate("arena_interval_check_failed", f"Could not evaluate arena interval conflicts: {exc}")
    return used
