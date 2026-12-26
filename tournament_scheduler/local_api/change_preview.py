"""Preview several changes as one decision, and apply them after a person has confirmed.

A request such as "move this tournament and let another team take over the free place" is one
decision, so its changes are checked together on one copy of the season. The canonical batch
operation decides everything, in the preview and again when it is applied. This module binds
both to the revision that the operator looked at, and leaves out what an answer does not need.
"""

from __future__ import annotations

from typing import Any, Mapping, Sequence

from tournament_scheduler.application.canonical_season.consequence_contract import STATUS_STALE_REVISION
from tournament_scheduler.application.canonical_season.consequence_preview import preview_canonical_operation
from tournament_scheduler.application.canonical_season.reviewed_scenario import ReviewedScenarioChangedError
from tournament_scheduler.application.canonical_season_service import CanonicalSeasonService

from .change_set import affected_tournaments, parse_change_set
from .contracts import ApiError, ErrorCode, OperatorIntent
from .usecases import NO_WRITE_TYPES, AmbiguousCommit, NoWriteRejection, SeasonUseCases, season_error

#: What the batch dry-run changed, by kind.
_CHANGE_KINDS = ("moves", "swaps", "replacements", "additions", "removals", "cancellations", "restorations")
#: Where the dry-run names each problem that blocks a change.
_REASON_LISTS = (
    "lock_violations", "change_protection_violations", "request_constraint_regressions",
    "hosting_responsibility_transfers",
)


class ChangePreview:
    def __init__(self, service: CanonicalSeasonService) -> None:
        self._service = service

    def preview(self, season: str, expected_revision: str, changes: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
        try:
            checked = parse_change_set(changes)
        except ValueError as exc:
            raise ApiError(400, ErrorCode.BAD_REQUEST, str(exc)) from exc
        return _answer(self._dry_run(season, expected_revision, checked, "operate-preview"))

    def _dry_run(self, season: str, expected_revision: str | None, changes: Sequence[Mapping[str, Any]],
                 request_id: str) -> dict[str, Any]:
        try:
            result = preview_canonical_operation(
                self._service, operation="batch", season=season, expected_revision=expected_revision,
                operations=list(changes), scope=sorted(affected_tournaments(changes)), request_id=request_id,
                actor="operate-preview")
        except Exception as exc:
            raise season_error(exc) from exc
        if result["verdict"]["status"] == STATUS_STALE_REVISION:
            raise ApiError(409, ErrorCode.STALE_REVISION, "expected revision is not the current revision",
                           current_revision=result["expected_revision"])
        return result

    def propose(self, intent: OperatorIntent) -> dict[str, Any]:
        """The preview a person confirms: the answer, plus what binds the later write to it."""
        result = self._dry_run(intent.season, intent.expected_revision, intent.changes, intent.request_id)
        answer = _answer(result)
        verdict = answer["verdict"]
        return {
            **answer,
            "operation": "change_set",
            "change_table": [{"kind": kind, **row} for kind, rows in answer["changes"].items() for row in rows],
            "after_fingerprint": result["candidate_fingerprint"],
            "reviewed_token": result.get("reviewed_token"),
            "blockers": verdict["blockers"],
            # Refused before any check ran: no checks, so the refusal itself must count.
            "verdict": {**verdict["checks"], "applicable": verdict["applicable"]},
        }

    def apply(self, intent: OperatorIntent, *, expected_revision: str, reviewed_token: str, actor: str
              ) -> dict[str, Any]:
        """Human-confirmed canonical write of exactly the reviewed scenario, on the reviewed revision."""
        uses = SeasonUseCases(self._service)
        if uses.revision(intent.season) != expected_revision:
            raise NoWriteRejection(409, ErrorCode.STALE_REVISION, "canonical state changed since the preview")
        try:
            result = self._service.batch_maintenance(
                season=intent.season, operations=list(intent.changes),
                scope=sorted(affected_tournaments(intent.changes)), request_id=intent.request_id, actor=actor,
                expected_revision=expected_revision, expected_token=reviewed_token)
        except ReviewedScenarioChangedError as exc:
            raise NoWriteRejection(409, ErrorCode.STALE_REVISION, "the checked result changed since the preview") from exc
        except BaseException as exc:
            # The batch reports a lost compare-and-swap as its own refusal, with the typed cause attached.
            rejected = next((e for e in (exc, exc.__cause__) if isinstance(e, NO_WRITE_TYPES)), None)
            if rejected is None:  # every other failure after the boundary is ambiguous
                raise AmbiguousCommit(type(exc).__name__) from exc
            mapped = season_error(rejected)
            raise NoWriteRejection(mapped.status, mapped.code, mapped.message) from exc
        return {"operation": "change_set", "revision_before": expected_revision,
                "revision_after": result.get("canonical_state_revision"),
                "changed_tournament_ids": result.get("changed_tournament_ids")}


def _answer(result: Mapping[str, Any]) -> dict[str, Any]:
    details = result["details"]
    return {
        "season": result["season"], "revision": result["expected_revision"],
        "changed_tournament_ids": result["changed_tournament_ids"],
        "changes": {kind: details[kind] for kind in _CHANGE_KINDS if details.get(kind)},
        "verdict": {key: result["verdict"][key] for key in ("status", "applicable", "checks", "blockers")},
        "reasons": _reasons(result),
        "consequences": result["consequences"],
    }


def _reasons(result: Mapping[str, Any]) -> list[str]:
    """Each problem in the words of the rule that found it, once."""
    details = result["details"]
    rows = list(result["findings"]["blocking"] or [])
    for name in _REASON_LISTS:
        rows.extend(details.get(name) or [])
    return list(dict.fromkeys(str(row["message"]) for row in rows if row.get("message")))
