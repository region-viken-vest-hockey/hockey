"""Protect tournaments that have already been played from repair search and apply.

A repair may only change the future. The reference day is always passed in, so
the same canonical state and the same day give the same answer in a preview and
in the apply that follows it. A tournament dated before that day is projected as
a full canonical lock, which every repair family, the CP-SAT maintenance scope
and the verifier already honour. No repair may add or move a tournament to a day
before it either.

Commands that correct recorded history do not pass a reference day, so they are
not affected.
"""

from __future__ import annotations

from typing import Any, Collection, Dict, List, Mapping

from tournament_scheduler.planning.completion import is_completed, reference_day

COMPLETED_LOCK_REASON = "already_played"
COMPLETED_BEFORE_KEY = "completed_before"
PLAYED_FACTS = (
    "date", "start_time", "duration_minutes", "arena", "host_club", "participants", "guest_slots", "cancelled",
)


def protect_completed_tournaments(
    problem: Mapping[str, Any], plan: Mapping[str, Any], as_of: str | None
) -> Dict[str, Any]:
    """Return *problem* with every tournament dated before *as_of* locked as played.

    ``None`` means that no tournament counts as played. An unusable day is an
    error: a typo must not silently remove the protection.
    """
    projected = dict(problem)
    if as_of is None:
        return projected
    day = reference_day(as_of)
    if day is None:
        raise ValueError(f"expected a YYYY-MM-DD reference day, got {as_of!r}")
    baseline = dict(projected.get("canonical_baseline") or {})
    locks = dict(baseline.get("locks") or {})
    for tournament in plan.get("tournaments") or []:
        tournament_id = str(tournament.get("id") or "")
        if tournament_id and not tournament.get("cancelled") and is_completed(tournament.get("date"), day):
            locks[tournament_id] = {"placement": True, "participants": True, "reason": COMPLETED_LOCK_REASON}
    baseline["locks"] = locks
    baseline[COMPLETED_BEFORE_KEY] = day.isoformat()
    projected["canonical_baseline"] = baseline
    return projected


def verify_no_new_completed_dates(
    baseline: Mapping[str, Any] | None, candidate: Mapping[str, Any]
) -> List[Dict[str, Any]]:
    """Return a hard violation for each tournament added or moved to a day already past."""
    day = (baseline or {}).get(COMPLETED_BEFORE_KEY)
    if not baseline or not day:
        return []
    # A tournament that stays on its recorded day is history. Its locks say nothing about the day:
    # a participants-only lock leaves the placement open.
    recorded = {str(item.get("id") or ""): str(item.get("date") or "") for item in baseline.get("tournaments") or []}
    return [
        {
            "code": "completed_date_used",
            "message": (
                f"Tournament {tournament.get('id')} is placed on {tournament.get('date')}, "
                f"before the reference day {day}; a repair can only use days that have not passed"
            ),
            "tournament_id": str(tournament.get("id") or ""),
        }
        for tournament in candidate.get("tournaments") or []
        if not tournament.get("cancelled")
        and str(tournament.get("date") or "") != recorded.get(str(tournament.get("id") or ""))
        and is_completed(tournament.get("date"), day)
    ]


def played_tournament_changes(
    before_plan: Mapping[str, Any], after_plan: Mapping[str, Any], as_of: Any, *, may_change: Collection[str] = (),
    before_problem: Mapping[str, Any] | None = None, after_problem: Mapping[str, Any] | None = None,
) -> List[Dict[str, Any]]:
    """Return a hard violation for each played tournament that *after_plan* rewrites.

    Placement, roster, guest places and cancellation are what was played. A tournament
    that is added or moved to a day already past is a rewrite too. ``may_change`` names
    the facts this write is allowed to change. The problems hold the ice time of each
    tournament, which the plan does not; without them its length is not compared.
    """
    from tournament_scheduler.publication.projection_guard import tournament_projection

    before = tournament_projection(before_plan, before_problem, strict=False)
    after = tournament_projection(after_plan, after_problem, strict=False)
    violations = []
    for tournament_id in sorted(before.keys() | after.keys()):
        old, new = before.get(tournament_id), after.get(tournament_id)
        if not any(entry and is_completed(entry.get("date"), as_of) for entry in (old, new)):
            continue
        fields = [key for key in PLAYED_FACTS if key not in may_change and (old or {}).get(key) != (new or {}).get(key)]
        if not fields:
            continue
        if old and is_completed(old.get("date"), as_of):
            message = f"Tournament {tournament_id} was played on {old['date']}; this changes its {', '.join(fields)}"
        else:
            message = f"Tournament {tournament_id} would be placed on {(new or {}).get('date')}, a day already past"
        violations.append(
            {"code": "played_tournament_changed", "message": message, "tournament_id": tournament_id, "fields": fields}
        )
    return violations
