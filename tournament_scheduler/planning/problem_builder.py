"""Build the normalized ``planning_problem`` from the Stage 1/2 outputs."""

from __future__ import annotations

from datetime import date
from typing import Any, Dict, Iterable, List, Optional

from tournament_scheduler.booking.calendar_availability import unclassified_intervals
from tournament_scheduler.planning import half as planning_half
from tournament_scheduler.planning.config_contract import max_hosting_deviation
from tournament_scheduler.planning.date_policy import (
    HOLIDAY_POLICY_SOURCE,
    holiday_exclusions as _holiday_exclusions,
)
from tournament_scheduler.season.baseline_overlay import (
    locked_dates as _canonical_locked_dates,
    pinned_tournament_ids as _canonical_pinned_tournament_ids,
)

PLANNING_PROBLEM_SCHEMA_VERSION = 1


def build_planning_problem(
    config: Dict[str, Any],
    scraping_result: Optional[Dict[str, Any]],
    start_date: date,
    end_date: date,
    *,
    waivers: Optional[Iterable[Dict[str, Any]]] = None,
    canonical_baseline: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Build a normalized ``planning_problem`` dict from Stage 1/2 outputs.

    Reuses the same builder helpers Stage 3 already relies on
    (``pipeline/stage3_helpers.py``) so the contract always matches what
    ``SeasonPlanner`` is actually given, rather than drifting out of sync
    with a hand-maintained parallel representation.
    """
    from tournament_scheduler.pipeline.stage3_helpers import (
        _build_club_arenas,
        _build_club_busy_intervals,
        _build_club_calendar_status,
        _build_club_coverage_proven,
        _build_club_source_integrity,
        _build_club_source_integrity_details,
        _build_events_by_club,
        _build_ice_time,
        _build_parallel_games,
        _build_round_length,
        _build_roster,
    )

    roster = _build_roster(config)
    club_arenas = _build_club_arenas(config)
    events_by_club = _build_events_by_club(scraping_result)
    club_calendar_status = _build_club_calendar_status(scraping_result)
    club_source_integrity = _build_club_source_integrity(scraping_result)
    club_source_integrity_details = _build_club_source_integrity_details(scraping_result)
    club_coverage_proven = _build_club_coverage_proven(scraping_result)

    # `participation_targets_by_age_group` (below) is the single authoritative
    # participation-target model for the canonical workbook -- Stage 1
    # rejects a `Lag.target_tournament_count` override before it ever reaches
    # here. `target_tournament_count` per team only appears at all when a
    # caller has set it explicitly (the lower-level/exceptional-override API,
    # never populated from canonical `input.xlsx`), so it is omitted here
    # rather than emitted as a `null` competing field on every team.
    teams = [
        {
            "club": team.club,
            "label": team.label,
            "age_group": team.age_group,
            **(
                {"target_tournament_count": team.target_tournament_count}
                if team.target_tournament_count is not None
                else {}
            ),
        }
        for team in roster.teams
    ]

    manual_adjustments_raw = config.get("manual_adjustments", {}) or {}
    baseline = canonical_baseline if canonical_baseline is not None else config.get("canonical_baseline")
    if baseline is not None and not isinstance(baseline, dict):
        baseline = None
    pinned_tournament_ids = {str(v) for v in (manual_adjustments_raw.get("pinned_tournament_ids", []) or [])}
    locked_dates = {str(d) for d in (manual_adjustments_raw.get("locked_dates", []) or [])}
    if baseline:
        # A canonical baseline's approved/placement-locked tournaments are
        # hard-preserve constraints: pin them so a candidate can never drop
        # them, and mark their dates locked so the date schedule keeps them.
        pinned_tournament_ids.update(_canonical_pinned_tournament_ids(baseline))
        locked_dates.update(_canonical_locked_dates(baseline))
    manual_adjustments = {
        "locked_dates": sorted(locked_dates),
        "banned_dates": sorted(str(d) for d in manual_adjustments_raw.get("banned_dates", []) or []),
        "forced_host_clubs": list(manual_adjustments_raw.get("forced_host_clubs", []) or []),
        "excluded_host_clubs": sorted(manual_adjustments_raw.get("excluded_host_clubs", []) or []),
        "pinned_tournament_ids": sorted(pinned_tournament_ids),
    }

    date_preferences = [
        {"fra": str(p.get("fra")), "til": str(p.get("til")), "vekt": float(p.get("vekt", 0.0))}
        for p in config.get("date_preferences", []) or []
        if isinstance(p, dict)
    ]

    # Canonical holiday/date-admissibility policy: the dates the initial
    # scheduler would never choose are carried explicitly in the normalized
    # problem so every repair/optimizer/verifier path reads the same facts
    # instead of re-deriving (or forgetting) the holiday rule. These are kept
    # separate from operator ``manual_adjustments.banned_dates`` because they
    # are a fixed domain policy, not an operator preference.
    holiday_exclusions = _holiday_exclusions(start_date, end_date)
    holiday_date_exceptions = sorted(
        str(value)
        for value in (config.get("holiday_date_exceptions", []) or [])
        if str(value)
    )
    exception_set = set(holiday_date_exceptions)
    date_exclusions = [
        {
            "date": excluded.isoformat(),
            "reason": reason,
            "source": HOLIDAY_POLICY_SOURCE,
        }
        for excluded, reason in sorted(holiday_exclusions.items())
        if excluded.isoformat() not in exception_set
    ]

    club_busy_dates: Dict[str, List[str]] = {}
    for club, events in events_by_club.items():
        dates = sorted({event.datetime.date().isoformat() for event in events})
        if dates:
            club_busy_dates[club] = dates

    split_date = planning_half.christmas_split_date(start_date, end_date)

    club_busy_intervals = _build_club_busy_intervals(scraping_result)

    return {
        "schema_version": PLANNING_PROBLEM_SCHEMA_VERSION,
        "start_date": start_date.isoformat(),
        "end_date": end_date.isoformat(),
        "christmas_split_date": split_date.isoformat() if split_date else None,
        # Cross-half date movement is an explicit operator/policy
        # override, never an optimizer side effect -- config-driven so an
        # operator can actually turn it on, since nothing else in the
        # pipeline sets this flag.
        "allow_cross_half_moves": bool(config.get("allow_cross_half_moves", False)),
        "teams": teams,
        "age_groups": roster.age_groups(),
        "clubs": dict(club_arenas),
        "parallel_games": _build_parallel_games(config),
        "rounds_per_tournament": config.get("rounds_per_tournament") or {},
        "round_length_minutes": _build_round_length(config),
        "ice_time_minutes": _build_ice_time(config),
        "max_hosting_deviation": max_hosting_deviation(config),
        # Explicit season-wide override only; never populated by the
        # canonical workbook (see the `teams` comment above). Omitted when
        # unset instead of emitted as `null` alongside the authoritative
        # per-age-group field below.
        **(
            {"target_tournament_count": config["target_tournament_count"]}
            if config.get("target_tournament_count") is not None
            else {}
        ),
        "participation_targets_by_age_group": config.get("participation_targets_by_age_group") or {},
        # Explicit club + age-group sibling pools are part of the promoted,
        # revision-bound verification context. Multi-team registration alone
        # never implies rotatability. Omit the key when undeclared so existing
        # problem fingerprints remain stable.
        **(
            {
                "rotatable_participant_pools": [
                    dict(pool) for pool in config.get("rotatable_participant_pools", [])
                ]
            }
            if config.get("rotatable_participant_pools")
            else {}
        ),
        # Optional explicit participation hard maximum -- a genuinely hard rule,
        # never inferred from the target (see participation/targets.py). Omitted
        # unless a caller/config explicitly configures one, so the canonical
        # workbook keeps target-only semantics by default.
        **(
            {"participation_hard_max": config["participation_hard_max"]}
            if isinstance(config.get("participation_hard_max"), int)
            else {}
        ),
        **(
            {"participation_hard_max_by_age_group": config["participation_hard_max_by_age_group"]}
            if isinstance(config.get("participation_hard_max_by_age_group"), dict)
            else {}
        ),
        "manual_adjustments": manual_adjustments,
        # Canonical date-admissibility policy facts (holiday weeks + the
        # weekend before a holiday). Exposed separately from
        # ``manual_adjustments`` so the verifier and every automatic date
        # search share one rule and the audit can surface the active policy.
        "date_exclusions": date_exclusions,
        "holiday_date_exceptions": holiday_date_exceptions,
        "date_preferences": date_preferences,
        "club_busy_dates": club_busy_dates,
        "club_calendar_status": club_calendar_status,
        # Deterministic per-club source-integrity verdict and coverage proof:
        # fail-closed evidence that the calendar source was complete enough to
        # be usable for a negative occupancy claim. Purely informational for
        # the planner (the authoritative placement gate stays
        # ``club_calendar_status``) but consumed by the read-only booking
        # assessment.
        "club_source_integrity": club_source_integrity,
        "club_source_integrity_details": club_source_integrity_details,
        "club_coverage_proven": club_coverage_proven,
        "club_busy_intervals": club_busy_intervals,
        # Read-only exposure of scraped events nothing configured has
        # classified yet: an ambiguous calendar fact the controller may
        # investigate, never an automatic movable/free verdict.
        "unclassified_calendar_events": unclassified_intervals(club_busy_intervals),
        # Canonical Git-backed baseline snapshot (see
        # season/baseline_overlay.py), when this plan is a baseline-aware replan
        # of a promoted season. Carries the approved/placement-locked
        # snapshot so verify_candidate can hard-reject a candidate that moves
        # or drops a booked tournament. ``None`` for a from-scratch plan.
        "canonical_baseline": baseline,
        # Soft, configurable change-cost policy used when the
        # planner/search folds baseline change cost into its objective. Kept
        # separate from the hard approval locks above: these only influence
        # preference between hard-valid candidates, never correctness.
        "canonical_change_weights": (
            dict(change_weights)
            if isinstance(change_weights := config.get("canonical_change_weights"), dict)
            else None
        ),
        "canonical_change_cost_scale": config.get("canonical_change_cost_scale"),
        # Explicit operator waivers are carried as part of the frozen problem
        # snapshot so verification stays a pure function over this contract.
        # Never populated by the planner/optimizer/agent path -- only an
        # explicit operator CLI action writes the store this reads from.
        "operator_waivers": [dict(waiver) for waiver in (waivers or [])],
    }

# ---------------------------------------------------------------------------
# candidate.json
# ---------------------------------------------------------------------------
