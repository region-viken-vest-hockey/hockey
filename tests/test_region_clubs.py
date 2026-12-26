"""Another region plans with its own clubs and rinks, named in a file."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from tournament_scheduler.clubs.region import RegionClubsError, read_region_clubs

ROOT = Path(__file__).resolve().parents[1]
HEADER = "club,arena,aliases,former_arenas,other_arenas,latitude,longitude\n"
ROWS = (
    "Nord,Nordhallen,Nord IK;Nord Ishockey,Gamlehallen,,60.39,5.32\n"
    "Nord Vest,Vesthallen,,,Vest Arena,60.47,5.20\n"
    "Fjell,Fjellhallen,,,,60.63,6.42\n"
    "Vik,Vikhallen,,,,61.09,6.58\n"
    "Dal,Dalhallen,,,,60.59,5.81\n"
    "Sund,Sundhallen,,,,60.18,5.15\n"
)


def _file(root: Path, text: str) -> Path:
    path = root / "clubs.csv"
    path.write_text(text, encoding="utf-8")
    return path


def _run(clubs: Path, code: str, cwd: Path) -> subprocess.CompletedProcess[str]:
    """A process works with one region, so every check of a region has its own process."""
    env = {**os.environ, "RVV_CLUBS_FILE": str(clubs), "PYTHONPATH": str(ROOT)}
    return subprocess.run([sys.executable, "-c", code], cwd=cwd, env=env, capture_output=True, text=True, timeout=300)


def test_the_file_replaces_every_built_in_club(tmp_path):
    result = _run(_file(tmp_path, HEADER + ROWS), """
import json
from tournament_scheduler.clubs import distances, profiles, registry as r
print(json.dumps({
    "clubs": list(r.CLUB_REGISTRY),
    "alias": r.canonicalize_club_name("nord ishockey"),
    "hall name": r.club_for_source_name("Nord Vest ishall"),
    "former arena": r.canonical_arena_name("Gamlehallen"),
    "other arena": [r.club_for_arena("Vest Arena"), r.canonical_arena_name("Vest Arena")],
    "built-in club": r.club_for_source_name("Skien"),
    "built-in arena": [r.club_for_arena("Skien ishall"), distances.arena_to_club("Skien ishall")],
    "profiles": profiles.get_club_profile("Skien"),
    "home": distances.arena_to_club("Gamlehallen"),
    "km": distances.distance("Nord IK", "Fjell"),
}))
""", tmp_path)
    assert result.returncode == 0, result.stderr
    answer = json.loads(result.stdout)
    km = answer.pop("km")
    assert 60 < km < 110
    assert answer == {
        "clubs": ["Nord", "Nord Vest", "Fjell", "Vik", "Dal", "Sund"], "alias": "Nord", "hall name": "Nord Vest",
        "former arena": "Nordhallen", "other arena": ["Nord Vest", None], "built-in club": None,
        "built-in arena": [None, None], "profiles": None, "home": "Nord",
    }


@pytest.mark.parametrize(("text", "reason"), [
    ("club,arena\n", "no clubs"),
    ("club\nNord\n", "columns must be"),
    ("club,arena,url\nNord,Nordhallen,x\n", "columns must be"),
    ("club,arena\nNord,\n", "line 2: arena is empty"),
    ("club,arena\nNord\n", "must have 2 cells"),
    ("club,arena\nNord,A\nnord,B\n", "line 3: club 'nord' is already in use"),
    ("club,arena\nNord,Hallen\nVik,hallen\n", "already belongs to Nord"),
    ("club,arena,aliases\nNord,A,Kyst\nVik,B,kyst\n", "already belongs to Nord"),
    ("club,arena,latitude,longitude\nNord,A,60.1,\n", "give both"),
    ("club,arena,latitude,longitude\nNord,A,160.1,5\n", "between -90 and 90"),
])
def test_a_wrong_file_is_refused_whole(tmp_path, text, reason):
    with pytest.raises(RegionClubsError, match=reason):
        read_region_clubs(_file(tmp_path, text))


def test_a_missing_file_never_falls_back_to_the_built_in_clubs(tmp_path):
    result = _run(tmp_path / "missing.csv", "import tournament_scheduler.clubs.registry", tmp_path)
    assert result.returncode != 0
    assert "cannot read the clubs file" in result.stderr


def test_fixed_ice_times_that_the_code_does_not_know_are_not_free_ice(tmp_path):
    result = _run(_file(tmp_path, HEADER + ROWS), """
import json
from datetime import datetime
from tournament_scheduler.pipeline.stage2_scraping import Stage2Error, run
from tournament_scheduler.pipeline.state import PipelineState
config = {"sources": [{"name": "Nord", "type": "fixed_allocation"}], "teams": [{"club": "Nord"}]}
try:
    run(config, PipelineState("work"), datetime(2026, 9, 1), datetime(2026, 9, 30))
except Stage2Error as error:
    print(json.dumps(str(error)))
""", tmp_path)
    assert result.returncode == 0, result.stderr
    assert "Nord" in result.stdout


def test_a_season_is_planned_checked_and_exported_for_another_region(tmp_path):
    """Ice times by hand, plan, canonical season, move check and club calendars, with no RVV club anywhere."""
    result = _run(_file(tmp_path, HEADER + ROWS), "from tests.region_season import run; run()", tmp_path)
    assert result.returncode == 0, result.stderr[-3000:]
    answer = json.loads(result.stdout.splitlines()[-1])
    assert answer["calendar_status"] == {club: "known" for club in ("Nord", "Nord Vest", "Fjell", "Vik", "Dal", "Sund")}
    assert answer["tournaments"] > 0
    assert set(answer["arenas"]) <= {"Nordhallen", "Vesthallen", "Fjellhallen", "Vikhallen", "Dalhallen", "Sundhallen"}
    assert answer["hosts_match_arenas"] is True
    assert answer["inside_ice_time"] is True
    assert answer["outside_ice_time"] is False
    assert answer["leaked"] == []
