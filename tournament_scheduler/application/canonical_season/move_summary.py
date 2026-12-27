"""Compact operator projection of a ``season move --dry-run`` result.

The service dry-run returns the whole candidate schedule plus whole-season
verification metrics (kept for ``--verbose``). The operator needs the answer:
is the move applicable, which gates block it and why, what the candidate
changes relative to the baseline, and where the tournament goes.

This module projects policy decisions; it owns no rule. The gate verdict comes
from the shared consequence contract (so it matches ``season preview``), the
gate evidence from :mod:`.move_gates` (the same evaluation apply uses), and the
violation buckets from the authoritative baseline classification. Violations
keep their structured identity here; only the text renderer turns them into
sentences.
"""

from __future__ import annotations

from typing import Any, Callable, Mapping

from .booked_fairness import attach_move_booked_fairness
from .consequence_contract import build_preview
from .consequence_summary import FINDING_BUCKETS
from .move_gates import MoveDiagnostics
from .placements import move_tournament

MOVE_SUMMARY_CONTRACT = "canonical-move-dry-run/1"
STATUS_NO_CHANGE = "no_change"
PRECONDITION_GATE = "move_preconditions"


def summarize_move_dry_run(
    service,
    *,
    season: str,
    tournament_id: str,
    collect_preconditions: bool = False,
    consequences_when: Callable[[Mapping[str, Any]], bool] | None = None,
    before_states: Callable[[], dict[str, str]] | None = None,
    **move_arguments: Any,
) -> dict[str, Any]:
    """Run the move as a read-only dry-run and return its compact summary.

    ``collect_preconditions`` (read-only discovery only) reports the recoverable
    planning-half refusal as a blocker next to the other gate failures instead of
    raising; it never grants the permission. ``consequences_when`` receives the
    finished summary and decides if the consequence preview is added, computed
    from this same evaluated candidate. It is the slow part, so a search asks for
    it only where the answer is shown, and passes the shared ``before_states``.
    """

    diagnostics = MoveDiagnostics(collect_preconditions=collect_preconditions)
    snapshot = service.load(season) if consequences_when else None
    result = move_tournament(
        service,
        season=season,
        tournament_id=tournament_id,
        dry_run=True,
        diagnostics=diagnostics,
        **move_arguments,
    )
    summary = project_move_summary(result, diagnostics, season=season, tournament_id=tournament_id)
    if snapshot is None or consequences_when is None or not consequences_when(summary):
        return summary
    attach_move_booked_fairness(snapshot, result, tournament_id, before_states() if before_states else None)
    return project_move_summary(
        result, diagnostics, season=season, tournament_id=tournament_id, include_consequences=True
    )


def project_move_summary(
    result: Mapping[str, Any],
    diagnostics: MoveDiagnostics,
    *,
    season: str,
    tournament_id: str,
    include_consequences: bool = False,
) -> dict[str, Any]:
    """Project one dry-run result plus its diagnostics into the compact contract."""

    base = {
        "contract": MOVE_SUMMARY_CONTRACT,
        "season": season,
        "tournament_id": tournament_id,
        "dry_run": True,
        "placement": {"before": diagnostics.old_placement, "after": diagnostics.new_placement},
    }
    if not diagnostics.changed:
        return {
            **base,
            "verdict": {"status": STATUS_NO_CHANGE, "applicable": False, "blockers": [], "checks": {}, "not_evaluated": []},
            "reasons": [],
            "violations": _violations({}),
            "candidate_fingerprint": None,
        }

    details = dict(result.get("move_preview") or {})
    gates = diagnostics.gates
    if gates is not None:
        details.update(
            operational_acceptability=gates.operational,
            existing_change_protection_violations=gates.protection_violations,
            change_protection_acceptable=not gates.protection_violations,
            request_constraint_regressions=gates.constraints["regressions"],
            request_constraint_acceptable=gates.constraints["acceptable"],
        )
    raw = {**result, "move_preview": details}
    verification = details.get("verification_result") or {}
    if gates is not None and not verification.get("ok", True):
        # This is the structured hard-verification refusal. Its legacy verdict
        # is replaced by the evaluated checks, not parsed for error wording.
        raw.pop("verdict", None)
    preview = build_preview(
        "move",
        season=season,
        current_revision=str(details.get("before_canonical_revision") or result.get("current_revision") or ""),
        changed_tournament_ids=[tournament_id],
        raw=raw,
    )
    verdict = preview["verdict"]
    blockers = list(verdict["blockers"])
    status, applicable = verdict["status"], verdict["applicable"]
    refusals = diagnostics.precondition_refusals
    if refusals:
        # A collected construction refusal is a real blocker: the verdict stays
        # blocked and the apply path would still raise for it.
        blockers.append(PRECONDITION_GATE)
        status, applicable = "blocked", False
    classification = verification.get("violation_classification") or {}
    summary = {
        **base,
        "verdict": {
            "status": status,
            "applicable": applicable,
            "blockers": blockers,
            "checks": dict(verdict["checks"]),
            "not_evaluated": list(verdict.get("not_evaluated") or []),
        },
        "reasons": [
            *(_precondition_reason(item) for item in refusals),
            *_reasons(verdict["checks"], verification, classification, gates),
        ],
        "violations": _violations(classification),
        "candidate_fingerprint": preview.get("candidate_fingerprint"),
    }
    needed = gates.operational.get("required_placement_exceptions") if gates is not None else None
    if needed:
        summary["required_placement_exceptions"] = needed
    if gates is not None and gates.outdated_start_times:
        summary["outdated_start_times"] = gates.outdated_start_times
    if include_consequences:
        summary["consequences"] = preview.get("consequences")
    return summary


def _precondition_reason(item: Mapping[str, Any]) -> dict[str, Any]:
    return {"gate": PRECONDITION_GATE, "kind": "precondition", "code": item["code"], "tournament_ids": [], "message": item["message"]}


def _reasons(checks: Mapping[str, bool], verification: Mapping[str, Any], classification, gates) -> list[dict[str, Any]]:
    """One structured reason per individual failure behind each failed gate."""

    reasons: list[dict[str, Any]] = []
    if not checks.get("schedule_acceptable", True):
        if classification:
            for item in classification.get("blocking") or []:
                # Membership comes only from the policy's blocking collection.
                # Match complete structured findings to label their kind; never
                # group by message (distinct entities can share the same text).
                kind = next(
                    (bucket for bucket in FINDING_BUCKETS if item in (classification.get(bucket) or [])),
                    "violation",
                )
                reasons.append(_reason("schedule_acceptable", item, kind))
        else:
            reasons.extend(_reason("schedule_acceptable", item, "violation") for item in verification.get("violations") or [])
    if gates is not None:
        if not checks.get("consequences_acceptable", True):
            # The scoped gate already excludes work an exact exception authorizes:
            # regressions is its blocking evidence, unlike added_by_category,
            # which includes authorized operational work.
            reasons.extend(
                _reason("consequences_acceptable", item, str(item.get("category") or ""))
                for item in gates.operational.get("regressions") or []
            )
        if not checks.get("change_protection_acceptable", True):
            reasons.extend(_reason("change_protection_acceptable", item) for item in gates.protection_violations)
        if not checks.get("request_constraints_acceptable", True):
            reasons.extend(_reason("request_constraints_acceptable", item) for item in gates.constraints["regressions"])
    return reasons


def _reason(gate: str, item: Mapping[str, Any], kind: str = "") -> dict[str, Any]:
    ids = item.get("tournament_ids") or ([item["tournament_id"]] if item.get("tournament_id") else [])
    return {
        "gate": gate,
        "kind": kind,
        "code": str(item.get("code") or item.get("category") or ""),
        "tournament_ids": [str(value) for value in ids],
        "message": str(item.get("message") or ""),
    }


def _violations(classification: Mapping[str, Any]) -> dict[str, Any]:
    def bucket(name: str) -> list[dict[str, Any]]:
        return [_reason("", item) for item in classification.get(name) or []]

    def strip(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        return [{key: value for key, value in item.items() if key not in ("gate", "kind")} for item in items]

    return {
        "new": strip(bucket("introduced")),
        "worsened": strip(bucket("worsened")),
        "modified": strip(bucket("materially_modified")),
        "improved": strip(bucket("improved")),
        "resolved": strip(bucket("resolved")),
        "unchanged": {
            "accepted": len(classification.get("unchanged_accepted") or []),
            "unaccepted": len(classification.get("unchanged_unaccepted") or []),
        },
    }


def render_move_summary_lines(summary: Mapping[str, Any]) -> list[str]:
    """Return the human text for a compact move dry-run summary."""

    verdict = summary["verdict"]
    label = {"safe_to_apply": "applicable", "blocked": "blocked", STATUS_NO_CHANGE: "no change"}.get(
        verdict["status"], verdict["status"]
    )
    lines = [f"Preview move of {summary['tournament_id']} for {summary['season']}: {label}"]
    placement = summary["placement"]
    if placement["before"] is not None:
        lines.append(f"  before: {_placement_text(placement['before'])}")
        lines.append(f"  after:  {_placement_text(placement['after'])}")
    lines += [
        f"  the start {old['start_time']} was agreed for {old['date']}, so it no longer applies"
        for old in summary.get("outdated_start_times") or []
    ]
    if verdict["blockers"]:
        lines.append(f"  blockers ({len(verdict['blockers'])}):")
        for blocker in verdict["blockers"]:
            lines.append(f"    - {blocker}")
            for reason in summary["reasons"]:
                if reason["gate"] == blocker:
                    lines.append(f"        * {reason['message'] or reason['code']}")
    for key, title in (("new", "new"), ("worsened", "worsened"), ("modified", "materially modified"), ("resolved", "resolved")):
        items = summary["violations"][key]
        if items:
            lines.append(f"  {title} violations ({len(items)}):")
            lines.extend(f"    - {item['message'] or item['code']}" for item in items)
    lines.append("  (use --verbose for the full verification payload)")
    return lines


def _placement_text(value: Mapping[str, Any]) -> str:
    return ", ".join(f"{name}={value.get(name)}" for name in ("date", "arena", "host_club", "start_time") if value.get(name) is not None)


__all__ = ["MOVE_SUMMARY_CONTRACT", "project_move_summary", "render_move_summary_lines", "summarize_move_dry_run"]
