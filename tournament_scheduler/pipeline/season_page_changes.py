"""Compare the tournaments that two versions of the season page show.

The page is what clubs read, so every tournament difference on it is reported: facts,
booking and approval states, and, when nothing more specific applies, that other details
differ. Callers say which facts the canonical delta already explains.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Iterable, Mapping

from tournament_scheduler.publication.baseline import PARTICIPANT_SEPARATOR
from tournament_scheduler.publication.export_diff.html_content import embedded_data

_DATA_NAME = "TOURNAMENTS"
_FACTS = {
    "d": "date", "ts": "start_time", "te": "end_time", "a": "arena", "h": "host_club", "g": "age_group",
    "p": "participants", "gs": "guest_places", "cx": "cancelled", "cr": "cancellation_reason", "m": "games",
}
# The page shows ``obs`` first and falls back to ``bs`` (operationalStateOf in script_shared.js).
_STATES = {"obs": "booking", "bs": "booking_status", "bac": "calendar", "ap": "approval", "apl": "locked"}


def read_season_page(path: Path) -> dict[str, dict[str, Any]]:
    """The tournaments in the data of a season page, by id."""

    if not path.is_file():
        return {}
    rows = embedded_data(path.read_text(encoding="utf-8", errors="replace")).get(_DATA_NAME)
    if not isinstance(rows, list):
        return {}
    return {str(row["id"]): row for row in rows if isinstance(row, dict) and row.get("id")}


def _participants(value: Any) -> list[str]:
    """Teams in the form of the canonical projection."""

    return sorted(
        PARTICIPANT_SEPARATOR.join(str(team.get(name) or "") for name in ("c", "l", "g"))
        for team in value or []
        if isinstance(team, Mapping)
    )


def _fact(field: str, row: Mapping[str, Any]) -> Any:
    return _participants(row.get(field)) if field == "p" else row.get(field)


def _row(tournament_id: str, page: Mapping[str, Any], change: str, before: Any = None, after: Any = None) -> dict:
    return {
        "id": tournament_id, "date": page.get("d"), "age_group": page.get("g"), "host_club": page.get("h"),
        "change": change, "before": before, "after": after,
    }


def compare_season_pages(
    old: Mapping[str, Mapping[str, Any]], new: Mapping[str, Mapping[str, Any]]
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Return ``(fact rows, state rows)`` for every tournament that the pages show differently."""

    facts = [_row(tid, new[tid], "added") for tid in sorted(set(new) - set(old))]
    facts += [_row(tid, old[tid], "removed") for tid in sorted(set(old) - set(new))]
    # A tournament that is new on the page, or back after a cancellation, may lack confirmed ice.
    states = [
        _row(tid, new[tid], change, None, new[tid][field])
        for tid in sorted(set(new) - set(old))
        for field, change in _STATES.items()
        if new[tid].get(field) and not (field == "bs" and new[tid].get("obs"))
    ]
    for tid in sorted(set(old) & set(new)):
        before, after = old[tid], new[tid]
        changed = {name for name in set(before) | set(after) if before.get(name) != after.get(name)}
        if not changed:
            continue
        if "obs" in changed:
            changed.discard("bs")
        found = False
        for rows, names in ((facts, _FACTS), (states, _STATES)):
            for field, change in names.items():
                if field in changed and _fact(field, before) != _fact(field, after):
                    rows.append(_row(tid, before, change, _fact(field, before), _fact(field, after)))
                    found = True
        if not found:
            states.append(_row(tid, before, "details"))
    return facts, states


def _same(left: Any, right: Any) -> bool:
    if isinstance(left, list) and isinstance(right, list):
        return sorted(map(str, left)) == sorted(map(str, right))
    return (left or None) == (right or None)


def unexplained(facts: Iterable[Mapping[str, Any]], canonical: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """The *facts* rows that the *canonical* rows do not already show with the same values."""

    known: dict[str, dict[str, Mapping[str, Any]]] = {}
    for row in canonical:
        known.setdefault(row["id"], {})[row["change"]] = row
    left = []
    for row in facts:
        shown = known.get(row["id"], {})
        change = row["change"]
        if change in ("added", "removed"):
            # A cancelled tournament leaves the season page, and a resumed one returns to it.
            cancelled = shown.get("cancelled")
            explained = change in shown or (cancelled is not None and bool(cancelled["after"]) == (change == "removed"))
        elif change == "games":
            explained = "participants" in shown
        elif change == "guest_places":
            explained = "guest_slots" in shown
        else:
            match = shown.get(change)
            explained = match is not None and all(_same(row[side], match[side]) for side in ("before", "after"))
        if not explained:
            left.append(dict(row))
    return left


__all__ = ["compare_season_pages", "read_season_page", "unexplained"]
