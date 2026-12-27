"""Compact operator table and byte-stable JSON for an export diff report."""

from __future__ import annotations

import json
from typing import Any, Mapping


def render_json(report: Mapping[str, Any]) -> str:
    return json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n"


def _row(label: str, value: Any) -> str:
    return f"{label:<28}{value}"


def _difference_lines(summary: Mapping[str, Any]) -> list[str]:
    lines: list[str] = []
    for cells in (summary, summary.get("data", {})):
        lines += [f"    {s['at']}: {s['before']!r} -> {s['after']!r}" for s in cells.get("samples", [])]
    lines += [f"    - {text}" for text in summary.get("removed_samples", [])]
    lines += [f"    + {text}" for text in summary.get("added_samples", [])]
    return lines


def render_table(report: Mapping[str, Any], *, differences: bool = False) -> str:
    """The operator table; *differences* also prints what the report lists for each artifact."""

    tournament = report["tournament_data"]
    summary = report["summary"]
    lines = [
        f"Export diff {report['season']}: {report['from']['export_id']} -> {report['to']['export_id']}",
        _row("Tournament data", tournament["status"]),
    ]
    delta = tournament.get("summary")
    if delta:
        lines.append(_row("  added/removed/changed", f"{delta['added']}/{delta['removed']}/{delta['changed']}"))
    if tournament.get("reason"):
        lines.append(_row("  reason", tournament["reason"]))
    for change in (tournament.get("delta") or {}).get("field_changes", []):
        for field, values in sorted(change["fields"].items()):
            lines.append(f"  {change['tournament_id']} {field}: {values['before']!r} -> {values['after']!r}")
    for booking in report["booking_evidence"]:
        lines.append(_row("Booking evidence", booking["path"]))
        if booking.get("status") in ("added", "removed"):
            lines.append(f"  ({booking['status']})")
        for key, values in booking.get("count_changes", {}).items():
            lines.append(f"  {key}: {values['before']} -> {values['after']}")
        for item in booking.get("status_transitions", []):
            lines.append(f"  {item['tournament_id']}: {item['before']} -> {item['after']}")
    classes = summary["changed_by_class"]
    lines.append(_row("Changed artifacts", ", ".join(f"{k}={v}" for k, v in classes.items()) or "none"))
    lines.append(
        _row(
            "Identical artifacts",
            f"{summary['identical']} ({summary['identical_except_metadata']} differing only in metadata)",
        )
    )
    lines.append(
        _row(
            "Added/removed artifacts",
            f"{summary['added']}/{summary['removed']} (unexpected: {summary['unexpected_presence_changes']})",
        )
    )
    for entry in report["artifacts"]:
        if entry["status"] in ("added", "removed"):
            flag = "expected" if entry["expected"] else "UNEXPECTED"
            lines.append(f"  {entry['status']:<8}{entry['path']} [{flag}]")
        elif entry["status"] == "changed":
            note = " [normalization failed: bytes compared]" if entry.get("normalization_note") else ""
            lines.append(f"  changed {entry['path']} [{entry['classification']}]{note}")
            if differences and entry["classification"] not in ("metadata_lifecycle", "booking_evidence"):
                lines += _difference_lines(entry.get("summary", {}))
        elif entry.get("appearance_differs"):
            lines.append(f"  changed {entry['path']} [only styling, markup or script code]")
    return "\n".join(lines) + "\n"
