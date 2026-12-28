"""Which unplaced tournaments are left over from planning a published season.

While a season is planned, a tournament that found no ice is work to do. Once
the season is published, the clubs follow the published plan, and a tournament
that never was in it is no longer missing from anything. A tournament that *was*
published and then lost its ice is a real need, however late in the season.

The lifecycle state and the recorded publications already hold both facts, so
nothing here is stored as a second marker. When the origin of an obligation
cannot be shown, it stays open.

The obligations are never removed: they still count towards the planned hosting
shares, and each one can still be placed through the ordinary repair commands.
"""

from __future__ import annotations

from typing import Any, Iterable, Mapping

from tournament_scheduler.publication.baseline import (
    active_baseline,
    is_published_sealed,
    publication_history,
)

PLANNING_LEFTOVER_KEY = "planning_leftover"
PLANNING_LEFTOVER_REASON_CODE = "planning_phase_placement_leftovers"

# On an exported plan: True once the season is published, so planning is over.
PUBLISHED_SEASON_KEY = "season_is_published"

# Set by the planner, so an obligation without a source tournament can be told
# apart from one of unknown origin.
RECORDED_BY_KEY = "recorded_by"
RECORDED_BY_PLANNER = "season_planner"


def published_tournament_ids(decisions: Mapping[str, Any] | None) -> set[str]:
    """Ids of every tournament in any recorded publication of the season."""

    ids: set[str] = set()
    for record in [*publication_history(decisions), active_baseline(decisions) or {}]:
        migration = record.get("migration")
        migration = migration if isinstance(migration, Mapping) else {}
        for rows in (
            record.get("tournaments"),
            migration.get("publication_omissions"),
            migration.get("materializations"),
        ):
            for row in rows or []:
                if isinstance(row, Mapping):
                    ids.add(str(row.get("tournament_id") or row.get("id") or ""))
    return ids - {""}


def is_planning_leftover(
    obligation: Mapping[str, Any], decisions: Mapping[str, Any] | None, published_ids: set[str]
) -> bool:
    """True when the season is published and this tournament never was."""

    if not is_published_sealed(decisions) or not published_ids:
        return False
    source_id = str(obligation.get("source_tournament_id") or "")
    if source_id:
        return source_id not in published_ids
    return obligation.get(RECORDED_BY_KEY) == RECORDED_BY_PLANNER


def project_season_phase(plan: dict[str, Any], decisions: Mapping[str, Any] | None) -> None:
    """Tell every page and check that reads an exported plan what publication changes.

    Marks the leftovers, and states whether the season is published.
    """

    plan[PUBLISHED_SEASON_KEY] = is_published_sealed(decisions)
    obligations = plan.get("unresolved_tournament_placements")
    if not isinstance(obligations, list):
        return
    published_ids = published_tournament_ids(decisions)
    marked: list[Any] = []
    for entry in obligations:
        if isinstance(entry, Mapping):
            entry = {key: value for key, value in entry.items() if key != PLANNING_LEFTOVER_KEY}
            if is_planning_leftover(entry, decisions, published_ids):
                entry[PLANNING_LEFTOVER_KEY] = True
        marked.append(entry)
    plan["unresolved_tournament_placements"] = marked


def open_placements(obligations: Iterable[Any] | None) -> list[Any]:
    """The obligations that somebody still has to find ice for."""

    return [entry for entry in obligations or [] if not _is_marked(entry)]


def leftover_reasons(obligations: Iterable[Any] | None) -> list[dict[str, Any]]:
    """Informational readiness reason that counts the marked leftovers."""

    count = sum(1 for entry in obligations or [] if _is_marked(entry))
    return [{"code": PLANNING_LEFTOVER_REASON_CODE, "count": count}] if count else []


def _is_marked(entry: Any) -> bool:
    return isinstance(entry, Mapping) and bool(entry.get(PLANNING_LEFTOVER_KEY))


__all__ = [
    "PLANNING_LEFTOVER_KEY",
    "PLANNING_LEFTOVER_REASON_CODE",
    "PUBLISHED_SEASON_KEY",
    "RECORDED_BY_KEY",
    "RECORDED_BY_PLANNER",
    "is_planning_leftover",
    "leftover_reasons",
    "open_placements",
    "project_season_phase",
    "published_tournament_ids",
]
