"""Companion parity for odd rosters, cancellation history, and time fallbacks."""
from __future__ import annotations

import csv
from datetime import date

import pytest

from tournament_scheduler.csv.csv_exporter import CsvExporter
from tournament_scheduler.html.html_exporter import HtmlExporter
from tournament_scheduler.ical.ical_exporter import ICalExporter
from tournament_scheduler.models import Team, Game, Tournament, SeasonPlan
from tournament_scheduler.pipeline.export_parity.local_bundle import check_companions


@pytest.mark.parametrize("cancelled", [False, True])
@pytest.mark.parametrize("start", [None, "10:00"])
def test_pauses_cancellations_and_fallback_times(tmp_path, cancelled, start):
    teams = [Team(label=f"{c}1", club=c, age_group="U10") for c in "ABC"]
    games = [Game(home=teams[0], away=teams[1], parallel_slot=0, round_number=1),
             Game(home=teams[0], away=teams[2], parallel_slot=0, round_number=2),
             Game(home=teams[1], away=teams[2], parallel_slot=0, round_number=3)]
    t = Tournament(id="odd", date=date(2027, 1, 15), arena="Arena", age_group="U10", teams=teams,
                   games=games, start_time=start, host_club="A", cancelled=cancelled,
                   cancellation_reason="Reason" if cancelled else None)
    plan = SeasonPlan(start_date=date(2026, 9, 1), end_date=date(2027, 4, 30), tournaments=[t])
    HtmlExporter().export(plan, tmp_path / "season_plan.html")
    CsvExporter().export(plan, tmp_path / "season_plan.csv")
    ICalExporter().export_tournament_summary(plan, tmp_path / "season_plan.ics")
    assert check_companions(tmp_path) == []
    path = tmp_path / "season_plan.csv"
    with path.open(newline="") as stream:
        reader = csv.DictReader(stream)
        fields, rows = reader.fieldnames, list(reader)
    assert len([r for r in rows if r["home"] == "(Pause)"]) == 3
    rows = [r for r in rows if r["home"] != "(Pause)"]
    with path.open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)
    assert any("pauses" in p for p in check_companions(tmp_path))
