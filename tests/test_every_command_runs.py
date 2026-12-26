"""Every CLI command reaches its handler, and the handler agrees with its own parser.

A handler that reads an option its parser never defines, imports a name that moved or
prints a field its report does not have only fails when somebody runs that command.
This runs each command once with the least arguments its parser accepts, on a small
season. A refusal is a valid outcome; an exception is not.
"""

from __future__ import annotations

import argparse
from collections.abc import Iterator
from datetime import date
from pathlib import Path

import pytest

from tests.test_published_season_sealing import _tournaments_abc, _write_canonical
from tournament_scheduler.application.canonical_season import store_facade
from tournament_scheduler.cli import rvv_cli
from tournament_scheduler.models import SeasonPlan, Team, Tournament
from tournament_scheduler.pipeline.state import PipelineState, StageName, StageStatus
from tournament_scheduler.serialization.season_plan import season_plan_to_dict

SEASON = "2026-2027"
#: These read stdin or reach the network, a browser, a server, git or a long search. They have their own tests.
_NOT_RUN = {
    "activities", "audit-run", "calendars", "logs", "operate", "publish", "recovery-inject", "refresh-calendars",
    "rollback", "run", "scrape", "scrape-llm", "shell", "stage3", "plan", "registered-teams", "update",
}
_VALUES = {
    "season": SEASON,
    "tournament_id": "rvv-1",
    "club": "Alpha",
    "age_group": "U10",
    "minutes": "120",
}


def _commands(parser: argparse.ArgumentParser, path: tuple[str, ...] = ()) -> Iterator[tuple[str, ...]]:
    groups = [action for action in parser._actions if isinstance(action, argparse._SubParsersAction)]
    if not groups:
        yield path
    for group in groups:
        for name, child in group.choices.items():
            yield from _commands(child, (*path, name))


def _arguments(path: tuple[str, ...]) -> list[str]:
    parser = rvv_cli._build_parser()
    for name in path:
        group = next(action for action in parser._actions if isinstance(action, argparse._SubParsersAction))
        parser = group.choices[name]
    arguments = list(path)
    for action in parser._actions:
        required = action.required or (not action.option_strings and action.nargs not in ("?", "*"))
        if action.dest == "help" or not (required or action.dest == "dry_run"):
            continue
        if action.option_strings:
            arguments.append(action.option_strings[0])
        if action.nargs == 0:
            continue
        fallback = "2027-01-10" if "date" in action.dest else "1" if action.type in (int, float) else "x"
        arguments.append(_VALUES.get(action.dest) or (str(next(iter(action.choices))) if action.choices else fallback))
    return arguments


_COMMANDS = [path for path in _commands(rvv_cli._build_parser()) if not _NOT_RUN & set(path)]


@pytest.fixture
def workspace(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    _write_canonical(tmp_path / "season", _tournaments_abc())
    monkeypatch.chdir(tmp_path)
    return tmp_path


def _files(root: Path) -> dict[str, bytes]:
    return {str(path): path.read_bytes() for path in sorted(root.rglob("*")) if path.is_file()}


@pytest.mark.parametrize("path", _COMMANDS, ids=" ".join)
def test_command_reaches_its_handler(path, workspace, capsys):
    arguments = _arguments(path)
    before = _files(workspace / "season")
    try:
        code = rvv_cli.main(arguments)
    except SystemExit as stopped:
        code = stopped.code
    output = capsys.readouterr()
    assert "Missing season subcommand" not in output.out + output.err
    assert code in (0, 1, 2, 3, None), arguments
    if "--dry-run" in arguments:
        assert _files(workspace / "season") == before


def test_ice_time_override_is_listed_and_cleared_only_without_dry_run(workspace, capsys):
    _override(120)
    assert rvv_cli.main(["season", "ice-time-overrides", "--season", SEASON]) == 0
    assert "rvv-1 U10: 120 minutes" in capsys.readouterr().out

    clear = ["season", "clear-ice-time-minutes", "--season", SEASON, "--tournament-id", "rvv-1"]
    assert rvv_cli.main([*clear, "--dry-run"]) == 0
    assert store_facade.ice_time_override_report(season=SEASON)["active_count"] == 1
    assert rvv_cli.main([*clear, "--note", "window reverted"]) == 0
    assert store_facade.ice_time_override_report(season=SEASON)["active_count"] == 0


def _override(minutes: int) -> None:
    store_facade.set_ice_time_minutes(
        season=SEASON, tournament_id="rvv-1", minutes=minutes, request_id="club-mail", actor="tester", note="club mail"
    )


def test_history_is_compacted_only_with_apply(workspace, monkeypatch):
    seen = []
    report = {"compacted_moves": 0, "history_events": 0, "chars_saved": 0}
    monkeypatch.setattr(
        store_facade, "compact_history", lambda **kwargs: seen.append(kwargs["dry_run"]) or {**report, **kwargs}
    )
    command = ["season", "compact-history", "--season", SEASON]
    for flags in ([], ["--dry-run"], ["--apply"], ["--apply", "--dry-run"]):
        assert rvv_cli.main([*command, *flags]) == 0
    assert seen == [True, True, False, True]


def test_findings_without_a_message_are_listed(workspace, monkeypatch, capsys):
    finding = {
        "code": "stale_calendar_booking_association",
        "association_id": "calendar_booking:abc:rvv-1",
        "tournament_id": "rvv-1",
        "reasons": ["event_missing"],
    }
    monkeypatch.setattr(
        "tournament_scheduler.season.maintenance.list_findings",
        lambda *_args, **_kwargs: {"revision": "r", "finding_count": 1, "findings": [finding]},
    )
    assert rvv_cli.main(["season", "findings", "--season", SEASON]) == 0
    assert "rvv-1: event_missing" in " ".join(capsys.readouterr().out.split())


@pytest.fixture
def pipeline_plan(workspace, monkeypatch) -> PipelineState:
    monkeypatch.setattr("tournament_scheduler.cli.tournament_commands.do_re_export", lambda *_a, **_k: 0)
    monkeypatch.setattr("tournament_scheduler.cli.plan_adjustment_commands.do_re_export", lambda *_a, **_k: 0)
    teams = [Team(club=club, label=f"{club} 1", age_group="U10") for club in ("Jar", "Skien", "Kongsberg")]
    tournament = Tournament(
        id="t1", date=date(2027, 1, 16), arena="Jarhallen", age_group="U10", host_club="Jar", teams=teams
    )
    plan = SeasonPlan(tournaments=[tournament], start_date=date(2026, 10, 1), end_date=date(2027, 3, 31))
    state = PipelineState(".pipeline")
    state.write_stage(StageName.PLANNING, {"plan": season_plan_to_dict(plan)}, status=StageStatus.DONE)
    return state


def _planned(state: PipelineState) -> list[tuple[str, str]]:
    return [(row["id"], row["date"]) for row in state.read_stage(StageName.PLANNING)["plan"]["tournaments"]]


def test_tournaments_in_the_pipeline_plan_can_be_added_moved_and_removed(pipeline_plan, capsys):
    assert rvv_cli.main(["tournament", "list"]) == 0
    assert "t1" in capsys.readouterr().out

    add = ["tournament", "add", "--age-group", "U10", "--teams", "Jar 1, Skien 1", "--arena", "Skienhallen", "--date"]
    assert rvv_cli.main([*add, "not-a-date"]) == 1
    assert rvv_cli.main([*add, "2027-02-06"]) == 0
    assert [day for _id, day in _planned(pipeline_plan)] == ["2027-01-16", "2027-02-06"]

    assert rvv_cli.main(["replan", "--tournament-id", "t1"]) == 1
    assert rvv_cli.main(["replan", "--tournament-id", "t1", "--new-date", "2027-01-23", "--reason", "closed"]) == 0
    assert ("t1", "2027-01-23") in _planned(pipeline_plan)

    assert rvv_cli.main(["tournament", "remove", "--tournament-id", "t1"]) == 0
    assert rvv_cli.main(["tournament", "remove", "--tournament-id", "t1"]) == 1
    assert [day for _id, day in _planned(pipeline_plan)] == ["2027-02-06"]


def test_critic_lists_findings(pipeline_plan, monkeypatch, capsys):
    monkeypatch.setattr(
        "tournament_scheduler.cli.plan_critic.generate_critic_findings",
        lambda _plan: [{"category": "clump", "message": "Jar hosts too often"}],
    )
    assert rvv_cli.main(["critic"]) == 0
    assert "Jar hosts too often" in capsys.readouterr().out
