"""Delivered companion contracts, using the canonical CSV and iCalendar owners."""

from __future__ import annotations

import csv
import shutil
import tempfile
from collections import Counter
from datetime import date, datetime
from pathlib import Path

from icalendar import Calendar

from tournament_scheduler.csv.csv_exporter import CsvExporter
from tournament_scheduler.ical.ical_exporter import ICalExporter
from tournament_scheduler.models import Game, SeasonPlan, Team, Tournament

from . import STATUS_PASS, verify_export_parity
from .html_reader import _parse_payload
from ..bundle_html import localize

COMPANION_CONTRACT = """\
Games CSV: exact canonical six-column schema and row multiset, including pauses.
Round numbers are not represented by this legacy format; HTML/XLSX parity checks
all game rounds, and HTML bye round keys must equal Tournament.get_bye_rounds().
Overview CSV: exact canonical nine-column schema and rows, including travel.
ICS: exact canonical tournament-summary event properties/parameters (except
DTSTAMP), UTC representation, no recurrence/additional event properties.
"""


def verify_local_bundle(root: Path, names: dict[str, str], *, revision: str, source_manifest: dict) -> dict:
    mandatory = {
        "season_plan.html",
        "season_plan.xlsx",
        "season_plan.csv",
        "season_plan_overview.csv",
        "season_plan.ics",
        "season_plan_spond.xlsx",
        "season_plan_spond_games.xlsx",
    }
    missing = sorted(n for n in mandatory if n not in names or not (root / names[n]).is_file())
    if missing:
        return {"status": "FAIL", "reasons": [f"mandatory artifacts missing: {missing}"]}
    with tempfile.TemporaryDirectory(prefix="rvv-delivered-parity-") as tmp:
        view = Path(tmp) / "view"
        shutil.copytree(root, view)
        localize(view, {new: old for old, new in names.items()})
        report = verify_export_parity(
            view,
            required_canonical_revision=revision,
            manifest=source_manifest,
            canonical_publication=True,
            require_spond=True,
            require_spond_revision=True,
        )
        if report["status"] != STATUS_PASS:
            return report
        try:
            problems = check_companions(view)
        except (ValueError, KeyError, TypeError, AttributeError) as exc:
            problems = [f"malformed companion artifact: {exc}"]
        return {
            "status": "FAIL" if problems else STATUS_PASS,
            "reasons": problems,
            "html_xlsx_spond": report["status"],
            "csv_ics": "FAIL" if problems else STATUS_PASS,
        }


def _tournament(t: dict) -> Tournament:
    """Decode public HTML facts to the domain model, never rebuild format semantics."""
    teams = [Team(p["c"], p["l"], p["g"], guest=p.get("guest", False)) for p in t.get("p", [])]
    by_label = {p.label: p for p in teams}
    tournament = Tournament(
        id=t["id"],
        date=date.fromisoformat(t["d"]),
        arena=t["a"],
        age_group=t["g"],
        teams=teams,
        host_club=t.get("h"),
        start_time=t.get("ts"),
        cancelled=bool(t.get("cx")),
        cancellation_reason=t.get("cr"),
        games=[Game(by_label[m[0]], by_label[m[1]], m[2], m[3]) for m in t.get("m", [])],
    )
    # End time is an already verified canonical occupancy projection. Bind that
    # duration to the domain's explicit override rather than recomputing policy.
    if t.get("ts") and t.get("te"):
        start = datetime.fromisoformat(f"{t['d']}T{t['ts']}")
        end = datetime.fromisoformat(f"{t['d']}T{t['te']}")
        tournament.ice_time_minutes_override = int((end - start).total_seconds() // 60)
    return tournament


def _csv_contract(actual: Path, expected: Path) -> bool:
    with actual.open(newline="", encoding="utf-8") as a, expected.open(newline="", encoding="utf-8") as e:
        ar, er = list(csv.reader(a)), list(csv.reader(e))
    return (
        bool(ar)
        and ar[0] == er[0]
        and all(len(r) == len(er[0]) for r in ar[1:])
        and Counter(map(tuple, ar[1:])) == Counter(map(tuple, er[1:]))
    )


def _event_contract(event) -> dict:
    # to_ical preserves VALUE/TZID params and UTC Z encoding, unlike datetime
    # equality which accepts an equivalent non-UTC representation.
    return {
        str(key).upper(): value.to_ical() if not isinstance(value, list) else tuple(v.to_ical() for v in value)
        for key, value in event.items()
        if str(key).upper() != "DTSTAMP"
    } | {
        "__params__": {
            str(k).upper(): dict(getattr(v, "params", {})) for k, v in event.items() if str(k).upper() != "DTSTAMP"
        }
    }


def check_companions(root: Path) -> list[str]:
    """Check every representable companion fact against canonical format owners."""
    tournaments, problems = [], []
    for name in ("season_plan.html", "cancelled_tournaments.html"):
        if name.startswith("cancelled") and not (root / name).exists():
            continue
        _, payload, error = _parse_payload((root / name).read_text(encoding="utf-8"))
        if error or payload is None:
            return [f"cannot read HTML schedule: {error}"]
        for t in payload:
            tournament = _tournament(t)
            byes = {str(k): sorted(v) for k, v in tournament.get_bye_rounds().items()}
            if byes != {str(k): sorted(v) for k, v in (t.get("b") or {}).items()}:
                problems.append(f"HTML pause round keys differ for {t['id']}")
            tournaments.append(tournament)
    plan = SeasonPlan(
        tournaments=tournaments, start_date=min(t.date for t in tournaments), end_date=max(t.date for t in tournaments)
    )
    with tempfile.TemporaryDirectory(prefix="rvv-companion-contract-") as tmp:
        expected = Path(tmp)
        CsvExporter().export(plan, expected / "season_plan.csv")
        for filename, label in (
            ("season_plan.csv", "game schedule (including pauses)"),
            ("season_plan_overview.csv", "overview"),
        ):
            if not _csv_contract(root / filename, expected / filename):
                problems.append(f"CSV {label} differs from delivered HTML")
    expected_events = [ICalExporter()._tournament_summary_event(t) for t in tournaments]
    events = list(Calendar.from_ical((root / "season_plan.ics").read_bytes()).walk("VEVENT"))
    actual_uids = [str(e.get("uid", "")) for e in events]
    if len(set(actual_uids)) != len(actual_uids):
        problems.append("ICS has duplicate UID")
    if {str(e.get("uid", "")): _event_contract(e) for e in events} != {
        str(e.get("uid", "")): _event_contract(e) for e in expected_events
    }:
        problems.append("ICS event identity/properties/UTC representation differ from delivered HTML")
    return problems
