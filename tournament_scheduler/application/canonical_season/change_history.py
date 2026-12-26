"""What was changed in a season, by whom and why: a compact view of the change-request ledger.

The ledger decides which request a change belongs to and whether the request is settled. This view
selects the latest entries for a team, a tournament or the open ones, and leaves out the evidence
that a reader does not need for that question.
"""

from __future__ import annotations

from typing import Any, Mapping

from .changes import change_request_ledger

MAX_ENTRIES = 50
OPEN_STATUSES = frozenset({"needs_action", "partially_resolved", "unknown"})
_CONSTRAINT_FIELDS = ("type", "status", "satisfied", "teams", "date_from", "date_to", "min_days")


def change_history(service, *, season: str, team: str | None = None, tournament_id: str | None = None,
                   open_only: bool = False, limit: int = 20) -> dict[str, Any]:
    """The matching requests, newest first. ``team`` matches a part of the club or the team name."""
    if not 1 <= limit <= MAX_ENTRIES:
        raise ValueError(f"limit must be 1 to {MAX_ENTRIES}")
    ledger = change_request_ledger(service, season=season)
    # Without a request id, a change has its own entry and its protections share another one.
    entries = [entry for entry in ledger["requests"]
               if entry["request_id"] or entry["mutations"] or entry["constraints"] or entry["withdrawals"]]
    if tournament_id is not None:
        known = {str(t.get("id")) for t in service.load(season).schedule["plan"].get("tournaments", [])}
        entries = [entry for entry in entries if tournament_id in entry["affected_tournaments"]]
        if not entries and tournament_id not in known:
            raise ValueError(f"unknown tournament {tournament_id!r}")
    if team is not None:
        wanted = team.strip().casefold()
        if not wanted:
            raise ValueError("team must be the name of a club or a team")
        entries = [entry for entry in entries if any(wanted in key.casefold() for key in _teams(entry))]
    if open_only:
        entries = [entry for entry in entries if entry["status"] in OPEN_STATUSES]
    rows = sorted((_row(entry) for entry in entries), key=lambda row: row["recorded_at"] or "", reverse=True)
    return {
        "season": season, "canonical_state_revision": ledger["canonical_state_revision"],
        "matching": len(rows), "open": sum(row["status"] in OPEN_STATUSES for row in rows),
        "entries": rows[:limit],
    }


def _teams(entry: Mapping[str, Any]) -> list[str]:
    """Teams the entry names; a protected date or time is listed there under its tournament id."""
    return [key for key in entry["affected_teams"] if key.split(":")[0] not in entry["affected_tournaments"]]


def _row(entry: Mapping[str, Any]) -> dict[str, Any]:
    times = [m["recorded_at"] for m in entry["mutations"] if m.get("recorded_at")]
    row = {
        "request_id": entry["request_id"],
        "recorded_at": max(times, default=entry["created_at"]),
        "by": entry["actors"], "reason": entry["notes"], "status": entry["status"],
        "tournament_ids": entry["affected_tournaments"],
        "changes": [change for mutation in entry["mutations"] for change in _changes(mutation)],
        "requests": [{name: c[name] for name in _CONSTRAINT_FIELDS if c.get(name) not in (None, [])}
                     for c in entry["constraints"]],
    }
    return {name: value for name, value in row.items() if value != [] or name == "tournament_ids"}


def _changes(mutation: Mapping[str, Any]) -> list[dict[str, Any]]:
    details, common = mutation["details"], {"tournament_id": mutation["tournament_id"]}
    if mutation["event"] == "batch_maintenance":
        return [{name: value for name, value in operation.items() if value not in (None, False)}
                for operation in details.get("operations") or []]
    if mutation["event"] == "move":
        before, after = details.get("before") or {}, details.get("after") or {}
        changed = [name for name in after if before.get(name) != after[name]]
        return [{"op": "move", **common, "from": {n: before.get(n) for n in changed}, "to": {n: after[n] for n in changed}}]
    named = {name: details[name] for name in ("removed_team", "added_team", "restored_team") if details.get(name)}
    return [{"op": mutation["event"], **{k: v for k, v in common.items() if v}, **named}]
