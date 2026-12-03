"""Script-data escaping and rendered DOM boundaries for hostile season data."""
from __future__ import annotations

import json
import re
from datetime import date

from tournament_scheduler.html.html_exporter import HtmlExporter
from tournament_scheduler.models import Game, SeasonPlan, Team, Tournament


def _make_test_plan() -> SeasonPlan:
    team1 = Team(label="Test & Co.", club="Test Club", age_group="U10")
    team2 = Team(label='Opponent <script>alert(1)</script>', club="Other Club", age_group="U10")
    tournament = Tournament(id="test-001", date=date(2026, 1, 15), arena="Test Arena",
                            age_group="U10", host_club="Test Club", teams=[team1, team2],
                            games=[Game(home=team1, away=team2, parallel_slot=1, round_number=1)])
    return SeasonPlan(start_date=date(2026, 1, 15), end_date=date(2026, 3, 15), tournaments=[tournament])


def test_html_escaping_in_output(tmp_path):
    path = tmp_path / "season_plan.html"
    HtmlExporter().export(_make_test_plan(), path)
    html = path.read_text()
    assert "<script>alert(1)" not in html
    assert "alert(1)</script>" not in html
    assert len(re.findall(r"<script\b", html)) == len(re.findall(r"</script>", html))
    data = json.loads(re.search(r"const TOURNAMENTS = (\[.*?\]);\n", html, flags=re.S)[1])
    assert data[0]["m"][0][1] == "Opponent <script>alert(1)</script>"
    assert "rvv-embedded" in html
