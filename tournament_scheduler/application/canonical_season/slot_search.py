"""Read-only, rules-first alternatives for one canonical tournament.

Calendar gaps are evidence, never feasibility. Every proposed start is evaluated
by the move dry-run (including all post-verification gates), and feasible moves
carry the shared consequence preview. No planner or persistence is invoked.
"""
from __future__ import annotations

from copy import deepcopy
from datetime import date
from typing import Any

from tournament_scheduler.booking.calendar_evidence import club_calendar_evidence_trusted
from tournament_scheduler.infrastructure.canonical_season_store import SeasonStateError
from tournament_scheduler.season.state import canonical_state_revision
from tournament_scheduler.season.ice_time_overrides import overrides_from_problem

from .calendars.common import _tournament_duration_minutes
from .consequence_preview import preview_canonical_operation
from .move_eligibility import tournament_diagnostic
from .move_search import _duration_minutes
from .move_summary import summarize_move_dry_run
from .placements import _apply_move_to_plan
from .shared import _resolve_plan_problem
from .slot_windows import calendar_evidence, calendar_windows, minutes


def search_slot_candidates(
    service, *, season: str, tournament_id: str,
    hosts: dict[str, str] | None = None,
    window_start: str = "08:00", window_end: str = "20:00",
) -> dict[str, Any]:
    """Evaluate every weekend gap in the explicit daily horizon.

    ``hosts`` maps additional host clubs to their arenas. The original host is
    always included. Try the original start when it fits and the gap start;
    this is not exhaustive enumeration of every possible minute in a gap.
    """
    snapshot = service.load(season)
    schedule, decisions = snapshot.schedule, snapshot.decisions
    revision = canonical_state_revision(schedule, decisions)
    problem = _resolve_plan_problem(schedule, None, decisions)
    if problem is None:
        raise SeasonStateError("Slot discovery needs a promoted verification context")
    tournament = next((t for t in schedule["plan"].get("tournaments", []) if str(t.get("id")) == tournament_id), None)
    if tournament is None:
        raise SeasonStateError(f"Unknown tournament id in canonical schedule: {tournament_id}")
    duration = _tournament_duration_minutes(
        tournament, problem.get("ice_time_minutes") or problem.get("round_length_minutes") or {},
        overrides_from_problem(problem),
    ) or _duration_minutes(problem, str(tournament.get("age_group") or ""))
    diagnostic = tournament_diagnostic(tournament, decisions.get("decisions", {}).get(tournament_id, {}), duration_minutes=duration)
    host_arenas = {**(hosts or {}), str(tournament.get("host_club") or ""): str(tournament.get("arena") or "")}
    windows = []
    for host, arena in sorted(host_arenas.items()):
        if not host or not arena:
            raise ValueError("Every requested host needs an explicit arena")
        evidence = calendar_evidence(schedule, host, problem)
        for window in calendar_windows(problem, host, window_start, window_end):
            row = {**window, "host_club": host, "arena": arena, "evidence": evidence, "candidates": []}
            windows.append(row)
            if not diagnostic["evaluable"]:
                row["reasons"] = [_reason(code, code) for code in diagnostic["evaluation_blockers"]]
                continue
            starts = {window["free_interval"]["start"]}
            preferred = str(tournament.get("start_time") or "")
            if minutes(window["free_interval"]["start"]) <= minutes(preferred) <= minutes(window["free_interval"]["end"]) - duration:
                starts.add(preferred)
            for start in sorted(starts):
                # Keep even short gaps: evaluate the full tournament interval
                # so holiday/team/request failures are reported alongside fit.
                arguments = dict(date=window["date"], start_time=start, host_club=host, arena=arena)
                candidate = _evaluate(service, season, tournament_id, schedule, problem, arguments)
                if window["minutes"] < duration:
                    candidate["reasons"].append(_reason("interval_too_short", f"Free interval is {window['minutes']} minutes; tournament needs {duration}"))
                if not club_calendar_evidence_trusted(problem, host):
                    candidate["reasons"].append(_reason("calendar_evidence_untrusted", "Calendar evidence cannot support a free-ice claim"))
                candidate["feasible"] = (
                    not candidate["reasons"]
                    and not set(candidate["verdict"]["blockers"]) - {"would_require_unapprove_first"}
                    and candidate["verdict"]["status"] != "no_change"
                )
                candidate["safe_to_apply"] = candidate["feasible"] and candidate["verdict"]["applicable"]
                candidate["requires_unapprove"] = diagnostic["placement_locked"]
                if candidate["feasible"]:
                    preview = preview_canonical_operation(service, operation="move", season=season, expected_revision=revision, tournament_id=tournament_id, **arguments)
                    candidate["consequences"] = preview["consequences"]
                row["candidates"].append(candidate)
    candidates = [candidate for window in windows for candidate in window["candidates"]]
    feasible = sorted((c for c in candidates if c["feasible"]), key=lambda c: (
        c["host_club"] != tournament.get("host_club"),
        abs((date.fromisoformat(c["date"]) - date.fromisoformat(tournament["date"])).days),
        abs(minutes(c["start_time"]) - minutes(tournament["start_time"])),
        c["date"], c["start_time"], c["host_club"], c["arena"],
    ))
    after = service.load(season)
    if canonical_state_revision(after.schedule, after.decisions) != revision:
        raise SeasonStateError("Canonical revision changed during slot discovery; retry against current state")
    return {
        "season": season, "tournament_id": tournament_id, "canonical_state_revision": revision,
        "diagnostic": diagnostic, "complete": True,
        "search_horizon": {"start_date": problem.get("start_date"), "end_date": problem.get("end_date"), "daily_start": window_start, "daily_end": window_end},
        "start_policy": "gap start and original start when it fits; not every possible minute",
        "ranking_policy": "same host, nearest date, nearest original start, date/start/host/arena",
        "windows": windows, "feasible_slots": feasible,
        "rejected_slots": [c for c in candidates if not c["feasible"]],
        "apply_command": "season move requires explicit operator authority; discovery never writes",
    }


def _evaluate(service, season, tournament_id, schedule, problem, arguments):
    preconditions = []
    try:
        _apply_move_to_plan(deepcopy(schedule["plan"]), tournament_id=tournament_id, problem=problem, allow_cross_half=False, **arguments)
    except SeasonStateError as exc:
        preconditions.append(_reason("move_precondition", str(exc)))
    # Preconditions are still blocking, but do not short-circuit the independent
    # verifier and post-verification gates. This flag only bypasses the already
    # evaluated half guard in the in-memory move construction.
    summary = summarize_move_dry_run(service, season=season, tournament_id=tournament_id, allow_cross_half=True, **arguments)
    reasons = [*preconditions, *summary["reasons"]]
    for blocker in summary["verdict"]["blockers"]:
        if blocker != "would_require_unapprove_first" and not any(r["gate"] == blocker for r in reasons):
            reasons.append({"gate": blocker, "code": blocker, "message": blocker})
    if summary["verdict"]["status"] == "no_change":
        reasons.append(_reason("no_change", "This is the current placement, not an alternative slot"))
    return {
        **arguments, "tournament_id": tournament_id,
        "verdict": summary["verdict"], "reasons": reasons,
        "violations": summary["violations"], "candidate_fingerprint": summary["candidate_fingerprint"],
    }


def _reason(code, message):
    return {"gate": "slot_evidence", "code": code, "message": message}
