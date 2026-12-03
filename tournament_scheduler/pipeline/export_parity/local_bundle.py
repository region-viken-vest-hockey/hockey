"""Delivered public-bundle parity, including the CSV/ICS schedule companions."""
from __future__ import annotations

import csv
import shutil
import tempfile
from collections import Counter
from pathlib import Path

from icalendar import Calendar

from . import STATUS_PASS, verify_export_parity
from .html_reader import _parse_payload
from ..bundle_html import localize


def verify_local_bundle(root: Path, names: dict[str, str], *, revision: str,
                        source_manifest: dict) -> dict:
    """Check delivered bytes, not just the unsanitized pre-localization export.

    Existing readers expect canonical filenames. A private reverse-name view
    allows reuse of their full identity, projection, freshness and Spond checks;
    reference-aware rewriting leaves embedded schedule facts untouched.
    """
    mandatory = {"season_plan.html", "season_plan.xlsx", "season_plan.csv",
                 "season_plan_overview.csv", "season_plan.ics", "season_plan_spond.xlsx",
                 "season_plan_spond_games.xlsx"}
    missing = sorted(n for n in mandatory if n not in names or not (root / names[n]).is_file())
    if missing:
        return {"status": "FAIL", "reasons": [f"mandatory artifacts missing: {missing}"]}
    with tempfile.TemporaryDirectory(prefix="rvv-delivered-parity-") as tmp:
        view = Path(tmp) / "view"
        shutil.copytree(root, view)
        localize(view, {new: old for old, new in names.items()})
        report = verify_export_parity(
            view, required_canonical_revision=revision, manifest=source_manifest,
            canonical_publication=True, require_spond=True, require_spond_revision=True,
        )
        if report["status"] != STATUS_PASS:
            return report
        problems = _check_companions(view)
        return {"status": "FAIL" if problems else STATUS_PASS, "reasons": problems,
                "html_xlsx_spond": report["status"], "csv_ics": "FAIL" if problems else STATUS_PASS}


def _check_companions(root: Path) -> list[str]:
    _, tournaments, error = _parse_payload((root / "season_plan.html").read_text(encoding="utf-8"))
    if error or tournaments is None:
        return [f"cannot read HTML schedule: {error}"]
    with (root / "season_plan.csv").open(newline="", encoding="utf-8") as stream:
        rows = list(csv.DictReader(stream))
    expected_games = Counter(
        (t["d"], t["a"], t["g"], str(m[0]), str(m[1]), str(m[2]))
        for t in tournaments for m in t.get("m", [])
    )
    actual_games = Counter((r["date"], r["arena"], r["age_group"], r["home"], r["away"], r["parallel_slot"])
                           for r in rows if r["home"] != "(Pause)")
    problems = []
    if expected_games != actual_games:
        problems.append("CSV game schedule differs from delivered HTML")
    with (root / "season_plan_overview.csv").open(newline="", encoding="utf-8") as stream:
        overview = list(csv.DictReader(stream))
    expected_overview = Counter((t["d"], t["a"], t["g"], t["h"], bool(t.get("cx"))) for t in tournaments)
    actual_overview = Counter((r["date"], r["arena"], r["age_group"], r["host_club"], r["cancelled"] == "ja") for r in overview)
    if expected_overview != actual_overview:
        problems.append("CSV overview differs from delivered HTML")
    calendar = Calendar.from_ical((root / "season_plan.ics").read_bytes())
    actual_events = Counter(
        (e.decoded("dtstart").date().isoformat(), str(e.get("location", "")),
         str(e.get("summary", "")), str(e.get("status", "")), str(e.get("description", "")))
        for e in calendar.walk("VEVENT")
    )
    expected_events = Counter()
    for t in tournaments:
        teams = t.get("p", [])
        description = (f"Arena: {t['a']}\nAldersgruppe: {t['g']}\nVert: {t['h'] or '—'}\n"
                       f"Deltakende lag ({len(teams)}): " + ", ".join(p["l"] for p in teams))
        if t.get("m"):
            description += "\n\nKamper:\n" + "\n".join(f"  {m[0]} vs {m[1]}" for m in t["m"])
        summary = f"{t['g']} — {t['a']}"
        if t.get("cx"):
            summary = "AVLYST: " + summary
            description = f"AVLYST: {t.get('cr') or 'ingen grunn oppgitt'}\n\n" + description
        expected_events[(t["d"], t["a"], summary, "CANCELLED" if t.get("cx") else "", description)] += 1
    if expected_events != actual_events:
        problems.append("ICS events differ from delivered HTML")
    return problems
