"""Compare the findings of two canonical states of one season.

Classification belongs to the existing owners. This module only routes each finding to
the owner that can identify it and keys the result by finding id:

* ``accepted_baseline`` compares findings with a stable id by their measured severity;
* ``exception_policy`` compares hard findings, and findings whose id is positional or
  missing, by rule and covered entity;
* ``request_constraints`` compares active request constraints by their violation debt.
"""

from __future__ import annotations

from collections import Counter
from typing import Any, Iterable, Mapping

from tournament_scheduler.pipeline.fingerprints import stable_payload_sha256
from tournament_scheduler.season.accepted_baseline import (
    IMPROVED,
    NEW,
    REGRESSED,
    RESOLVED,
    compare_findings_to_baseline,
    finding_identity_record,
    finding_severity_score,
    is_baseline_eligible_finding,
)
from tournament_scheduler.season.exception_policy import classify_candidate_violations
from tournament_scheduler.season.finding_resolution import is_blocking_finding
from tournament_scheduler.season.request_constraints import (
    active_request_constraints,
    compare_constraint_violations,
    request_constraint_records,
    request_constraint_report,
)
from tournament_scheduler.season.request_constraints import violation_severity as constraint_severity

BUCKETS = ("resolved", "introduced", "worsened", "materially_modified", "improved")

_BASELINE_BUCKETS = {RESOLVED: "resolved", NEW: "introduced", REGRESSED: "worsened", IMPROVED: "improved"}
# The shape finding id ends in its position in the list, so it is not an identity.
_POSITIONAL_ID_CODES = frozenset({"input_constrained_shape"})


def _has_stable_id(finding: Mapping[str, Any]) -> bool:
    return (
        bool(finding.get("finding_id"))
        and is_baseline_eligible_finding(finding)
        and str(finding.get("code") or "") not in _POSITIONAL_ID_CODES
    )


def finding_key(finding: Mapping[str, Any]) -> str:
    """The id an operator sees for a finding, or its rule and entity when it has none."""

    if finding.get("finding_id"):
        return str(finding["finding_id"])
    ids = [str(finding.get("tournament_id") or "")] if finding.get("tournament_id") else []
    ids = ids or [str(item) for item in finding.get("tournament_ids") or []]
    return ":".join([str(finding.get("code") or "finding"), "+".join(ids)]).rstrip(":")


def _is_actionable(finding: Mapping[str, Any]) -> bool:
    # An opportunity (host-controlled ice that could be used) is not schedule debt.
    return is_blocking_finding(finding) and str(finding.get("severity") or "") != "opportunity"


def finding_rows(
    findings: Iterable[Mapping[str, Any]],
    plan: Mapping[str, Any],
    decisions: Mapping[str, Any],
) -> dict[str, dict[str, Any]]:
    """Every open finding and unsatisfied request constraint of one state, by id."""

    rows: dict[str, dict[str, Any]] = {}
    for finding in findings:
        row = rows.setdefault(
            finding_key(finding), {"score": 0.0, "actionable": False, "message": "", "team": None}
        )
        row["score"] += finding_severity_score(finding)
        row["actionable"] = row["actionable"] or _is_actionable(finding)
        reasons = ", ".join(str(item).replace("_", " ") for item in finding.get("reasons") or [])
        row["message"] = row["message"] or str(finding.get("message") or reasons)
        if finding.get("team"):
            row["team"] = "|".join(str(finding.get(key) or "") for key in ("club", "team", "age_group"))
    for constraint in request_constraint_report(plan, decisions):
        violations = constraint.get("violations") or []
        if violations:
            rows[str(constraint.get("id") or "")] = {
                "score": sum(constraint_severity(item) for item in violations),
                "actionable": True,
                "message": "; ".join(str(item.get("message") or "") for item in violations),
                "team": None,
            }
    return rows


def constraint_labels(decisions: Mapping[str, Any]) -> dict[str, str]:
    """A readable name for each request constraint, whose id alone says nothing."""

    labels = {}
    for item in request_constraint_records(decisions, include_released=True):
        teams = " / ".join(str(team.get("label") or team.get("club") or "") for team in item.get("teams") or [])
        dates = " to ".join(dict.fromkeys(str(item[key]) for key in ("date_from", "date_to") if item.get(key)))
        kind = str(item.get("type") or "").replace("_", " ")
        labels[str(item.get("id") or "")] = f"request constraint: {' '.join(filter(None, (kind, teams, dates)))}"
    return labels


def rows_digest(rows: Mapping[str, Mapping[str, Any]]) -> str:
    """Short identity of a complete set of findings, without storing the set."""

    return stable_payload_sha256(
        [[key, row["score"], row["actionable"]] for key, row in sorted(rows.items())]
    )[:16]


def _constraint_buckets(
    before_plan: Mapping[str, Any], after_plan: Mapping[str, Any], decisions: Mapping[str, Any]
) -> dict[str, str]:
    comparison = compare_constraint_violations(
        before_plan, after_plan, active_request_constraints(decisions)
    )
    counts = {
        name: Counter(str(item.get("constraint_id") or "") for item in comparison[name])
        for name in ("baseline_violations", "candidate_violations", "introduced", "worsened", "resolved", "improved")
    }
    buckets: dict[str, str] = {}
    for key in {*counts["baseline_violations"], *counts["candidate_violations"]}:
        if not counts["candidate_violations"][key]:
            buckets[key] = "resolved"
        elif not counts["baseline_violations"][key]:
            buckets[key] = "introduced"
        elif counts["introduced"][key] or counts["worsened"][key]:
            buckets[key] = "worsened"
        elif counts["resolved"][key] or counts["improved"][key]:
            buckets[key] = "improved"
    return buckets


def classify_findings_change(
    before_findings: list[Mapping[str, Any]],
    after_findings: list[Mapping[str, Any]],
    before_plan: Mapping[str, Any],
    after_plan: Mapping[str, Any],
    decisions: Mapping[str, Any],
) -> dict[str, str]:
    """Return ``{finding id: bucket}`` for every finding that is not unchanged."""

    stable_before = [finding_identity_record(item) for item in before_findings if _has_stable_id(item)]
    comparison = compare_findings_to_baseline(
        {"findings": stable_before}, [item for item in after_findings if _has_stable_id(item)]
    )
    buckets = {
        entry["finding_id"]: _BASELINE_BUCKETS[entry["status"]]
        for entry in comparison["entries"]
        if entry["status"] in _BASELINE_BUCKETS
    }
    by_entity = classify_candidate_violations(
        [item for item in before_findings if not _has_stable_id(item)],
        [item for item in after_findings if not _has_stable_id(item)],
    )
    for bucket in BUCKETS:
        buckets.update({finding_key(item): bucket for item in by_entity[bucket]})
    buckets.update(_constraint_buckets(before_plan, after_plan, decisions))
    return buckets


__all__ = [
    "BUCKETS",
    "classify_findings_change",
    "constraint_labels",
    "finding_key",
    "finding_rows",
    "rows_digest",
]
