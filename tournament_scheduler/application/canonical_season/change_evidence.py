"""Compact evidence of what one applied schedule change did, recorded at its commit.

The state before a change is not kept anywhere the Git-free store can rely on: history
records what an operation did, not the findings it started from. The commit boundary is
the one place that holds both states, so the comparison is made there and only its
result is stored: ids of the findings that changed, counts, a short digest of the
complete set, and the participation of the teams whose participation changed.

The evidence is stored beside the event's ``details``. Decision history is not part of
the canonical-state revision and published-baseline replay reads ``details`` only, so
the evidence cannot change either of them.
"""

from __future__ import annotations

from copy import deepcopy
from typing import Any, Mapping

from tournament_scheduler.pipeline.fingerprints import stable_payload_sha256
from tournament_scheduler.season.findings_comparison import (
    BUCKETS,
    classify_findings_change,
    finding_rows,
    rows_digest,
)
from tournament_scheduler.season.state import canonical_state_revision

EVIDENCE_KEY = "change_evidence"
EVIDENCE_SCHEMA = "canonical-change-evidence/1"

# History events of the operations that change tournaments on request. A team rename is
# left out on purpose: it changes the identities that finding ids are built from.
CHANGE_EVENTS = frozenset(
    {
        "batch_maintenance",
        "fill_guest_slot",
        "move",
        "participant_removal",
        "participant_replacement",
        "participant_restoration",
        "participant_swap",
        "release_guest_slot",
        "repair_option_applied",
        "reserve_guest_slot",
        "team_retirement",
    }
)

_DIGEST_FIELDS = ("date", "start_time", "arena", "host_club", "cancelled", "participants", "guest_slots")
COUNT_KEYS = ("season", "before_christmas", "after_christmas")


def tournament_digests(plan: Mapping[str, Any]) -> dict[str, str]:
    """Short identity of each tournament's placement, roster and cancellation state."""

    from tournament_scheduler.publication.projection_guard import tournament_projection

    return {
        tournament_id: stable_payload_sha256({key: entry.get(key) for key in _DIGEST_FIELDS})[:16]
        for tournament_id, entry in tournament_projection(plan, strict=False).items()
    }


def state_findings(season: str, schedule: Mapping[str, Any], decisions: Mapping[str, Any]) -> dict[str, Any]:
    """Findings of one loaded state, exactly as ``season findings`` reports them."""

    from tournament_scheduler.season.findings_report import findings_report
    from tournament_scheduler.season.maintenance_context import maintenance_context_from_state

    # The overlay projections may write into the payloads they are given.
    context = maintenance_context_from_state(deepcopy(dict(schedule)), deepcopy(dict(decisions)))
    report = findings_report(season, *context)
    _schedule, _decisions, plan, problem = context
    return {
        "plan": plan,
        "problem": problem,
        "decisions": decisions,
        "findings": report["findings"],
        "verification_ok": report["verification_ok"],
        "rows": finding_rows(report["findings"], plan, decisions),
    }


def _pack_counts(before: Mapping[str, Any], after: Mapping[str, Any]) -> list[str]:
    """``["7/3/4", "6/3/3"]`` (season/before/after Christmas), or one entry when equal."""

    sides = ["/".join(str(int(side.get(key, 0))) for key in COUNT_KEYS) for side in (before, after)]
    return sides if sides[0] != sides[1] else sides[:1]


def unpack_counts(packed: list[str]) -> tuple[dict[str, int], dict[str, int]]:
    """Invert :func:`_pack_counts` into before and after counts."""

    sides: list[dict[str, int]] = [dict(zip(COUNT_KEYS, map(int, text.split("/")))) for text in packed]
    return sides[0], sides[-1]


def _team_rows(before: Mapping[str, Any], after: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Planned and booked participation of every team whose participation changed."""

    from .booked_fairness import impacted_booked_fairness
    from .repair_consequences import _affected_identities, _changed_tournament_ids
    from .replacement import _affected_participation_counts

    plans = before["plan"], after["plan"]
    planned = _affected_participation_counts(*plans, tuple(_affected_identities(*plans)), after["problem"])
    fairness = impacted_booked_fairness(
        before_plan=before["plan"],
        candidate_plan=after["plan"],
        before_decisions=before["decisions"],
        after_decisions=after["decisions"],
        problem=after["problem"],
        changed_ids=sorted(_changed_tournament_ids(*plans)),
    )
    booked = {(row["club"], row["team"], row["age_group"]): row for row in fairness["impacted_teams"]}
    rows = []
    for entry in planned.values():
        identity = (entry["identity"]["club"], entry["identity"]["label"], entry["identity"]["age_group"])
        row = booked.get(identity, {})
        counts = {
            "planned": [entry[side] for side in ("before", "after")],
            "booked": [
                {"season": row.get(f"{side}_booked", 0), **(row.get(f"{side}_booked_halves") or {})}
                for side in ("before", "after")
            ],
        }
        packed = {basis: _pack_counts(*sides) for basis, sides in counts.items()}
        if any(len(sides) == 2 for sides in packed.values()):
            rows.append({"team": "|".join(identity), **packed})
    return rows


def build_change_evidence(
    season: str,
    before: Any,
    after_schedule: Mapping[str, Any],
    after_decisions: Mapping[str, Any],
) -> dict[str, Any]:
    """Compare the state before and after one commit and return the bounded record."""

    old = state_findings(season, before.schedule, before.decisions)
    new = state_findings(season, after_schedule, after_decisions)
    buckets = classify_findings_change(
        old["findings"], new["findings"], old["plan"], new["plan"], after_decisions
    )
    old_rows, new_rows = old["rows"], new["rows"]
    for key in old_rows.keys() & new_rows.keys() - buckets.keys():
        # Same size, but no longer covered by the fact or decision that made it diagnostic.
        if new_rows[key]["actionable"] and not old_rows[key]["actionable"]:
            buckets[key] = "worsened"
    changes: dict[str, list[dict[str, Any]]] = {bucket: [] for bucket in BUCKETS}
    for key, bucket in sorted(buckets.items()):
        row: dict[str, Any] = {"id": key}
        for side, rows in (("before", old_rows), ("after", new_rows)):
            if key in rows:
                row[side] = rows[key]["score"]
        if not (new_rows if key in new_rows else old_rows).get(key, {}).get("actionable", True):
            row["diagnostic"] = True
        changes[bucket].append(row)
    digests_before, digests_after = tournament_digests(old["plan"]), tournament_digests(new["plan"])
    return {
        "schema": EVIDENCE_SCHEMA,
        "before_revision": canonical_state_revision(before.schedule, before.decisions),
        "after_revision": canonical_state_revision(after_schedule, after_decisions),
        "tournaments": {
            key: digests_after.get(key)
            for key in sorted(digests_before.keys() | digests_after.keys())
            if digests_before.get(key) != digests_after.get(key)
        },
        "verification_ok": new["verification_ok"],
        "findings": {
            "open": [_open_count(old_rows), _open_count(new_rows)],
            "unchanged": len(old_rows.keys() & new_rows.keys() - buckets.keys()),
            "digest": rows_digest(new_rows),
            **{bucket: rows for bucket, rows in changes.items() if rows},
        },
        "teams": _team_rows(old, new),
    }


def _open_count(rows: Mapping[str, Mapping[str, Any]]) -> int:
    return sum(1 for row in rows.values() if row["actionable"])


def record_change_evidence(service, season: str, schedule: Mapping[str, Any], decisions: dict[str, Any]) -> None:
    """Attach evidence to the schedule-change event this commit adds, if it adds one.

    ``decisions`` already carries the revision it is committed under. The state before
    the change is read from the store itself. Evidence is diagnostic: when it cannot be
    produced, the reason is recorded and the commit goes on, so the change is later
    reported as not checkable and never blocked or guessed.
    """

    history = decisions.get("history") or []
    if not history or not isinstance(history[-1], Mapping) or history[-1].get("event") not in CHANGE_EVENTS:
        return
    if EVIDENCE_KEY in history[-1]:
        return
    try:
        before = service.store.load(season)
        if len(before.decisions.get("history") or []) >= len(history):
            return
        evidence = build_change_evidence(season, before, schedule, decisions)
    except Exception as exc:  # noqa: BLE001 - diagnostic evidence must never block a verified commit
        evidence = {"schema": EVIDENCE_SCHEMA, "unavailable": f"{type(exc).__name__}: {exc}"[:200]}
    decisions["history"] = [*history[:-1], {**history[-1], EVIDENCE_KEY: evidence}]


__all__ = [
    "CHANGE_EVENTS",
    "EVIDENCE_KEY",
    "EVIDENCE_SCHEMA",
    "build_change_evidence",
    "record_change_evidence",
    "state_findings",
    "tournament_digests",
    "unpack_counts",
]
