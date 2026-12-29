"""Read-only search for roster changes that give teams the tournaments they are missing.

Starts from the shortages the readiness check counts, for any season, club or age group. Each
proposed change is checked by the canonical batch dry-run together with the changes proposed
before it, so the final list is one set that passes every rule at once. Nothing is written.

The same season, date and arguments always give the same answer: candidates are tried in a
fixed order, and the search stops after a number of checks, never after a time. Only
tournaments dated later than ``after`` (default today) can change. A shortage that is not solved carries the reason, and
the reason says whether the search looked at every candidate.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Mapping
from datetime import date
from typing import Any

from tournament_scheduler.infrastructure.canonical_season_store import SeasonStateError
from tournament_scheduler.participation.finished_periods import last_playable_dates
from tournament_scheduler.planning.date_policy import problem_forbidden_dates, problem_window
from tournament_scheduler.participation.shortages import is_settled
from tournament_scheduler.participation.targets import split_date_for
from tournament_scheduler.season.baseline_overlay import resolve_approval
from tournament_scheduler.season.state import canonical_state_revision

from .batch import batch_maintenance
from .shared import _resolve_plan_problem
from .shortage_changes import AgeGroupRosters, RosterChange, ShortageKey
from .slot_snapshot import PinnedSeasonService, assert_unchanged, evidence_token

DEFAULT_MAX_CHANGES = 10
#: Full rule checks per shortage and per search. One check takes about a second on a real season.
MAX_CHECKS_PER_SHORTAGE = 25
MAX_CHECKS = 60

SOLVED, REDUCED, OPEN = "solved", "reduced", "open"

#: Why a shortage is not solved, in words for the operator.
REASONS = {
    "team_withdrawn": "The team has withdrawn, so it does not need more tournaments.",
    "no_tournaments_left": "No tournament that can still be changed is left in this period.",
    "not_enough_places": "All tournaments in this period together have too few places. An extra tournament is needed.",
    "no_spare_places": "There is no open place the team can take, and no team that can give up a place.",
    "refused_by_rules": "There are possible changes, but each one breaks a rule. Rotations through several teams "
                        "are not tried here.",
    "search_limit": "The search stopped at its limit before it had tried every possible change.",
    "change_limit": "The proposal is full. Apply it, then search again.",
}


class _Search:
    def __init__(self, pinned: PinnedSeasonService, season: str, revision: str, max_changes: int) -> None:
        self._pinned, self._season, self._revision = pinned, season, revision
        self._max_changes = max_changes
        self.operations: list[Mapping[str, Any]] = []
        self.steps: list[dict[str, Any]] = []
        self.checks = 0
        self._touched: set[tuple[str, Any]] = set()
        #: Refusals of the proposal as it is now. An accepted change can make a refused one possible.
        self._refused: dict[tuple[Any, ...], list[str]] = {}
        self._checked: Counter[ShortageKey] = Counter()

    def solve_all(self, wanted: list[tuple[AgeGroupRosters, ShortageKey]]) -> dict[ShortageKey, dict[str, Any]]:
        """Go through the open shortages until a whole pass adds no change."""
        outcomes: dict[ShortageKey, dict[str, Any]] = {}
        size = -1
        while size != len(self.operations):
            size = len(self.operations)
            for rosters, key in wanted:
                if outcomes.get(key) != {}:
                    outcomes[key] = self.solve(rosters, key)
        return outcomes

    def solve(self, rosters: AgeGroupRosters, key: ShortageKey) -> dict[str, Any]:
        """Add accepted changes until the shortage is gone; report why when it is not."""
        while key in (now := rosters.shortages()):
            accepted, reason = None, ""
            refusals: Counter[str] = Counter()
            candidates = [c for c in rosters.changes_for(key) if not c.touched & self._touched]
            if not candidates:
                return {"reason": _no_candidate_reason(rosters, key), "refused_because": {}}
            if len(self.operations) >= self._max_changes:
                return {"reason": "change_limit", "refused_because": {}}
            for change in candidates:
                if change.order not in self._refused:
                    if self._checked[key] >= MAX_CHECKS_PER_SHORTAGE or self.checks >= MAX_CHECKS:
                        reason = "search_limit"
                        break
                    self._checked[key] += 1
                    self._refused[change.order] = self._check(change)
                if not self._refused[change.order]:
                    accepted = change
                    break
                refusals.update(self._refused[change.order])
            if accepted is None:
                return {"reason": reason or "refused_by_rules", "refused_because": dict(sorted(refusals.items()))}
            self._accept(rosters, accepted, now)
        return {}

    def _accept(self, rosters: AgeGroupRosters, change: RosterChange, before: Mapping[ShortageKey, Any]) -> None:
        rosters.apply(change)
        self.operations.append(change.operation)
        self._touched |= change.touched
        self._refused.clear()
        after = rosters.shortages()
        self.steps.append({
            "change": dict(change.operation),
            "helps": [
                {"club": key[0], "age_group": key[1], "scope": key[2], "missing_before": row["missing"],
                 "missing_after": after[key]["missing"] if key in after else 0}
                for key, row in before.items() if key not in after or after[key]["missing"] < row["missing"]
            ],
        })

    def _check(self, change: RosterChange) -> list[str]:
        """The rules that refuse the proposal with this change added; empty when all pass."""
        self.checks += 1
        # In a published season the operator approves each team that leaves before the proposal is applied.
        operations: list[Mapping[str, Any]] = [
            {**operation, "removal_reason": "proposal"} if "remove_team" in operation else operation
            for operation in (*self.operations, change.operation)
        ]
        try:
            report = batch_maintenance(
                self._pinned, season=self._season, operations=operations,
                scope=sorted({operation["tournament_id"] for operation in operations}),
                request_id="shortage-search", actor="shortage-search", dry_run=True,
                expected_revision=self._revision, include_booked_fairness=False)
        except SeasonStateError as exc:
            return [str(exc)]
        return [] if report["verdict"]["applicable"] else _refusal_codes(report)


def search_shortage_changes(
    service,
    *,
    season: str,
    after: str | None = None,
    club: str | None = None,
    age_group: str | None = None,
    skip_tournament_ids: Iterable[str] = (),
    max_changes: int = DEFAULT_MAX_CHANGES,
) -> dict[str, Any]:
    """Propose one rule-checked set of direct roster changes, for the largest shortages first."""

    if max_changes < 1:
        raise ValueError("max_changes must be at least 1")
    cutoff = date.fromisoformat(after).isoformat() if after else date.today().isoformat()
    snapshot = service.load(season)
    token = evidence_token(snapshot)
    schedule, decisions = snapshot.schedule, snapshot.decisions
    revision = canonical_state_revision(schedule, decisions)
    problem = _resolve_plan_problem(schedule, None, decisions)
    if problem is None or not problem.get("teams"):
        raise SeasonStateError("Shortage search needs the promoted verification context with the registered teams")
    # A misspelled filter would look like "no shortages".
    for name, value, field in (("club", club, "club"), ("age group", age_group, "age_group")):
        if value and value not in {str(team.get(field) or "") for team in problem["teams"]}:
            raise SeasonStateError(f"No registered team has the {name} {value!r}")
    plan = schedule.get("plan") or {}
    skipped = {str(item) for item in skip_tournament_ids}
    unknown = skipped - {str(t.get("id") or "") for t in plan.get("tournaments") or []}
    if unknown:
        raise SeasonStateError(f"Unknown tournament id in canonical schedule: {', '.join(sorted(unknown))}")
    changeable, locked = _changeable(plan, decisions, cutoff, skipped)

    search = _Search(PinnedSeasonService(snapshot), season, revision, max_changes)
    groups = {
        group: AgeGroupRosters(plan, problem, group, changeable)
        for group in sorted({str(team.get("age_group") or "") for team in problem["teams"]})
        if not age_group or group == age_group
    }
    before = {group: rosters.shortages() for group, rosters in groups.items()}
    tournaments = plan.get("tournaments") or []
    last_day = last_playable_dates(
        problem_window(problem), problem_forbidden_dates(problem), split_date_for(problem, tournaments), tournaments
    )
    unsettled = [
        (groups[group], key)
        for group, ledger in before.items()
        for key in sorted(ledger, key=lambda k: (-ledger[k]["missing"], k))
        if not is_settled(ledger[key]) and club in (None, key[0])
    ]
    # Nothing can be done about a period without a possible day after the cutoff, so it is only counted.
    wanted = [item for item in unsettled if last_day.get(item[1][2], "9999") > cutoff]
    outcomes = search.solve_all(wanted)
    remaining = {group: rosters.shortages() for group, rosters in groups.items()}
    rows = [
        _row(groups[key[1]], key, before[key[1]][key], remaining[key[1]].get(key), outcome)
        for key, outcome in sorted(outcomes.items(), key=lambda item: (item[0][1], item[0]))
    ]
    assert_unchanged(service, season, snapshot, token)
    return {
        "season": season,
        "canonical_state_revision": revision,
        "considered_after": cutoff,
        "filters": {"club": club, "age_group": age_group, "skip_tournament_ids": sorted(skipped)},
        "limits": {"max_changes": max_changes, "max_checks": MAX_CHECKS,
                   "max_checks_per_shortage": MAX_CHECKS_PER_SHORTAGE},
        "checks": search.checks,
        # False when a limit hid candidates: an unsolved shortage may then still have a solution.
        "complete": not any(row.get("reason") in ("search_limit", "change_limit") for row in rows),
        "locked_tournament_ids": locked,
        "shortage_count": len(rows),
        "finished_shortage_count": len(unsettled) - len(wanted),
        "counts": dict(sorted(Counter(row["status"] for row in rows).items())),
        "counts_by_reason": dict(sorted(Counter(row["reason"] for row in rows if row.get("reason")).items())),
        "shortages": rows,
        # Checked together, in this order. Preview them again before a person applies them.
        "changes": search.operations,
        "steps": search.steps,
    }


def _changeable(plan: Mapping[str, Any], decisions: Mapping[str, Any], cutoff: str, skipped: set[str]
                ) -> tuple[frozenset[str], list[str]]:
    """Tournaments after the cutoff whose teams may change, and those a participant lock holds."""
    changeable, locked = set(), []
    for tournament in plan.get("tournaments") or []:
        tid = str(tournament.get("id") or "")
        if tournament.get("cancelled") or str(tournament.get("date") or "") <= cutoff or tid in skipped:
            continue
        if resolve_approval(decisions.get("decisions", {}).get(tid, {}), tournament)["participants_locked"]:
            locked.append(tid)
        else:
            changeable.add(tid)
    return frozenset(changeable), sorted(locked)


def _no_candidate_reason(rosters: AgeGroupRosters, key: ShortageKey) -> str:
    if not rosters.has_changeable(key[2]):
        return "no_tournaments_left"
    if rosters.withdrawn(key):
        return "team_withdrawn"
    return "not_enough_places" if rosters.missing_places(key[2]) else "no_spare_places"


def _row(rosters: AgeGroupRosters, key: ShortageKey, before: Mapping[str, Any], after: Mapping[str, Any] | None,
         outcome: Mapping[str, Any]) -> dict[str, Any]:
    left = after["missing"] if after else 0
    row = {
        "club": key[0], "age_group": key[1], "scope": key[2], "missing": before["missing"], "missing_after": left,
        "status": SOLVED if not left else REDUCED if left < before["missing"] else OPEN,
    }
    if left:
        row.update(reason=outcome["reason"], explanation=REASONS[outcome["reason"]])
        if outcome["refused_because"]:
            row["refused_because"] = outcome["refused_because"]
        if outcome["reason"] == "not_enough_places":
            row["missing_places_in_age_group"] = rosters.missing_places(key[2])
            row["places_per_tournament"] = rosters.capacity
    return row


def _refusal_codes(report: Mapping[str, Any]) -> list[str]:
    """The stable codes behind a refusal, each once."""
    codes = [v.get("code") for v in (report["verification_result"].get("classification") or {}).get("blocking")
             or report["verification_result"].get("violations") or []]
    for name in ("lock_violations", "change_protection_violations", "request_constraint_regressions",
                 "hosting_responsibility_transfers"):
        codes.extend(row.get("code") or name for row in report.get(name) or [])
    codes.extend(row.get("code") for row in report["regression_acceptance"].get("unaccepted_regressions") or [])
    named = sorted({str(code) for code in codes if code})
    return named or [name for name, ok in report["verdict"]["checks"].items() if not ok]


__all__ = ["DEFAULT_MAX_CHANGES", "MAX_CHECKS", "MAX_CHECKS_PER_SHORTAGE", "REASONS", "search_shortage_changes"]
