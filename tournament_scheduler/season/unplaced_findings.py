"""Season findings for tournaments that have no place in the schedule."""

from __future__ import annotations

from typing import Any, Dict, List, Mapping, Optional

from tournament_scheduler.placement.infeasibility import (
    coverage_from_proof,
    proof_is_current,
    proofs_by_obligation,
    stale_coverage_from_proof,
)
from tournament_scheduler.placement.planning_leftovers import (
    PLANNING_LEFTOVER_KEY,
    is_planning_leftover,
    published_tournament_ids,
)
from tournament_scheduler.repair.unplaced_placement import (
    obligation_search_coverage,
    unplaced_placement_search_capability,
)

MANUAL_PLACEMENT = "manual_placement"


def _unplaced_findings(
    plan: Mapping[str, Any],
    problem: Optional[Mapping[str, Any]] = None,
    *,
    decisions: Optional[Mapping[str, Any]] = None,
) -> List[Dict[str, Any]]:
    """Findings for genuine unplaced obligations (no tournament exists).

    A tournament the deterministic slot search could not place is not a
    scheduled tournament with a marker; it only exists as structured planning
    work in ``unresolved_tournament_placements``. Own the stable finding id the
    planner assigned it (``placement.findings``), never a synthetic tournament
    id, so the obligation stays visible/actionable without a fake placement.
    """
    out: List[Dict[str, Any]] = []

    proofs = proofs_by_obligation(decisions) if decisions else {}
    capability = unplaced_placement_search_capability()
    published_ids = published_tournament_ids(decisions)
    for entry in plan.get("unresolved_tournament_placements") or []:
        if not isinstance(entry, Mapping):
            continue
        finding_id = str(entry.get("id") or "")
        if not finding_id:
            # Older/hand-built records without a canonical id: derive the same
            # stable identity shape from the finding's own scope rather than
            # hiding the obligation.
            finding_id = (
                f"unplaced_placement:{entry.get('age_group') or '?'}:"
                f"{entry.get('date') or '?'}"
            )
        coverage = obligation_search_coverage(plan, problem or {}, entry, allow_search=False)
        proof = proofs.get(finding_id)
        if proof is not None:
            is_current, stale_reason = proof_is_current(
                proof,
                plan=plan,
                problem=problem or {},
                obligation=entry,
                current_capability=capability,
            )
            coverage = (
                coverage_from_proof(proof)
                if is_current
                else stale_coverage_from_proof(proof, reason=stale_reason, fallback=coverage)
            )
        out.append(
            {
                "finding_id": finding_id,
                "code": "unplaced_tournament_placement",
                "category": MANUAL_PLACEMENT,
                "severity": "unresolved",
                "age_group": entry.get("age_group"),
                "date": entry.get("date"),
                "host_club": entry.get("responsible_host"),
                "responsible_host": entry.get("responsible_host"),
                "reason": entry.get("reason"),
                "search_attempted": bool(entry.get("search_attempted")),
                "bounded_repair_exhausted": bool(entry.get("bounded_repair_exhausted")),
                # A planner exhaustion claim written by a superseded search is
                # not current evidence: surface it as stale/retryable rather
                # than indistinguishable from a fresh result.
                "bounded_repair_exhausted_stale": bool(coverage.get("capability_stale")),
                "search_capability": dict(entry.get("search_capability") or {}),
                # The planner's own ``bounded_repair_exhausted`` flag describes
                # only the search it actually ran. The supported ladder is
                # broader, so report what this capability can still attempt
                # instead of letting that flag read as global infeasibility.
                "search_coverage": coverage,
                PLANNING_LEFTOVER_KEY: is_planning_leftover(entry, decisions, published_ids),
                "message": (
                    f"{entry.get('age_group') or '?'} on {entry.get('date') or '?'} could not be "
                    f"placed automatically; responsible host {entry.get('responsible_host') or 'unknown'} "
                    "keeps the hosting obligation"
                ),
            }
        )
    return out
