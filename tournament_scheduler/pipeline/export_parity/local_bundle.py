"""Delivered public-bundle parity, including the CSV/ICS schedule companions."""
from __future__ import annotations

import csv
import shutil
import tempfile
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from tournament_scheduler.ical.ical_exporter import _stable_uid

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
        try:
            problems = check_companions(view)
        except (ValueError, KeyError, TypeError, AttributeError) as exc:
            problems = [f"malformed companion artifact: {exc}"]
        return {"status": "FAIL" if problems else STATUS_PASS, "reasons": problems,
                "html_xlsx_spond": report["status"], "csv_ics": "FAIL" if problems else STATUS_PASS}


COMPANION_CONTRACT = """\
CSV games      : every HTML game row (date, arena, age group, home, away, parallel slot) plus one
                 "(Pause)" row per HTML bye label, as exact multisets; nothing extra.
CSV overview   : one row per HTML tournament: date, arena, age group, host club, team count,
                 game count, cancelled flag and cancellation reason (furthest_travel is derived
                 text that the HTML does not carry and is therefore not compared).
ICS            : exactly one event per HTML tournament with a unique, recomputable UID; SUMMARY,
                 LOCATION, DESCRIPTION, STATUS; DTSTART a timed value at date+start time; DTEND
                 equal to date+end time (or the documented 8 h fallback when no end is
                 available). UTC timed semantics; all-day/floating events fail.
"""


def _games(t: dict) -> list[tuple[str, str, str, str]]:
    return [(str(m[3]), str(m[0]), str(m[1]), str(m[2])) for m in t.get("m", [])]


def _expected_uid(t: dict) -> str:
    teams = ",".join(p["l"] for p in t.get("p", []))
    games = ",".join(f"{m[0]}>{m[1]}:{m[2]}:{m[3]}" for m in t.get("m", []))
    return _stable_uid("tournament-summary", t["d"], t["g"], t["a"], t.get("h") or "", t.get("ts") or "", "", teams, games)


def _expected_event(t: dict) -> dict:
    teams = t.get("p", [])
    description = (f"Arena: {t['a']}\nAldersgruppe: {t['g']}\nVert: {t.get('h') or chr(0x2014)}\n"
                   f"Deltakende lag ({len(teams)}): " + ", ".join(p["l"] for p in teams))
    if t.get("m"):
        description += "\n\nKamper:\n" + "\n".join(f"  {m[0]} vs {m[1]}" for m in t["m"])
    summary = f"{t['g']} \u2014 {t['a']}"
    if t.get("cx"):
        summary = "AVLYST: " + summary
        description = f"AVLYST: {t.get('cr') or 'ingen grunn oppgitt'}\n\n" + description
    return {"summary": summary, "description": description, "location": t["a"],
            "status": "CANCELLED" if t.get("cx") else ""}


def check_companions(root: Path) -> list[str]:
    """CSV/ICS against the delivered (canonical-named) HTML payload; see COMPANION_CONTRACT."""
    _, tournaments, error = _parse_payload((root / "season_plan.html").read_text(encoding="utf-8"))
    if error or tournaments is None:
        return [f"cannot read HTML schedule: {error}"]
    cancelled = root / "cancelled_tournaments.html"
    if cancelled.exists():
        _, history, error = _parse_payload(cancelled.read_text(encoding="utf-8"))
        if error or history is None:
            return [f"cannot read cancelled HTML schedule: {error}"]
        tournaments = [*tournaments, *history]
    problems: list[str] = []
    with (root / "season_plan.csv").open(newline="", encoding="utf-8") as stream:
        rows = list(csv.DictReader(stream))
    expected = Counter()
    for t in tournaments:
        for rnd, home, away, slot in _games(t):
            expected[(t["d"], t["a"], t["g"], home, away, slot)] += 1
        for labels in (t.get("b") or {}).values():
            for label in labels:
                expected[(t["d"], t["a"], t["g"], "(Pause)", label, "")] += 1
    actual = Counter((r["date"], r["arena"], r["age_group"], r["home"], r["away"], r["parallel_slot"]) for r in rows)
    if expected != actual:
        problems.append("CSV game schedule (including pauses) differs from delivered HTML")
    with (root / "season_plan_overview.csv").open(newline="", encoding="utf-8") as stream:
        overview = list(csv.DictReader(stream))
    expected_overview = Counter(
        (t["d"], t["a"], t["g"], t.get("h") or "", str(len(t.get("p", []))), str(len(t.get("m", []))),
         "ja" if t.get("cx") else "nei", t.get("cr") or "") for t in tournaments)
    actual_overview = Counter(
        (r["date"], r["arena"], r["age_group"], r["host_club"], r["team_count"], r["game_count"],
         r["cancelled"], r["cancellation_reason"]) for r in overview)
    if expected_overview != actual_overview:
        problems.append("CSV overview differs from delivered HTML")
    problems.extend(_check_ics((root / "season_plan.ics").read_bytes(), tournaments))
    return problems


def _check_ics(data: bytes, tournaments: list[dict]) -> list[str]:
    events = list(Calendar.from_ical(data).walk("VEVENT"))
    by_uid: dict[str, Any] = {}
    for event in events:
        uid = str(event.get("uid", ""))
        if uid in by_uid:
            return [f"ICS has duplicate UID {uid}"]
        by_uid[uid] = event
    problems: list[str] = []
    if len(events) != len(tournaments):
        problems.append(f"ICS has {len(events)} events for {len(tournaments)} tournaments")
    for t in tournaments:
        event = by_uid.get(_expected_uid(t))
        if event is None:
            problems.append(f"ICS has no event with the expected identity for tournament {t.get('id')}")
            continue
        for field, value in _expected_event(t).items():
            if str(event.get(field, "")) != value:
                problems.append(f"ICS {field} differs for tournament {t.get('id')}")
        start, end = event.decoded("dtstart"), event.decoded("dtend")
        if not isinstance(start, datetime) or not isinstance(end, datetime):
            problems.append(f"ICS event for {t.get('id')} is all-day, not timed")
            continue
        ts, te = t.get("ts") or "", t.get("te") or ""
        want_start = datetime.fromisoformat(f"{t['d']}T{ts or '09:00'}").replace(tzinfo=timezone.utc)
        want_end = (datetime.fromisoformat(f"{t['d']}T{te}").replace(tzinfo=timezone.utc)
                    if te and ts else want_start + timedelta(hours=8))
        if start != want_start:
            problems.append(f"ICS DTSTART differs for tournament {t.get('id')}")
        if end != want_end:
            problems.append(f"ICS DTEND differs for tournament {t.get('id')}")
        categories = event.get("categories")
        if categories is None or categories.to_ical().decode() != t["g"]:
            problems.append(f"ICS categories differs for tournament {t.get('id')}")
    return problems
