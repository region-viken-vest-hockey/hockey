"""The team list has one owner: SharePoint or an imported file."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from tournament_scheduler.cli.rvv_cli import main
from tournament_scheduler.intake import registration_import
from tournament_scheduler.intake.registration_source import (
    RegistrationSourceError,
    check_snapshot,
    check_succession,
    parse_state,
    require_owner,
    snapshot_facts,
    state_bytes,
)

ROOT = Path(__file__).resolve().parents[1]
HEADER = "club,label,age_group\n"
OLD = HEADER + "Jar,Jar 1,U10\nSkien,Skien,U10\n"
NEW = HEADER + "Jar,Jar 1,U10\nKongsberg,Kongsberg,U7\n"


def _sharepoint(text: str, issue: int) -> dict:
    return {**snapshot_facts(text.encode()), "source": "sharepoint", "source_issue_number": issue}


@pytest.fixture
def team_list(tmp_path: Path) -> Path:
    path = tmp_path / "registrations" / "registered-teams.csv"
    path.parent.mkdir()
    path.write_text(OLD, encoding="utf-8")
    path.with_name("source-state.json").write_bytes(state_bytes(_sharepoint(OLD, 7)))
    return path


def _state(team_list: Path) -> dict:
    return parse_state(team_list.with_name("source-state.json").read_bytes())


def _run(capsys, *arguments: str) -> tuple[int, dict]:
    code = main(["registrations", *arguments, "--json"])
    return code, json.loads(capsys.readouterr().out)


def _import(capsys, source: Path, team_list: Path, *extra: str) -> tuple[int, dict]:
    return _run(capsys, "import", str(source), "--list", str(team_list), "--supplied-by", "season planner", *extra)


def _saved(capsys, source: Path, team_list: Path, *extra: str) -> dict:
    _code, preview = _import(capsys, source, team_list, "--dry-run", *extra)
    code, report = _import(capsys, source, team_list, "--apply", "--reviewed-token", preview["reviewed_token"], *extra)
    assert code == 0, report
    return report


def _file(tmp_path: Path, text: str, name: str = "teams.csv") -> Path:
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    return path


def _refused(code: str):
    return pytest.raises(RegistrationSourceError, check=lambda error: error.code == code)


def _bytes(team_list: Path) -> dict[str, bytes]:
    return {path.name: path.read_bytes() for path in team_list.parent.iterdir()}


def test_a_file_replaces_the_list_only_after_the_reviewed_change_is_confirmed(capsys, tmp_path, team_list):
    source, before = _file(tmp_path, NEW), _bytes(team_list)
    code, preview = _import(capsys, source, team_list, "--dry-run", "--take-over")
    assert (code, preview["status"]) == (0, "preview")
    assert preview["added"] == [{"club": "Kongsberg", "label": "Kongsberg", "age_group": "U7"}]
    assert preview["removed"] == [{"club": "Skien", "label": "Skien", "age_group": "U10"}]
    assert _import(capsys, source, team_list, "--apply", "--take-over")[1]["code"] == "not_reviewed"
    assert _bytes(team_list) == before

    token = ("--reviewed-token", preview["reviewed_token"])
    assert _import(capsys, source, team_list, "--apply", "--take-over", *token)[1]["status"] == "applied"
    assert team_list.read_text(encoding="utf-8") == NEW
    state = _state(team_list)
    assert (state["source"], state["source_generation"], state["supplied_by"]) == ("file", 1, "season planner")
    assert state["previous_source"] == {"source": "sharepoint", "generation": 7}
    check_snapshot(state, team_list.read_bytes())


def test_a_file_that_changed_after_the_review_is_not_saved(capsys, tmp_path, team_list):
    source = _file(tmp_path, NEW)
    _code, preview = _import(capsys, source, team_list, "--dry-run", "--take-over")
    source.write_text(OLD, encoding="utf-8")
    before = _bytes(team_list)
    code, report = _import(capsys, source, team_list, "--apply", "--take-over", "--reviewed-token", preview["reviewed_token"])
    assert (code, report["code"]) == (1, "not_reviewed")
    assert _bytes(team_list) == before


def test_neither_source_replaces_the_list_of_the_other(capsys, tmp_path, team_list):
    source, before = _file(tmp_path, NEW), _bytes(team_list)
    assert _import(capsys, source, team_list, "--dry-run")[1]["code"] == "wrong_source"
    assert _bytes(team_list) == before
    _saved(capsys, source, team_list, "--take-over")
    with _refused("wrong_source"):
        require_owner(_state(team_list), "sharepoint")
    require_owner({}, "sharepoint")


def test_the_list_can_go_back_to_sharepoint_and_its_next_sync_is_newer(capsys, tmp_path, team_list):
    _saved(capsys, _file(tmp_path, NEW), team_list, "--take-over")
    from_file = _state(team_list)
    arguments = ("set-source", "sharepoint", "--list", str(team_list))
    token = _run(capsys, *arguments, "--dry-run")[1]["reviewed_token"]
    assert _run(capsys, *arguments, "--apply", "--reviewed-token", token)[0] == 0
    state, teams = _state(team_list), NEW.encode()
    assert team_list.read_bytes() == teams
    require_owner(state, "sharepoint")
    assert state["source_issue_number"] == 7
    check_succession(state, teams, from_file, teams)
    check_succession(_sharepoint(OLD, 8), OLD.encode(), state, teams)
    with _refused("unrecorded_edit"):
        check_succession(state, OLD.encode(), from_file, teams)


def test_sharepoint_can_take_a_list_that_never_came_from_it(capsys, tmp_path):
    team_list = tmp_path / "new" / "teams.csv"
    _saved(capsys, _file(tmp_path, NEW), team_list)
    arguments = ("set-source", "sharepoint", "--list", str(team_list))
    token = _run(capsys, *arguments, "--dry-run")[1]["reviewed_token"]
    assert _run(capsys, *arguments, "--apply", "--reviewed-token", token)[0] == 0
    check_snapshot(_state(team_list), team_list.read_bytes())


def test_a_hand_edit_is_refused_until_it_is_imported(capsys, tmp_path, team_list):
    first = _file(tmp_path, NEW)
    _saved(capsys, first, team_list, "--take-over")
    edited = NEW + "Skien,Skien,U9\n"
    team_list.write_text(edited, encoding="utf-8")
    with _refused("unrecorded_edit"):
        check_snapshot(_state(team_list), team_list.read_bytes())
    assert _import(capsys, first, team_list, "--dry-run")[1]["code"] == "unrecorded_edit"
    # Importing the edited list itself records it. This also finishes an interrupted import.
    _saved(capsys, _file(tmp_path, edited, "edited.csv"), team_list)
    check_snapshot(_state(team_list), team_list.read_bytes())
    assert _state(team_list)["source_generation"] == 2


def test_a_list_without_a_recorded_source_is_not_overwritten(capsys, tmp_path, team_list):
    team_list.with_name("source-state.json").unlink()
    assert _import(capsys, _file(tmp_path, NEW), team_list, "--dry-run")[1]["code"] == "unrecorded_edit"
    _saved(capsys, _file(tmp_path, OLD, "same.csv"), team_list)


def test_importing_the_same_list_again_changes_nothing(capsys, tmp_path, team_list):
    source = _file(tmp_path, NEW)
    _saved(capsys, source, team_list, "--take-over")
    before = _bytes(team_list)
    assert _saved(capsys, source, team_list)["status"] == "unchanged"
    assert _bytes(team_list) == before


@pytest.mark.parametrize(("text", "reason"), [
    (HEADER + "Jar,Jar 1,U10\nJar,,U10\n", "Rad 3"),
    (HEADER + "Jar,Jar 1,U10\nJar,Jar 1,U10\n", "Rad 3"),
    (HEADER + "Jar,Jar 1,U10\nNowhere,X,U10\n", "Rad 3: ukjent klubb 'Nowhere'"),
    (HEADER + "Jar,Jar 1,U99\n", "Rad 2: ukjent aldersgruppe 'U99'"),
    ("club,label\nJar,Jar 1\n", "age_group"),
    (HEADER + "Jar,Jar 1,U10\nJar,Jar 2,U10,oops\n", "Rad 3: 4 felt"),
    (HEADER + "Jar,Jar 1\n", "Rad 2: 2 felt"),
    ("club,label,age_group,Club\nJar,Jar 1,U10,Skien\n", "Kolonnen 'club' finnes flere ganger"),
    (HEADER + "Jar,Jar 1,U10\n\n\nNowhere,X,U10\n", "Rad 5: ukjent klubb"),
    (HEADER + "Jar,Jar 1,U10\n\n\nJar,,U10\n", "Rad 5: 'label'"),
    (HEADER + "Jar,Jar 1,U10\nJar IL,Jar 1,U10\n", "Rad 3: samme lag som rad 2"),
    (HEADER + "Jar,Jar 1,U10\nJar Ishockeyklubb,JAR 1,U10\n", "Rad 3: samme lag som rad 2"),
    (HEADER + "Kongsberg/Tønsberg,X,U10\nTønsberg/Kongsberg,X,U10\n", "Rad 3: samme lag som rad 2"),
    (HEADER + 'Jar,"Jar 1,U10\n', "cannot read"),
    (HEADER, "no teams"),
])
def test_one_bad_row_refuses_the_whole_file(capsys, tmp_path, team_list, text, reason):
    before = _bytes(team_list)
    code, report = _import(capsys, _file(tmp_path, text), team_list, "--dry-run", "--take-over")
    assert (code, report["code"]) == (1, "invalid_file")
    assert reason in report["message"]
    assert _bytes(team_list) == before


def test_a_cooperative_team_and_extra_columns_are_accepted(capsys, tmp_path, team_list):
    text = "Club,Label,Age group,Contact\nKongsberg/Tønsberg,Kongsberg/Tønsberg,JU12,private@example.org\n"
    _saved(capsys, _file(tmp_path, text), team_list, "--take-over")
    assert team_list.read_text(encoding="utf-8") == HEADER + "Kongsberg/Tønsberg,Kongsberg/Tønsberg,JU12\n"
    assert all(b"private" not in content for content in _bytes(team_list).values())


def test_a_failed_second_write_is_finished_by_the_same_import(capsys, tmp_path, team_list, monkeypatch):
    source, replace = _file(tmp_path, NEW), registration_import._replace

    def fail_on_state(path, data):
        if path.name == "source-state.json":
            raise OSError("disk full")
        replace(path, data)

    _code, preview = _import(capsys, source, team_list, "--dry-run", "--take-over")
    monkeypatch.setattr(registration_import, "_replace", fail_on_state)
    assert _import(capsys, source, team_list, "--apply", "--take-over", "--reviewed-token", preview["reviewed_token"])[0] == 1
    monkeypatch.setattr(registration_import, "_replace", replace)
    _saved(capsys, source, team_list, "--take-over")
    check_snapshot(_state(team_list), team_list.read_bytes())


def test_an_older_or_unnumbered_snapshot_is_refused():
    old, new = OLD.encode(), NEW.encode()
    check_succession(_sharepoint(NEW, 8), new, _sharepoint(OLD, 7), old)
    with _refused("older_snapshot"):
        check_succession(_sharepoint(OLD, 7), old, _sharepoint(NEW, 8), new)
    with _refused("unrecorded_edit"):
        check_succession(_sharepoint(NEW, 7), new, _sharepoint(OLD, 7), old)


def test_a_source_change_must_start_from_the_list_it_replaces(capsys, tmp_path, team_list):
    _saved(capsys, _file(tmp_path, NEW), team_list, "--take-over")
    state = _state(team_list)
    check_succession(state, NEW.encode(), _sharepoint(OLD, 7), OLD.encode())
    with _refused("older_snapshot"):
        check_succession(state, NEW.encode(), _sharepoint(OLD, 8), OLD.encode())
    with _refused("wrong_source"):
        check_succession(_sharepoint(OLD, 7), OLD.encode(), state, NEW.encode())


@pytest.mark.parametrize("state", [
    b"{", b"[]", b'{"source": "mail"}', b'{"source": "sharepoint", "source_issue_number": 0}',
    b'{"source": "file", "source_generation": 1}',
])
def test_an_unusable_state_file_is_refused(state):
    with _refused("invalid_state"):
        parse_state(state)


def test_the_integrity_script_needs_no_installed_packages_and_accepts_the_repository_list():
    result = subprocess.run(
        [sys.executable, "-S", "scripts/check-registration-snapshot.py"], cwd=ROOT, capture_output=True, text=True
    )
    assert result.returncode == 0, result.stderr
    assert "registration snapshot OK" in result.stdout


def test_the_sharepoint_import_checks_the_owner_before_it_writes():
    workflow = (ROOT / ".github/workflows/sharepoint-registrations-import.yml").read_text(encoding="utf-8")
    assert 0 < workflow.index('require_owner(previous_state, "sharepoint")') < workflow.index("canonical_path.write_bytes")
