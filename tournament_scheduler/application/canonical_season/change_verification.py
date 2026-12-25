"""Read-only verification of an applied canonical change.

This answers the question that follows an apply: did the change take effect, did it
resolve what it was meant to resolve, what else did it change, and does the season still
verify. The effects come from the evidence recorded with the change; the current state is
evaluated by the owners behind ``season findings`` and ``season lifecycle``.

A change without evidence is reported as not checkable. Its effects are never derived
from the current state, because later commits may have contributed to it.
"""

from __future__ import annotations

from typing import Any, Iterable, Mapping

from tournament_scheduler.season.findings_comparison import constraint_labels, rows_digest
from tournament_scheduler.season.state import canonical_state_revision

from .change_effects import (
    INTENDED_RESOLVED,
    REGRESSION_BUCKETS,
    finding_effects,
    intended_findings,
    team_effects,
)
from .change_evidence import state_findings, tournament_digests
from .change_selection import ChangeSelection, RecordedChange, select_changes

VERIFICATION_CONTRACT = "canonical-change-verification/1"

VERIFIED = "VERIFIED"
REGRESSED = "REGRESSED"
NOT_VERIFIED = "NOT_VERIFIED"
NOT_CHECKABLE = "NOT_CHECKABLE"

EXIT_CODES = {VERIFIED: 0, REGRESSED: 1, NOT_VERIFIED: 1, NOT_CHECKABLE: 2}

_UNKNOWN_INTENT = {
    "not_open_before": "was not open before the change; check the id against season findings",
    "not_attributable": "is not open now, and a later commit may have closed it",
}


def _envelope(season: str, revision: str, selector: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "contract": VERIFICATION_CONTRACT,
        "season": season,
        "writes_canonical_state": False,
        "revision": revision,
        "selector": dict(selector),
        "status": NOT_CHECKABLE,
        "exit_code": EXIT_CODES[NOT_CHECKABLE],
        "reasons": [],
        "warnings": [],
        "changes": [],
        "later_changes": [],
        "in_effect": None,
        "superseded_tournament_ids": [],
        "findings": None,
        "intended_findings": [],
        "season_verification": None,
        "affected_teams": [],
    }


def _conclude(report: dict[str, Any], status: str, reasons: list[dict[str, str]]) -> dict[str, Any]:
    report.update(status=status, exit_code=EXIT_CODES[status], reasons=reasons)
    return report


def _reason(code: str, message: str) -> dict[str, str]:
    return {"code": code, "message": message}


def _change_entry(change: RecordedChange) -> dict[str, Any]:
    evidence = change.evidence or {}
    return {
        "event": str(change.event.get("event") or ""),
        "at": change.event.get("at"),
        "actor": change.event.get("actor"),
        "note": str(change.event.get("note") or ""),
        "request_id": change.request_id or None,
        "tournament_ids": change.tournament_ids,
        "before_revision": change.before_revision or None,
        "after_revision": evidence.get("after_revision"),
        "checkable": change.evidence is not None,
        "not_checkable_reason": None if change.evidence is not None else change.not_checkable_reason,
    }


def _season_verification(service, season: str, state: Mapping[str, Any]) -> dict[str, Any]:
    from .lifecycle_status import season_lifecycle_report

    hard = [str(item.get("message") or "") for item in state["findings"] if item.get("severity") == "hard"]
    try:
        reconciliation = season_lifecycle_report(service, season=season).get("reconciliation")
        reconciles = None if reconciliation is None else bool(reconciliation["ok"])
        error = ""
    except (RuntimeError, ValueError) as exc:
        reconciles, error = False, str(exc)
    return {
        "ok": bool(state["verification_ok"]) and reconciles is not False,
        "hard_verification_ok": bool(state["verification_ok"]),
        "hard_findings": hard,
        # None when the season has no published baseline to reconcile with.
        "published_baseline_reconciles": reconciles,
        "reconciliation_error": error,
    }


def verify_applied_change(
    service,
    *,
    season: str,
    request_id: str | None = None,
    since_revision: str | None = None,
    finding_ids: Iterable[str] = (),
) -> dict[str, Any]:
    """Return the ``canonical-change-verification/1`` report; never writes."""

    if bool(request_id) == bool(since_revision):
        raise ValueError("name the change by exactly one of request_id or since_revision")
    snapshot = service.load(season)
    revision = canonical_state_revision(snapshot.schedule, snapshot.decisions)
    report = _envelope(season, revision, {"request_id": request_id, "since_revision": since_revision})
    selection = select_changes(
        snapshot.decisions, revision, request_id=request_id, since_revision=since_revision
    )
    if selection.problem is not None:
        return _conclude(report, NOT_CHECKABLE, [_reason(*selection.problem)])

    state = state_findings(season, snapshot.schedule, snapshot.decisions)
    report["changes"] = [_change_entry(change) for change in selection.selected]
    report["later_changes"] = [_change_entry(change) for change in selection.later]
    report["season_verification"] = _season_verification(service, season, state)
    missing = [change for change in selection.selected if change.evidence is None]
    if missing:
        return _conclude(
            report,
            NOT_CHECKABLE,
            [
                _reason(
                    "no_change_evidence",
                    f"{change.event.get('event')} {change.event.get('at')} cannot be checked: "
                    f"{change.not_checkable_reason}",
                )
                for change in missing
            ],
        )
    return _evaluate(report, selection, state, revision, finding_ids)


def _evaluate(
    report: dict[str, Any],
    selection: ChangeSelection,
    state: Mapping[str, Any],
    revision: str,
    finding_ids: Iterable[str],
) -> dict[str, Any]:
    changes, rows = selection.selected, state["rows"]
    last = changes[-1].evidence or {}
    exact = last.get("after_revision") == revision
    expected: dict[str, Any] = {}
    for change in changes:
        expected.update((change.evidence or {}).get("tournaments") or {})
    current = tournament_digests(state["plan"])
    superseded = sorted(key for key, digest in expected.items() if current.get(key) != digest)
    labels = constraint_labels(state["decisions"])
    effects = finding_effects(changes, rows, labels)
    recorded_targets = [str(change.details["finding_id"]) for change in changes if change.details.get("finding_id")]
    intended = intended_findings(
        dict.fromkeys([*finding_ids, *recorded_targets]), effects, rows, labels, exact=exact
    )
    report.update(
        in_effect=not superseded,
        superseded_tournament_ids=superseded,
        findings=effects,
        intended_findings=intended,
        affected_teams=team_effects(changes),
    )
    if not exact:
        report["warnings"].append(
            _reason("later_commits", "the season has changed since; the effects shown are the ones recorded for this change")
        )
    elif rows_digest(rows) != last["findings"]["digest"]:
        report["warnings"].append(
            _reason(
                "findings_evaluated_differently",
                "this version of the tool finds something else in the same state than the version that applied it",
            )
        )
    status, reasons = _verdict(report, exact)
    return _conclude(report, status, reasons)


def _verdict(report: Mapping[str, Any], exact: bool) -> tuple[str, list[dict[str, str]]]:
    failures: list[dict[str, str]] = []
    if not report["in_effect"]:
        ids = ", ".join(report["superseded_tournament_ids"])
        cause = "a later commit changed" if not exact else "the current plan does not match what was recorded for"
        failures.append(_reason("not_in_effect", f"{cause} {ids}"))
    season = report["season_verification"]
    if not season["hard_verification_ok"]:
        failures.append(_reason("season_verification_failed", "; ".join(season["hard_findings"])))
    if season["published_baseline_reconciles"] is False:
        failures.append(
            _reason(
                "published_reconciliation_failed",
                season["reconciliation_error"] or "recorded changes no longer explain the published season",
            )
        )
    unknown = []
    for item in report["intended_findings"]:
        if item["status"] in _UNKNOWN_INTENT:
            unknown.append(
                _reason("intended_finding_not_checkable", f"{item['finding_id']} {_UNKNOWN_INTENT[item['status']]}")
            )
        elif item["status"] != INTENDED_RESOLVED:
            failures.append(
                _reason("intended_finding_not_resolved", f"{item['finding_id']}: {item['status'].replace('_', ' ')}")
            )
    if failures:
        return NOT_VERIFIED, [*failures, *unknown]
    if unknown:
        return NOT_CHECKABLE, unknown
    regressions = [
        _reason(f"finding_{bucket}", row["finding_id"])
        for bucket in REGRESSION_BUCKETS
        for row in report["findings"]["buckets"][bucket]
        if row["actionable"] and row["still_stands"]
    ]
    return (REGRESSED, regressions) if regressions else (VERIFIED, [])


def change_verification_failure(
    *, season: str, request_id: str | None, since_revision: str | None, message: str
) -> dict[str, Any]:
    """The report for a season that could not be read or evaluated."""

    report = _envelope(season, "", {"request_id": request_id, "since_revision": since_revision})
    return _conclude(report, NOT_CHECKABLE, [_reason("verification_failed_to_run", message)])


__all__ = [
    "EXIT_CODES",
    "NOT_CHECKABLE",
    "NOT_VERIFIED",
    "REGRESSED",
    "VERIFICATION_CONTRACT",
    "VERIFIED",
    "change_verification_failure",
    "verify_applied_change",
]
