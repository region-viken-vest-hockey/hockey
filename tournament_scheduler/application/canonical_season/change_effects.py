"""Combine recorded change evidence with the current state into operator-facing effects.

The before and after of a change are read from its evidence only. The current state is
used for one separate question: whether an effect still stands. A later commit can
therefore never be mistaken for something the change itself did.
"""

from __future__ import annotations

from typing import Any, Iterable, Mapping

from tournament_scheduler.season.findings_comparison import BUCKETS

from .change_evidence import COUNT_KEYS, unpack_counts
from .change_selection import RecordedChange

REGRESSION_BUCKETS = ("introduced", "worsened", "materially_modified")

INTENDED_RESOLVED = "resolved"


def accepted_regressions(changes: Iterable[RecordedChange]) -> dict[str, list[str]]:
    """Regression codes the operator accepted when applying, by ``club|team|age group``."""

    accepted: dict[str, set[str]] = {}
    for change in changes:
        nested = change.details.get("regression_acceptance")
        records = change.details.get("accepted_regressions") or (
            nested.get("accepted_regressions") if isinstance(nested, Mapping) else None
        )
        for record in records or []:
            if isinstance(record, Mapping) and record.get("consequence"):
                accepted.setdefault(str(record["consequence"]), set()).add(str(record.get("code") or ""))
    return {team: sorted(codes) for team, codes in accepted.items()}


def _net_rows(changes: Iterable[RecordedChange]) -> dict[str, tuple[str, dict[str, Any]]]:
    """``{finding id: (bucket, row)}`` over all changes, from first before to last after."""

    net: dict[str, tuple[str, dict[str, Any]]] = {}
    for change in changes:
        recorded = (change.evidence or {}).get("findings") or {}
        for bucket in BUCKETS:
            for row in recorded.get(bucket) or []:
                key = str(row["id"])
                merged = {**row, "before": row.get("before"), "after": row.get("after")}
                if key in net:
                    merged["before"] = net[key][1]["before"]
                    net[key] = (_net_bucket(merged["before"], merged["after"], bucket), merged)
                else:
                    net[key] = (bucket, merged)
    return {key: entry for key, entry in net.items() if entry[0]}


def _net_bucket(before: float | None, after: float | None, last_bucket: str) -> str:
    if before is None:
        return "introduced" if after is not None else ""
    if after is None:
        return "resolved"
    if before == after:
        return "materially_modified" if last_bucket == "materially_modified" else ""
    return "worsened" if after > before else "improved"


def _still_stands(bucket: str, row: Mapping[str, Any], now: Mapping[str, Any] | None) -> bool:
    if bucket == "resolved" or now is None:
        return bucket in ("resolved", "improved") and now is None
    if bucket == "improved":
        return now["score"] <= row["after"]
    if bucket == "worsened" and row["before"] != row["after"]:
        return now["score"] > row["before"]
    return True


def finding_effects(
    changes: list[RecordedChange],
    current_rows: Mapping[str, Mapping[str, Any]],
    labels: Mapping[str, str],
) -> dict[str, Any]:
    """Findings the selected changes resolved, introduced, worsened or improved."""

    accepted = accepted_regressions(changes)
    buckets: dict[str, list[dict[str, Any]]] = {bucket: [] for bucket in BUCKETS}
    for key, (bucket, row) in sorted(_net_rows(changes).items()):
        now = current_rows.get(key)
        buckets[bucket].append(
            {
                "finding_id": key,
                "before": row["before"],
                "after": row["after"],
                "actionable": not row.get("diagnostic", False),
                "still_stands": _still_stands(bucket, row, now),
                "message": str((now or {}).get("message") or labels.get(key, "")),
                "accepted_regressions": accepted.get(str((now or {}).get("team") or ""), []),
            }
        )
    first, last = ((change.evidence or {})["findings"] for change in (changes[0], changes[-1]))
    return {
        "open_before": first["open"][0],
        "open_after": last["open"][1],
        "open_now": sum(1 for row in current_rows.values() if row["actionable"]),
        "counts": {
            **{bucket: len(rows) for bucket, rows in buckets.items()},
            "unchanged": last["unchanged"] if len(changes) == 1 else None,
        },
        "buckets": buckets,
    }


def intended_findings(
    finding_ids: Iterable[str],
    effects: Mapping[str, Any],
    current_rows: Mapping[str, Mapping[str, Any]],
    labels: Mapping[str, str],
    *,
    exact: bool,
) -> list[dict[str, Any]]:
    """What happened to each finding the change was meant to resolve."""

    located = {
        row["finding_id"]: (bucket, row) for bucket, rows in effects["buckets"].items() for row in rows
    }
    results = []
    for finding_id in finding_ids:
        bucket, row = located.get(finding_id, (None, {}))
        if bucket == "resolved":
            status = INTENDED_RESOLVED if row["still_stands"] else "reappeared"
        elif bucket is not None:
            status = bucket
        elif finding_id in current_rows:
            status = "unchanged"
        else:
            # Absent now and untouched by the change. With no later commit it was never
            # open; otherwise something later may have closed it.
            status = "not_open_before" if exact else "not_attributable"
        message = str((current_rows.get(finding_id) or {}).get("message") or labels.get(finding_id, ""))
        results.append({"finding_id": finding_id, "status": status, "message": message})
    return results


def team_effects(changes: list[RecordedChange]) -> list[dict[str, Any]]:
    """Planned and booked participation per affected team, before and after."""

    accepted = accepted_regressions(changes)
    teams: dict[str, dict[str, dict[str, dict[str, int]]]] = {}
    for change in changes:
        for row in (change.evidence or {}).get("teams") or []:
            bases = teams.setdefault(str(row["team"]), {})
            for basis in ("planned", "booked"):
                before, after = unpack_counts(row[basis])
                entry = bases.setdefault(basis, {"before": before, "delta": dict.fromkeys(COUNT_KEYS, 0)})
                entry["delta"] = {key: entry["delta"][key] + after[key] - before[key] for key in COUNT_KEYS}
    results = []
    for team, bases in sorted(teams.items()):
        if not any(any(entry["delta"].values()) for entry in bases.values()):
            continue  # the selected changes cancel out for this team
        club, label, age_group = team.split("|")
        for entry in bases.values():
            entry["after"] = {key: entry["before"][key] + entry["delta"][key] for key in COUNT_KEYS}
        results.append(
            {
                "club": club,
                "team": label,
                "age_group": age_group,
                **bases,
                "accepted_regressions": accepted.get(team, []),
            }
        )
    return results


__all__ = [
    "INTENDED_RESOLVED",
    "REGRESSION_BUCKETS",
    "accepted_regressions",
    "finding_effects",
    "intended_findings",
    "team_effects",
]
