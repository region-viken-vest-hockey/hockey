"""A move may only name an arena and a host club that exist."""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.test_season_state import _stage_plan, _two_tournament_candidate
from tournament_scheduler.application.canonical_season.move_target import resolve_arena, resolve_host_club
from tournament_scheduler.application.canonical_season.store_facade import (
    SeasonStateError, batch_maintenance, load_schedule, move_tournament, promote_from_stage3,
)
from tournament_scheduler.pipeline.state import PipelineState

SEASON = "2026-2027"
TID = "u10-a-20260912"
PLAN = _two_tournament_candidate()


@pytest.fixture
def root(tmp_path: Path) -> Path:
    _stage_plan(PipelineState(tmp_path / ".pipeline"), _two_tournament_candidate())
    promote_from_stage3(work_dir=tmp_path / ".pipeline", root=tmp_path / "season", actor="tester")
    return tmp_path / "season"


@pytest.mark.parametrize("target", [{"arena": "Nowhere"}, {"host_club": "Nobody"}])
def test_a_move_or_batch_naming_an_unknown_place_is_refused_and_writes_nothing(root: Path, target) -> None:
    before = (root / SEASON / "schedule.json").read_bytes()
    with pytest.raises(SeasonStateError, match="unknown .* expected one of"):
        move_tournament(season=SEASON, tournament_id=TID, root=root, **target)
    with pytest.raises(SeasonStateError, match="unknown .* expected one of"):
        batch_maintenance(
            season=SEASON, root=root, scope=[TID], request_id="club-mail",
            operations=[{"op": "move", "tournament_id": TID, **target}],
        )
    assert (root / SEASON / "schedule.json").read_bytes() == before


def test_a_one_digit_hour_is_stored_like_every_other_start_time(root: Path) -> None:
    move_tournament(season=SEASON, tournament_id=TID, root=root, start_time="9:30")
    assert load_schedule(SEASON, root=root)["plan"]["tournaments"][0]["start_time"] == "09:30"


def test_registered_names_resolve_to_one_spelling() -> None:
    assert resolve_arena("skien ishall", PLAN) == resolve_arena("Skien ishall", PLAN)
    assert resolve_host_club("skien", PLAN, None) == "Skien"


def test_names_this_season_already_uses_are_known() -> None:
    assert resolve_arena("Arena B", PLAN) == "Arena B"
    assert resolve_host_club("B", PLAN, None) == "B"
