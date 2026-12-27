"""Read-only, rules-first alternatives for one canonical tournament.

Calendar gaps are evidence, never feasibility. Each proposed start is evaluated
once by the shared move dry-run (all post-verification gates, collected
construction preconditions and consequences) against a single pinned snapshot,
then combined with discovery-only evidence blockers into one slot verdict.
Nothing here refreshes sources, plans, or persists.
"""

from __future__ import annotations

from datetime import date, datetime, timezone
from functools import cache
from typing import Any, Callable, Sequence

from tournament_scheduler.booking.calendar_date_support import (
    COVERED, MISSING, NOT_COVERED, UNTRUSTED, date_support, host_calendar_source,
)
from tournament_scheduler.booking.interval_facts import tournament_occupancy_interval_facts
from tournament_scheduler.infrastructure.canonical_season_store import SeasonStateError
from tournament_scheduler.planning.completion import is_completed

from .booked_fairness import booking_states
from .move_construction import MoveConstructionRefused
from .move_eligibility import tournament_diagnostic
from .move_summary import summarize_move_dry_run
from .shared import _resolve_plan_problem
from .slot_evidence import host_evidence
from .slot_hosts import resolve_hosts
from .slot_snapshot import PinnedSeasonService, assert_unchanged, evidence_token
from .slot_verdict import slot_verdict
from .slot_windows import calendar_windows, minutes

MAX_EVALUATED_SLOTS = 150
RANKING_POLICY = "feasible only; original host first, nearest date, nearest original start, then date/start/host/arena"
START_POLICY = "gap start and the original start when it fits; not every possible minute"
_SUPPORT_CODES = {MISSING: "calendar_evidence_missing", UNTRUSTED: "calendar_evidence_untrusted", NOT_COVERED: "calendar_date_not_covered"}


def search_slot_candidates(
    service,
    *,
    season: str,
    tournament_id: str,
    hosts: Sequence[tuple[str, str]] = (),
    window_start: str = "08:00",
    window_end: str = "20:00",
    allow_cross_half: bool = False,
    now: datetime | None = None,
    as_of: date | None = None,
) -> dict[str, Any]:
    """Evaluate the configured enumeration; the result is never an exhaustive proof.

    Days before ``as_of`` have been played and are never evaluated.
    """

    snapshot = service.load(season)
    token = evidence_token(snapshot)
    pinned = PinnedSeasonService(snapshot)
    now = now or datetime.now(timezone.utc)
    schedule, decisions = snapshot.schedule, snapshot.decisions
    problem = _resolve_plan_problem(schedule, None, decisions)
    if problem is None:
        raise SeasonStateError("Slot discovery needs a promoted verification context")
    tournament = next((t for t in schedule["plan"].get("tournaments", []) if str(t.get("id")) == tournament_id), None)
    if tournament is None:
        raise SeasonStateError(f"Unknown tournament id in canonical schedule: {tournament_id}")
    original_host = str(tournament.get("host_club") or "")
    duration = int(tournament_occupancy_interval_facts(tournament, problem)["duration_minutes"] or 0)
    diagnostic = tournament_diagnostic(
        tournament, decisions.get("decisions", {}).get(tournament_id, {}), duration_minutes=duration
    )

    host_reports, windows, sources = [], [], {}
    for entry in resolve_hosts(tournament, hosts):
        host = entry["host_club"]
        sources[host] = host_calendar_source(problem, host)
        host_windows, occupied = calendar_windows(problem, host, window_start, window_end)
        host_reports.append({**entry, "evidence": host_evidence(schedule, sources[host], host, now=now), "fully_occupied_days": occupied})
        windows += [{**w, **entry, "candidates": []} for w in host_windows if not is_completed(w["date"], as_of)]

    plan = _evaluation_plan(windows, tournament, duration, diagnostic["evaluable"])
    for row in windows:
        if not diagnostic["evaluable"]:
            row["reasons"] = [_reason(code, code) for code in diagnostic["evaluation_blockers"]]
    # Every candidate is compared with the same current state, and most need no comparison.
    before_states = cache(lambda: booking_states(schedule["plan"], decisions, problem))
    candidates, unevaluated = [], []
    for index, (row, start) in enumerate(plan):
        if index >= MAX_EVALUATED_SLOTS:
            unevaluated.append({"date": row["date"], "start_time": start, "host_club": row["host_club"], "arena": row["arena"]})
            continue
        candidate = _evaluate(
            pinned, season, tournament, diagnostic, sources[row["host_club"]], row, start, duration, allow_cross_half,
            before_states,
        )
        row["candidates"].append(candidate)
        candidates.append(candidate)

    assert_unchanged(service, season, snapshot, token)
    feasible = sorted((c for c in candidates if c["feasible"]), key=lambda c: _rank(c, tournament, original_host))
    truncated = bool(unevaluated)
    return {
        "season": season,
        "tournament_id": tournament_id,
        "canonical_state_revision": token["canonical_state_revision"],
        "evidence_token": token,
        "evaluated_at": now.isoformat(),
        "evaluation_permissions": {"allow_cross_half": allow_cross_half},
        "diagnostic": diagnostic,
        "search_horizon": {
            "start_date": problem.get("start_date"), "end_date": problem.get("end_date"),
            "daily_start": window_start, "daily_end": window_end, "weekends_only": True,
        },
        "enumeration": {
            "configured_enumeration_complete": not truncated,
            "exhaustive": False,
            "evaluated": len(candidates),
            "limit": MAX_EVALUATED_SLOTS,
            "truncated": truncated,
            "unevaluated_count": len(unevaluated),
        },
        "empty_result_meaning": (
            None if feasible else (
                f"No feasible slot among evaluated candidates; {len(unevaluated)} combinations remain unevaluated; "
                "this does not prove no alternative exists" if truncated else
                "No feasible slot in the configured enumeration; this does not prove no alternative exists"
            )
        ),
        "start_policy": START_POLICY,
        "ranking_policy": RANKING_POLICY,
        "hosts": host_reports,
        "windows": windows,
        "feasible_slots": feasible,
        "rejected_slots": [c for c in candidates if not c["feasible"]],
        "unevaluated_slots": unevaluated,
        "apply_command": "season move requires explicit operator authority and the same evaluation permissions; discovery never writes",
    }


def _evaluation_plan(windows, tournament, duration, evaluable):
    """(window, start) pairs, nearest-to-original first so a cap drops the farthest."""

    if not evaluable:
        return []
    preferred = str(tournament.get("start_time") or "")
    pairs = []
    for row in windows:
        left, right = row["free_interval"]["start"], row["free_interval"]["end"]
        starts = {left}
        if preferred and minutes(left) <= minutes(preferred) <= minutes(right) - duration:
            starts.add(preferred)
        pairs += [(row, start) for start in sorted(starts)]
    original_host = str(tournament.get("host_club") or "")
    return sorted(pairs, key=lambda p: _plan_key(p[0]["host_club"], p[0]["date"], p[1], p[0]["arena"], tournament, original_host))


def _plan_key(host, day, start, arena, tournament, original_host):
    return (
        host != original_host,
        abs((date.fromisoformat(day) - date.fromisoformat(str(tournament["date"]))).days),
        abs(minutes(start) - minutes(str(tournament.get("start_time") or "00:00"))),
        day, start, host, arena,
    )


def _rank(candidate, tournament, original_host):
    return _plan_key(candidate["host_club"], candidate["date"], candidate["start_time"], candidate["arena"], tournament, original_host)


def _evaluate(
    pinned, season, tournament, diagnostic, source, row, start, duration, allow_cross_half,
    before_states: Callable[[], dict[str, str]],
):
    arguments = {"date": row["date"], "start_time": start, "host_club": row["host_club"], "arena": row["arena"]}
    discovery = []
    support = date_support(source, row["date"])
    if support["state"] != COVERED:
        discovery.append(_reason(_SUPPORT_CODES[support["state"]], f"Host calendar evidence: {support['state']} ({', '.join(support['reasons'])})"))
    if row["minutes"] < duration:
        discovery.append(_reason("interval_too_short", f"Free interval is {row['minutes']} minutes; tournament needs {duration}"))

    def verdict_of(summary):
        return slot_verdict(summary["verdict"], discovery, placement_locked=diagnostic["placement_locked"])

    try:
        summary = summarize_move_dry_run(
            pinned, season=season, tournament_id=str(tournament["id"]), collect_preconditions=True,
            consequences_when=lambda item: verdict_of(item)["feasible"], before_states=before_states,
            allow_cross_half=allow_cross_half, **arguments,
        )
    except MoveConstructionRefused as exc:
        # An unrecoverable construction refusal: no candidate exists to judge further.
        summary = {
            "verdict": {"status": "blocked", "applicable": False, "blockers": ["move_precondition"], "checks": {}, "not_evaluated": []},
            "reasons": [{"gate": "move_precondition", "code": "move_precondition", "message": str(exc)}],
            "violations": None, "candidate_fingerprint": None,
        }
    verdict = verdict_of(summary)
    reasons = [*discovery, *summary["reasons"]]
    represented = {str(r.get("gate")) for r in reasons} | {str(r.get("code")) for r in reasons}
    reasons += [_reason(blocker, blocker) for blocker in verdict["blockers"] if blocker not in represented]
    return {
        **arguments,
        "tournament_id": str(tournament["id"]),
        "verdict": verdict,
        "feasible": verdict["feasible"],
        "applicable": verdict["applicable"],
        "requires_unapprove": verdict["requires_unapprove"],
        "move_verdict": summary["verdict"],
        "evidence_state": support,
        "reasons": reasons,
        "violations": summary["violations"],
        "candidate_fingerprint": summary["candidate_fingerprint"],
        "consequences": summary.get("consequences") if verdict["feasible"] else None,
        "outdated_start_times": summary.get("outdated_start_times") or [],
    }


def _reason(code: str, message: str) -> dict[str, Any]:
    return {"gate": "slot_evidence", "code": code, "message": message}
