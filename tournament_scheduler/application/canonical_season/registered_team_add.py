"""Revision-bound canonical addition of a late-registered team.

Flow: authoritative baseline -> candidate in memory (pool + provenance only)
-> classified verification against the same baseline -> preview -> atomic
commit bound to the reviewed revision -> reload/verify. No placement,
approval, booking, lock, participant or tournament is touched, and the
planner is never invoked.
"""

from __future__ import annotations

import copy
from typing import Any, Mapping

from tournament_scheduler.infrastructure.canonical_season_store import CanonicalSeasonSnapshot
from tournament_scheduler.pipeline.fingerprints import stable_payload_sha256
from tournament_scheduler.season.state import canonical_state_revision

from .registered_team_pool import (
    DEFAULT_REGISTRATION_INPUT,
    RegisteredTeamPoolRefusal,
    admit_late_team,
    parse_effective_date,
    pending_registrations,
    registration_identities,
    team_ref,
)
from .shared import _now_iso, _operator_identity, _resolve_plan_problem
from .single_operation_gate import verify_single_operation_candidate

EVENT = "registered_team_added"
_VOLATILE_DECISION_KEYS = ("history", "updated_at", "schedule_fingerprint", "canonical_state_revision")


def _preservation_proof(before: Mapping[str, Any], after: Mapping[str, Any], before_d, after_d) -> dict[str, Any]:
    """Compare the before/after canonical snapshots outside the pool and history."""

    def tournaments(schedule: Mapping[str, Any]) -> dict[str, Any]:
        return {
            str(t.get("id")): t
            for t in (schedule.get("plan") or {}).get("tournaments") or []
            if isinstance(t, Mapping)
        }

    old, new = tournaments(before), tournaments(after)
    changed = sorted(i for i in set(old) | set(new) if old.get(i) != new.get(i))
    strip = lambda d: {k: v for k, v in d.items() if k not in _VOLATILE_DECISION_KEYS}  # noqa: E731
    return {
        "plan_unchanged": before.get("plan") == after.get("plan"),
        "tournament_ids_changed": changed,
        "decisions_unchanged_except_history": strip(before_d) == strip(after_d),
        "tournament_count": len(old),
    }


def add_registered_team(
    service,
    *,
    season: str,
    club: str,
    label: str,
    age_group: str,
    effective_from: str,
    request_id: str,
    registration_input: str = DEFAULT_REGISTRATION_INPUT,
    actor: str | None = None,
    note: str = "",
    dry_run: bool = False,
    expected_revision: str | None = None,
) -> dict[str, Any]:
    """Add one registered team to the canonical pool, or preview/refuse/no-op."""

    snapshot = service.load(season)
    schedule, decisions = snapshot.schedule, snapshot.decisions
    context = schedule.get("verification_context")
    problem = context.get("problem") if isinstance(context, Mapping) else None
    if not isinstance(problem, Mapping):
        raise RegisteredTeamPoolRefusal("no_promoted_problem", "the season has no promoted verification-context problem")
    before_revision = canonical_state_revision(schedule, decisions)
    if not dry_run and not expected_revision:
        raise RegisteredTeamPoolRefusal(
            "expected_revision_required", "apply must be bound to the revision reviewed in the dry-run"
        )
    if expected_revision and str(expected_revision) != before_revision:
        raise RegisteredTeamPoolRefusal(
            "stale_revision",
            f"expected revision {expected_revision} is no longer current ({before_revision}); preview again",
        )
    effective = parse_effective_date(effective_from)
    registered = registration_identities(registration_input)
    action, identity = admit_late_team(problem, registered, club=club, label=label, age_group=age_group)
    report: dict[str, Any] = {
        "season": season,
        "dry_run": dry_run,
        "request_id": request_id,
        "team": team_ref(identity),
        "effective_from": effective,
        "status": "noop" if action == "noop" else ("preview" if dry_run else "applied"),
        "before_canonical_revision": before_revision,
        "pending_registrations": [team_ref(i) for i in pending_registrations(problem, registered)],
    }
    if action == "noop":
        report["verdict"] = {"status": "noop", "applicable": False, "blockers": []}
        return report

    updated_schedule = copy.deepcopy(schedule)
    updated_context = updated_schedule["verification_context"]
    new_problem = copy.deepcopy(dict(problem))
    new_problem["teams"] = [*new_problem.get("teams", []), team_ref(identity)]
    updated_context["problem"] = new_problem
    updated_context["problem_fingerprint"] = stable_payload_sha256(new_problem)
    promoted_from = updated_schedule.get("promoted_from")
    if isinstance(promoted_from, dict):
        promoted_from["verification_context_problem_fingerprint"] = updated_context["problem_fingerprint"]
    now = _now_iso()
    provenance = {
        **team_ref(identity),
        "effective_from": effective,
        "request_id": request_id,
        "actor": _operator_identity(actor),
        "recorded_at": now,
        "registration_input": str(registration_input),
        "before_canonical_revision": before_revision,
    }
    updated_context["registered_team_additions"] = [
        *updated_context.get("registered_team_additions", []),
        provenance,
    ]
    updated_decisions = copy.deepcopy(decisions)
    updated_decisions["updated_at"] = now
    updated_decisions.setdefault("history", []).append(
        {
            "event": EVENT,
            "tournament_id": "",
            "actor": _operator_identity(actor),
            "at": now,
            "tournament_fingerprint": None,
            "previous_fingerprint": schedule.get("fingerprint"),
            "schedule_fingerprint": schedule.get("fingerprint"),
            "note": note or "",
            "details": dict(provenance),
        }
    )

    plan = schedule.get("plan") or {}
    result = verify_single_operation_candidate(
        plan,
        copy.deepcopy(plan),
        _resolve_plan_problem(schedule, None, decisions),
        candidate_problem=_resolve_plan_problem(updated_schedule, None, updated_decisions),
    )
    proof = _preservation_proof(schedule, updated_schedule, decisions, updated_decisions)
    blockers = [str(v.get("message") or v.get("code")) for v in result.get("violations") or []] if not result.get("ok", True) else []
    if not (proof["plan_unchanged"] and proof["decisions_unchanged_except_history"]) or proof["tournament_ids_changed"]:
        blockers.append("candidate would change canonical state beyond the registered pool")
    report.update(
        verification_result=result,
        preservation_proof=proof,
        verdict={"status": "blocked" if blockers else "ok", "applicable": not blockers, "blockers": blockers},
    )
    if blockers:
        if dry_run:
            return report
        raise RegisteredTeamPoolRefusal("candidate_not_admissible", "; ".join(blockers))
    if dry_run:
        return report

    committed = service._commit(
        CanonicalSeasonSnapshot(
            season=snapshot.season,
            schedule=updated_schedule,
            decisions=updated_decisions,
            export_context=snapshot.export_context,
        ),
        expected_revision=before_revision,
    )
    reloaded = service.load(season)
    pool_after = [t for t in reloaded.schedule["verification_context"]["problem"]["teams"]]
    report["reload_verified"] = team_ref(identity) in pool_after and reloaded.schedule.get("plan") == schedule.get("plan")
    report["canonical_state_revision"] = canonical_state_revision(committed.schedule, committed.decisions)
    return report
