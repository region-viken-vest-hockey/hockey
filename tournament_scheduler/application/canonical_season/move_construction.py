"""Construction of one in-memory placement move; shared by apply, batch and previews."""

from __future__ import annotations

from typing import Any, Mapping

from tournament_scheduler.infrastructure.canonical_season_store import SeasonStateError
from tournament_scheduler.season.baseline_overlay import approval_fingerprint

from .move_target import resolve_arena, resolve_host_club, resolve_start_time
from .shared import _parse_iso_date_for_move, _placement_snapshot


class MoveConstructionRefused(SeasonStateError):
    """Expected placement-construction refusal, not an evaluation failure."""


class CrossHalfMoveRefused(MoveConstructionRefused):
    """The target date crosses the planning half; only an explicit policy exception allows it."""


def construct_move_candidate(
    plan: dict[str, Any],
    *,
    tournament_id: str,
    date: str | None = None,
    arena: str | None = None,
    host_club: str | None = None,
    start_time: str | None = None,
    problem: Mapping[str, Any] | None = None,
    allow_cross_half: bool = False,
) -> dict[str, Any]:
    """Apply one placement move to an in-memory plan.

    Single owner of placement-move mutation semantics, shared by the direct
    ``move_tournament`` boundary and atomic batch maintenance. It validates the
    target (known, not cancelled), the arena and host club, the planning window
    and the before/after planning half, resolves an arena to its owning club, and
    writes only the placement fields the caller actually changed. Lock, protection, constraint,
    hard-verification and operational gates stay at the caller's boundary.
    """

    if not any(value is not None for value in (date, arena, host_club, start_time)):
        raise MoveConstructionRefused(
            "Refusing canonical move: specify at least one target placement field"
        )
    try:
        target_date = _parse_iso_date_for_move(date, "date") if date is not None else None
        start_time = resolve_start_time(start_time)
    except SeasonStateError as exc:
        raise MoveConstructionRefused(str(exc)) from exc

    tournaments = plan.get("tournaments", []) or []
    target = next((t for t in tournaments if str(t.get("id")) == tournament_id), None)
    if target is None:
        raise MoveConstructionRefused(f"Unknown tournament id in canonical schedule: {tournament_id}")
    if target.get("cancelled"):
        raise MoveConstructionRefused(f"Tournament {tournament_id} is cancelled and cannot be moved")

    try:
        arena = resolve_arena(arena, plan) if arena is not None else None
        host_club = resolve_host_club(host_club, plan, problem) if host_club is not None else None
    except SeasonStateError as exc:
        raise MoveConstructionRefused(f"Cannot move {tournament_id}: {exc}") from exc

    original_placement = _placement_snapshot(target)
    original_fingerprint = approval_fingerprint(target)

    if target_date is not None:
        start_raw = plan.get("start_date") or (problem or {}).get("start_date")
        end_raw = plan.get("end_date") or (problem or {}).get("end_date")
        if start_raw and end_raw:
            window_start = _parse_iso_date_for_move(str(start_raw), "season start_date")
            window_end = _parse_iso_date_for_move(str(end_raw), "season end_date")
            if not (window_start <= target_date <= window_end):
                raise MoveConstructionRefused(
                    f"Cannot move {tournament_id}: target date {target_date.isoformat()} is outside "
                    f"the planning window {window_start.isoformat()}\u2013{window_end.isoformat()}"
                )
            if not allow_cross_half and original_placement.get("date"):
                from tournament_scheduler.planning import half as planning_half

                split = planning_half.christmas_split_date(window_start, window_end)
                old_half = planning_half.tournament_half(
                    _parse_iso_date_for_move(str(original_placement["date"]), "current date"), split
                )
                new_half = planning_half.tournament_half(target_date, split)
                if old_half != new_half:
                    raise CrossHalfMoveRefused(
                        f"Cannot move {tournament_id}: target date crosses planning half "
                        f"({old_half} -> {new_half}); pass allow_cross_half only for an explicit policy exception"
                    )

    effective_host_club = host_club
    if arena is not None and host_club is None:
        from tournament_scheduler.clubs.distances import arena_to_club

        owner = arena_to_club(arena)
        if owner and owner != target.get("host_club"):
            effective_host_club = owner

    changed = False
    for field, value in {
        "date": date,
        "arena": arena,
        "host_club": effective_host_club,
        "start_time": start_time,
    }.items():
        if value is not None and target.get(field) != value:
            target[field] = value
            changed = True
    if changed:
        target.pop("requires_host_confirmation", None)
        target.pop("host_confirmation_reason", None)
    return {
        "tournament": target,
        "original_placement": original_placement,
        "original_fingerprint": original_fingerprint,
        "effective_host_club": effective_host_club,
        "changed": changed,
    }
