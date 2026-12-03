"""Compact operator projection of a ``season move --dry-run`` result.

The service dry-run returns the whole candidate schedule plus whole-season
verification metrics. The operator needs the answer: is the move applicable,
which gates block it, what the candidate changes relative to the baseline, and
where the tournament goes. The verdict is read through the shared consequence
contract so it matches ``season preview``; this module owns no rule.
"""

from __future__ import annotations

from typing import Any, Mapping

from .consequence_contract import build_preview

MOVE_SUMMARY_CONTRACT = "canonical-move-dry-run/1"
STATUS_NO_CHANGE = "no_change"
_PLACEMENT_FIELDS = ("date", "arena", "host_club", "start_time")


def summarize_move_dry_run(result: Mapping[str, Any], *, season: str, tournament_id: str) -> dict[str, Any]:
    """Return the small, stable default projection of one move dry-run result."""

    details = dict(result.get("move_preview") or {})
    if not details:
        return {
            "contract": MOVE_SUMMARY_CONTRACT,
            "season": season,
            "tournament_id": tournament_id,
            "dry_run": True,
            "verdict": {
                "status": STATUS_NO_CHANGE,
                "applicable": False,
                "blockers": [],
                "checks": {},
                "not_evaluated": [],
            },
            "violations": {"new": [], "worsened": [], "resolved": []},
            "placement": {"before": None, "after": None},
            "candidate_fingerprint": None,
        }
    preview = build_preview(
        "move",
        season=season,
        current_revision=str(details.get("before_canonical_revision") or result.get("current_revision") or ""),
        changed_tournament_ids=[tournament_id],
        raw=result,
    )
    verdict = preview["verdict"]
    classification = (details.get("verification_result") or {}).get("violation_classification") or {}
    return {
        "contract": MOVE_SUMMARY_CONTRACT,
        "season": season,
        "tournament_id": tournament_id,
        "dry_run": True,
        "verdict": {
            "status": verdict["status"],
            "applicable": verdict["applicable"],
            "blockers": list(verdict["blockers"]),
            "checks": dict(verdict["checks"]),
            "not_evaluated": list(verdict.get("not_evaluated") or []),
        },
        "violations": {
            "new": _compact(classification.get("introduced")),
            "worsened": _compact([*(classification.get("worsened") or []), *(classification.get("materially_modified") or [])]),
            "resolved": _compact(classification.get("resolved")),
        },
        "placement": {
            "before": _placement(details.get("old_placement")),
            "after": _placement(details.get("new_placement")),
        },
        "candidate_fingerprint": preview.get("candidate_fingerprint"),
    }


def render_move_summary_lines(summary: Mapping[str, Any]) -> list[str]:
    """Return the human text for a compact move dry-run summary."""

    verdict = summary["verdict"]
    status = verdict["status"]
    label = {"safe_to_apply": "applicable", "blocked": "blocked", STATUS_NO_CHANGE: "no change"}.get(status, status)
    lines = [f"Preview move of {summary['tournament_id']} for {summary['season']}: {label}"]
    placement = summary["placement"]
    if placement["before"] is not None:
        lines.append(f"  before: {_placement_text(placement['before'])}")
        lines.append(f"  after:  {_placement_text(placement['after'])}")
    if verdict["blockers"]:
        lines.append(f"  blockers ({len(verdict['blockers'])}):")
        lines.extend(f"    - {blocker}" for blocker in verdict["blockers"])
    for key in ("new", "worsened", "resolved"):
        items = summary["violations"][key]
        if items:
            lines.append(f"  {key} violations ({len(items)}):")
            lines.extend(f"    - {item['message'] or item['code']}" for item in items)
    lines.append("  (use --verbose for the full verification payload)")
    return lines


def _compact(items: Any) -> list[dict[str, str]]:
    return [
        {
            "code": str(item.get("code") or ""),
            "tournament_id": str(item.get("tournament_id") or ""),
            "message": str(item.get("message") or ""),
        }
        for item in items or []
    ]


def _placement(value: Any) -> dict[str, Any] | None:
    if not isinstance(value, Mapping):
        return None
    return {field: value.get(field) for field in _PLACEMENT_FIELDS}


def _placement_text(value: Mapping[str, Any]) -> str:
    return ", ".join(f"{field}={value.get(field)}" for field in _PLACEMENT_FIELDS if value.get(field) is not None)


__all__ = ["MOVE_SUMMARY_CONTRACT", "render_move_summary_lines", "summarize_move_dry_run"]
