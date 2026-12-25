"""CLI transport for the read-only ``season verify-change`` query."""

from __future__ import annotations

import argparse
import json
from typing import Any, Mapping

from tournament_scheduler.infrastructure.canonical_season_store import SeasonStateError

_VERDICT_TEXT = {
    "VERIFIED": "the change is in effect, left no new or worse finding, and the season verifies",
    "REGRESSED": "the change is in effect and the season verifies, but it left new or worse findings",
    "NOT_VERIFIED": "the change did not achieve what it should, or the season no longer verifies",
    "NOT_CHECKABLE": "the effect of this change cannot be established",
}
_LABELS = {
    "resolved": "Resolved",
    "introduced": "New",
    "worsened": "Worse",
    "materially_modified": "Changed facts",
    "improved": "Improved, still open",
}
_MAX_ROWS = 15


def _words(code: str) -> str:
    return str(code).replace("_", " ")


def _change_lines(title: str, changes: list[Mapping[str, Any]]) -> list[str]:
    lines = [title]
    for change in changes[:_MAX_ROWS]:
        request = f" [{change['request_id']}]" if change["request_id"] else ""
        tournaments = ", ".join(change["tournament_ids"]) or "tournaments not recorded"
        lines.append(f"  {_words(change['event'])} {str(change['at'])[:16]}{request}: {tournaments}")
    if len(changes) > _MAX_ROWS:
        lines.append(f"  ... {len(changes) - _MAX_ROWS} more (--json lists all)")
    return lines


def _finding_lines(findings: Mapping[str, Any]) -> list[str]:
    counts = findings["counts"]
    unchanged = "" if counts["unchanged"] is None else f", {counts['unchanged']} unchanged"
    lines = [f"Open findings: {findings['open_before']} -> {findings['open_after']}{unchanged}"]
    if findings["open_now"] != findings["open_after"]:
        lines[0] += f" ({findings['open_now']} now, after later commits)"
    for bucket, label in _LABELS.items():
        rows = findings["buckets"][bucket]
        lines.append(f"  {label}: {len(rows)}")
        for row in rows[:_MAX_ROWS]:
            notes = []
            if not row["actionable"]:
                notes.append("informational")
            if not row["still_stands"]:
                notes.append("no longer so after a later commit")
            if row["accepted_regressions"]:
                notes.append("accepted for this team: " + ", ".join(map(_words, row["accepted_regressions"])))
            text = f"    {row['finding_id']}" + (f" ({'; '.join(notes)})" if notes else "")
            lines.append(text)
            if row["message"]:
                lines.append(f"      {row['message']}")
        if len(rows) > _MAX_ROWS:
            lines.append(f"    ... {len(rows) - _MAX_ROWS} more (--json lists all)")
    return lines


def _team_lines(teams: list[Mapping[str, Any]]) -> list[str]:
    lines = ["Teams with changed participation:" if teams else "Teams with changed participation: none"]
    for team in teams:
        parts = [
            f"{basis} {team[basis]['before']['season']} -> {team[basis]['after']['season']}"
            f" ({team[basis]['after']['before_christmas']} before, {team[basis]['after']['after_christmas']} after Christmas)"
            for basis in ("planned", "booked")
        ]
        lines.append(f"  {team['team']} ({team['club']}, {team['age_group']}): {'; '.join(parts)}")
    return lines


def _verification_line(season: Mapping[str, Any]) -> str:
    baseline = {True: "yes", False: "NO", None: "not published"}[season["published_baseline_reconciles"]]
    hard = "passed" if season["hard_verification_ok"] else "FAILED"
    return f"Season now: hard verification {hard}; published baseline reconciles: {baseline}"


def render_change_verification(report: Mapping[str, Any]) -> str:
    """Render the operator view: verdict first, then what it rests on."""

    lines = [
        f"Change verification - {report['season']}",
        f"Verdict: {report['status']} - {_VERDICT_TEXT[report['status']]}",
    ]
    lines += [f"  {_words(item['code'])}: {item['message']}" for item in report["reasons"]]
    if report["changes"]:
        lines += ["", *_change_lines("Applied:", report["changes"])]
    if report["in_effect"] is not None:
        superseded = ", ".join(report["superseded_tournament_ids"])
        lines.append(f"In effect as recorded: {'yes' if report['in_effect'] else 'NO, differs for ' + superseded}")
    for item in report["intended_findings"]:
        lines.append(f"Intended finding {item['finding_id']}: {_words(item['status'])}")
    if report["findings"] is not None:
        lines += _finding_lines(report["findings"])
        lines += _team_lines(report["affected_teams"])
    if report["season_verification"] is not None:
        lines.append(_verification_line(report["season_verification"]))
    if report["later_changes"]:
        lines += _change_lines("Applied later (not part of the effects above):", report["later_changes"])
    lines += [f"Note: {item['message']}" for item in report["warnings"]]
    return "\n".join(lines)


def _cmd_season_verify_change(args: argparse.Namespace) -> int:
    """Handle ``rvv-miniputt season verify-change``; never writes canonical state."""

    from ..application.canonical_season.change_verification import (
        change_verification_failure,
        verify_applied_change,
    )
    from ..application.canonical_season_service import CanonicalSeasonService

    selector = {"request_id": args.request_id, "since_revision": args.since_revision}
    try:
        report = verify_applied_change(
            CanonicalSeasonService(root=args.root), season=args.season, finding_ids=args.finding or (), **selector
        )
    except (SeasonStateError, OSError, RuntimeError, ValueError) as exc:
        report = change_verification_failure(season=args.season, message=str(exc), **selector)
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True))
    else:
        print(render_change_verification(report))
    return int(report["exit_code"])
