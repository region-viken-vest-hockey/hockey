"""A season is planned with commands only, from CSV files instead of ``input.xlsx``."""

from __future__ import annotations

import csv
import os
import subprocess
import sys
from datetime import date, timedelta
from pathlib import Path

import pytest

from tests.test_region_clubs import HEADER, ROWS
from tournament_scheduler.pipeline.fingerprints import input_sha256
from tournament_scheduler.pipeline.input_workbook import read_public_teams
from tournament_scheduler.pipeline.season_directory import SeasonDirectoryError
from tournament_scheduler.pipeline.stage1_config import load_effective_config, run
from tournament_scheduler.pipeline.state import PipelineState, StageName

ROOT = Path(__file__).resolve().parents[1]
CLUBS = ("Nord", "Nord Vest", "Fjell", "Vik", "Dal", "Sund")
#: The first whole season that has not started, so that no date is in the past.
YEAR = date.today().year + 1
FIRST, LAST = date(YEAR, 9, 1), date(YEAR + 1, 3, 31)


def _directory(root: Path, clubs: tuple[str, ...]) -> Path:
    directory = root / "season-input"
    directory.mkdir()
    (directory / "settings.csv").write_text(f"felt,verdi\nstart_date,{FIRST}\nend_date,{LAST}\n", encoding="utf-8")
    (directory / "age_groups.csv").write_text(
        "age_group,parallel_games,round_length_minutes,rounds_per_tournament,ice_time_minutes,"
        "deltakelser_per_lag_før_jul,deltakelser_per_lag_etter_jul\nU10,3,15,5,120,2,2\n", encoding="utf-8")
    (directory / "sources.csv").write_text(
        "name,type,url\n" + "".join(f"{club},manual_ice_time,\n" for club in clubs), encoding="utf-8")
    return directory


def _teams(clubs: tuple[str, ...]) -> str:
    return "club,label,age_group\n" + "".join(f"{club},{club} {n},U10\n" for club in clubs for n in (1, 2))


@pytest.fixture
def directory(tmp_path: Path) -> Path:
    path = _directory(tmp_path, ("Jar", "Skien"))
    (path / "teams.csv").write_text(_teams(("Jar", "Skien")), encoding="utf-8")
    return path


def test_the_files_give_the_stage_1_config(tmp_path, directory):
    state = PipelineState(tmp_path / ".pipeline")
    run(directory, state)
    config = load_effective_config(state)
    assert (config["start_date"], config["end_date"]) == (str(FIRST), str(LAST))
    assert [team["label"] for team in config["teams"]] == ["Jar 1", "Jar 2", "Skien 1", "Skien 2"]
    assert config["participation_targets_by_age_group"] == {"U10": {"before_christmas": 2, "after_christmas": 2}}
    assert [team["label"] for team in read_public_teams(directory)] == ["Jar 1", "Jar 2", "Skien 1", "Skien 2"]


def test_a_changed_team_file_makes_the_plan_stale(tmp_path, directory):
    state = PipelineState(tmp_path / ".pipeline")
    run(directory, state)
    assert state.invalidate_if_config_fingerprint_changed() is False
    before = input_sha256(directory)
    (directory / "teams.csv").write_text(_teams(("Jar",)), encoding="utf-8")
    assert input_sha256(directory) != before
    assert state.invalidate_if_config_fingerprint_changed() is True
    assert state.is_stale(StageName.CONFIG)


@pytest.mark.parametrize(("name", "text", "reason"), [
    ("teams.csv", "club,label,age_group\nJar,,U10\n", "teams#1: missing label"),
    ("allocations.csv", "venue_id,starts_at,ends_at\njar,2027-10-02T10:00,2027-10-02T12:00\n", "sources set-ice-time"),
    ("datopreferanser.csv", "fra,til,vekt\n", "datopreferanser.csv: unknown file"),
    ("deltakerpooler.csv", "club\n", "deltakerpooler.csv: unknown file"),
    ("Bookings.csv", "tournament_id\n", "Bookings.csv: unknown file"),
    ("age_groups.csv", "age_group,paralell_games\nU10,3\n", "unknown column.*paralell_games"),
    ("age_groups.csv", "age_group,parallel_games\nU10,3\nU10,2\n", "'U10' is repeated"),
    ("age_groups.csv", "age_group,parallel_games\n,3\n", "age group is blank"),
    ("sources.csv", "name,type,url,\nJar,manual_ice_time,,x\n", "column without a name"),
    ("settings.csv", f"felt,verdi\nstart_date,{FIRST}\nend_date,{LAST}\nvekt_kap,3\n", "unknown settings: vekt_kap"),
])
def test_files_that_cannot_be_used_are_named(tmp_path, directory, name, text, reason):
    (directory / name).write_text(text, encoding="utf-8")
    with pytest.raises(SeasonDirectoryError, match=reason):
        run(directory, PipelineState(tmp_path / ".pipeline"))


def test_another_region_goes_from_a_team_file_to_a_season_with_commands_only(tmp_path):
    """No SharePoint, no GitHub, no Git and no workbook."""
    (tmp_path / "clubs.csv").write_text(HEADER + ROWS, encoding="utf-8")
    (tmp_path / "teams.csv").write_text(_teams(CLUBS), encoding="utf-8")
    directory = _directory(tmp_path, CLUBS)
    days = [FIRST + timedelta(days=n) for n in range((LAST - FIRST).days + 1)]
    with (tmp_path / "ice.csv").open("w", newline="") as handle:
        csv.writer(handle).writerows(
            [("date", "start", "end"), *((day, "11:00", "14:30") for day in days if day.weekday() >= 5)])
    env = {"PATH": "", "HOME": str(tmp_path), "PYTHONPATH": str(ROOT), "RVV_CLUBS_FILE": str(tmp_path / "clubs.csv"),
           "PYTHONIOENCODING": "utf-8", "SYSTEMROOT": os.environ.get("SYSTEMROOT", "")}

    def command(*arguments: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run([sys.executable, "-m", "tournament_scheduler.cli.rvv_cli", *arguments],
                              cwd=tmp_path, env=env, capture_output=True, text=True, timeout=300)

    importing = ("registrations", "import", "teams.csv", "--list", str(directory / "teams.csv"), "--supplied-by", "region")
    preview = command(*importing, "--dry-run")
    assert command(*importing, "--apply", "--reviewed-token", preview.stdout.split()[-1]).returncode == 0, preview.stderr
    for club in CLUBS:
        entered = command("sources", "set-ice-time", "--club", club, "--file", "ice.csv", "--from", str(FIRST), "--to",
                          str(LAST), "--entered-by", "region", "--complete", "--valid-until", str(LAST))
        assert entered.returncode == 0, entered.stdout + entered.stderr
    # The exit code also reports how good the plan is, which a season this small does not decide.
    planned = command("run", "--input", str(directory), "--no-timestamped-export")
    assert "Stage 4" in planned.stdout, planned.stdout[-3000:] + planned.stderr[-3000:]
    assert "Nord 1" in (tmp_path / "export" / "input.html").read_text(encoding="utf-8")
    promoted = command("season", "promote")
    assert promoted.returncode == 0, promoted.stdout + promoted.stderr
    assert (tmp_path / "season" / f"{YEAR}-{YEAR + 1}" / "schedule.json").exists()
