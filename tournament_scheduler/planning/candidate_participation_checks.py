"""How often each team plays: a hard maximum, and targets that are goals."""

from __future__ import annotations

from typing import Any, Dict, List, Mapping, Optional

from tournament_scheduler.participation.targets import SEASON_SCOPE, evaluate_participation
from tournament_scheduler.planning.candidate_findings import Findings
from tournament_scheduler.planning.candidate_identity import TeamIdentity, _display_label
from tournament_scheduler.season.waivers import find_participation_waiver


def _participation_search_evidence(
    problem: Optional[Mapping[str, Any]],
) -> Optional[Mapping[TeamIdentity, Any]]:
    """Return the per-team search/acceptance evidence carried by *problem*.

    Canonical season maintenance injects persisted operator acceptances here so
    the same independent verifier that classifies every other deviation also
    honours an explicit ``operator_accepted`` decision. The field is optional:
    an ordinary planner problem carries no acceptances and keeps the exact
    previous classification behaviour.
    """
    if not isinstance(problem, Mapping):
        return None
    evidence = problem.get("participation_search_evidence")
    return evidence if isinstance(evidence, Mapping) else None


def evaluate_candidate_participation(candidate: Mapping[str, Any], problem: Mapping[str, Any]) -> Any:
    """The canonical participation evaluation, with the operator acceptances the problem carries.

    Targets are strong goals, not legality. A deviation is evidence; only an explicit hard maximum
    is a rule, and an operator can waive it.
    """
    return evaluate_participation(candidate, problem, search_evidence=_participation_search_evidence(problem))


def check_hard_maximum(
    evaluation: Any,
    problem: Mapping[str, Any],
    tournament_ids: Mapping[TeamIdentity, List[str]],
    findings: Findings,
) -> List[Dict[str, Any]]:
    """Report each team over its hard maximum, and return those that an operator waived."""
    waived_violations: List[Dict[str, Any]] = []
    for hard_max_violation in evaluation.hard_max_violations:
        identity = (
            str(hard_max_violation.get("club") or ""),
            str(hard_max_violation.get("label") or ""),
            str(hard_max_violation.get("age_group") or ""),
        )
        message = str(hard_max_violation.get("message") or "participation hard maximum exceeded")
        waiver = find_participation_waiver(
            problem,
            identity=identity,
            half=None,
            actual=int(hard_max_violation.get("actual") or 0),
            configured=int(hard_max_violation.get("participation_hard_max") or 0),
            tournament_ids=list(tournament_ids.get(identity, [])),
        )
        if waiver is not None:
            waived_violations.append(
                {
                    "code": "participation_hard_max_exceeded",
                    "message": message,
                    "waived_by_operator": True,
                    "waiver_id": waiver.get("id"),
                    "waiver": {
                        "team": identity,
                        "configured_value": hard_max_violation.get("participation_hard_max"),
                        "allowed_value": hard_max_violation.get("actual"),
                        "tournament_id": (waiver.get("scope") or {}).get("tournament_id"),
                        "reason": waiver.get("reason"),
                        "created_at": waiver.get("created_at"),
                        "created_by": waiver.get("created_by"),
                    },
                }
            )
        else:
            findings.violate("participation_hard_max_exceeded", message)
    return waived_violations


def _teams_with_half_targets(evaluation: Any, problem: Mapping[str, Any]) -> "set[TeamIdentity]":
    # A team with configured before/after age-group half targets reports its
    # shortfall per half (more precise); only teams without half targets fall
    # back to a season-scope manual placement, so the same miss is never listed
    # twice. An explicit season-wide override is NOT a half target even though
    # its deterministic split is reported on the team entry.
    _age_group_targets = problem.get("participation_targets_by_age_group") or {}
    _explicit_overrides = {
        (str(t.get("club") or ""), str(t.get("label") or ""), str(t.get("age_group") or ""))
        for t in (problem.get("teams") or [])
        if isinstance(t, dict) and isinstance(t.get("target_tournament_count"), int)
    }
    _has_global_default = isinstance(problem.get("target_tournament_count"), int)
    teams_with_half_targets: set[TeamIdentity] = set()
    if not _has_global_default:
        for entry in evaluation.teams:
            identity = (
                str(entry.get("club") or ""),
                str(entry.get("label") or ""),
                str(entry.get("age_group") or ""),
            )
            if identity in _explicit_overrides:
                continue
            targets = _age_group_targets.get(identity[2]) or {}
            if isinstance(targets.get("before_christmas"), int) and isinstance(
                targets.get("after_christmas"), int
            ):
                teams_with_half_targets.add(identity)
    return teams_with_half_targets


def manual_participation_placements(
    evaluation: Any, problem: Mapping[str, Any], duplicate_labels: "set[str]",
) -> List[Dict[str, Any]]:
    """Teams below their target, for an operator who can arrange an extra tournament."""
    placements: List[Dict[str, Any]] = []
    teams_with_half_targets = _teams_with_half_targets(evaluation, problem)
    for deviation in evaluation.deviations:
        if deviation.get("direction") != "under_target":
            # Over-target deviation is still surfaced (in
            # ``participation_deviations``/metrics), but it is not a
            # slot-scarcity shortfall an operator patches by arranging an
            # extra game.
            continue
        identity = (
            str(deviation.get("club") or ""),
            str(deviation.get("team") or ""),
            str(deviation.get("age_group") or ""),
        )
        if deviation.get("scope") == SEASON_SCOPE and identity in teams_with_half_targets:
            continue
        display = _display_label(identity, duplicate_labels)
        entry: Dict[str, Any] = {
            "club": deviation.get("club"),
            "label": display,
            "age_group": deviation.get("age_group"),
            "actual": str(deviation.get("actual")),
            "target": str(deviation.get("target")),
            "avoidability": deviation.get("avoidability"),
        }
        # Carry the deterministic club x age-group player-pool classification so
        # the operator/audit surface can tell a genuine club-pool shortage apart
        # from an intra-club label imbalance, and publication readiness can stop
        # counting pure redistribution as an unresolved participation deficit.
        pool = deviation.get("club_pool")
        if isinstance(pool, Mapping):
            entry["club_pool_classification"] = deviation.get("club_pool_classification")
            entry["club_pool_significance"] = deviation.get("club_pool_significance")
            entry["counts_as_unresolved_shortfall"] = bool(
                deviation.get("counts_as_unresolved_shortfall", True)
            )
            entry["club_pool"] = dict(pool)
        if deviation.get("scope") in ("before_christmas", "after_christmas"):
            entry["half"] = deviation.get("scope")
        placements.append(entry)
    return placements
