"""A request is previewed with the verdict it would get after it is recorded."""

from __future__ import annotations

import pytest

from tests.local_api_support import SEASON
from tests.test_season_state import _stage_plan, _two_tournament_candidate
from tournament_scheduler.application.canonical_season.request_preview import preview_request
from tournament_scheduler.application.canonical_season.store_facade import promote_from_stage3
from tournament_scheduler.application.canonical_season_service import CanonicalSeasonService
from tournament_scheduler.infrastructure.canonical_season_store import SeasonStateError
from tournament_scheduler.pipeline.state import PipelineState

A1, B1 = {"club": "A", "label": "A1"}, {"club": "B", "label": "B1"}
REQUESTS = [
    ({"type": "team_unavailable", "teams": [A1], "date_from": "2026-09-12"}, 1),
    ({"type": "team_unavailable", "teams": [A1], "date_from": "2026-09-01", "date_to": "2026-09-30"}, 2),
    ({"type": "team_unavailable", "teams": [A1], "date_from": "2026-10-01"}, 0),
    ({"type": "minimum_gap", "teams": [A1], "min_days": 14}, 1),
    ({"type": "minimum_gap", "teams": [A1], "min_days": 8}, 0),
    ({"type": "opponent_avoidance", "teams": [A1, B1], "date_from": "2026-09-20"}, 1),
]


@pytest.fixture
def service(tmp_path):
    _stage_plan(PipelineState(tmp_path / ".pipeline"), _two_tournament_candidate())
    promote_from_stage3(work_dir=tmp_path / ".pipeline", root=tmp_path / "season", actor="tester")
    return CanonicalSeasonService(root=tmp_path / "season", write_gate=lambda: None)


@pytest.mark.parametrize(("request_", "conflicts"), REQUESTS)
def test_the_preview_agrees_with_the_recorded_request(service, request_, conflicts):
    before = service.load(SEASON).decisions["canonical_state_revision"]
    answer = preview_request(service, season=SEASON, **request_)
    assert service.load(SEASON).decisions["canonical_state_revision"] == before == answer["revision"]
    assert len(answer["conflicts"]) == conflicts
    assert answer["satisfied"] is (conflicts == 0)
    assert answer["already_recorded"] is False

    recorded = service.add_request_constraint(season=SEASON, request_id="club-mail", actor="tester", **request_)
    assert [c["message"] for c in answer["conflicts"]] == [v["message"] for v in recorded["constraint"]["violations"]]
    assert preview_request(service, season=SEASON, **request_)["already_recorded"] is True


@pytest.mark.parametrize("request_", [
    {"type": "team_unavailable", "teams": [A1], "date_from": "2036-10-01"},
    {"type": "team_unavailable", "teams": [A1], "date_from": "2025-10-01", "date_to": "2025-10-31"},
    {"type": "opponent_avoidance", "teams": [A1, B1], "date_from": "2036-10-01"},
])
def test_a_request_the_season_can_never_act_on_is_refused_and_not_recorded(service, request_):
    before = service.load(SEASON).decisions["canonical_state_revision"]
    with pytest.raises(SeasonStateError, match="outside the season"):
        preview_request(service, season=SEASON, **request_)
    with pytest.raises(SeasonStateError, match="outside the season"):
        service.add_request_constraint(season=SEASON, request_id="club-mail", actor="tester", **request_)
    assert service.load(SEASON).decisions["canonical_state_revision"] == before


def test_every_conflict_names_where_and_when(service):
    answer = preview_request(service, season=SEASON, type="minimum_gap", teams=[A1], min_days=14)
    assert [(t["id"], t["date"], t["arena"]) for t in answer["conflicts"][0]["tournaments"]] == [
        ("u10-a-20260912", "2026-09-12", "Arena A"), ("u10-b-20260920", "2026-09-20", "Arena B")]


@pytest.mark.parametrize(("request_", "reason"), [
    ({"type": "team_unavailable", "teams": [{"club": "A", "label": "A9"}], "date_from": "2026-09-12"}, "Unknown team"),
    ({"type": "team_unavailable", "teams": [A1]}, "requires --date-from"),
    ({"type": "opponent_avoidance", "teams": [A1], "date_from": "2026-09-12"}, "two"),
    ({"type": "host_sibling_participation_preference", "teams": [A1], "date_from": "2026-09-12"}, "Unsupported"),
])
def test_an_unclear_request_is_refused(service, request_, reason):
    with pytest.raises(SeasonStateError, match=reason):
        preview_request(service, season=SEASON, **request_)
