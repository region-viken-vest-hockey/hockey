"""Several changes as one proposal: previewed, confirmed by a person, then written once."""

from __future__ import annotations

import pytest

from tests.local_api_support import SEASON, TID, Client, move_intent
from tests.test_operate_change_preview import MOVE, OTHER, SWAP, _files, operate  # noqa: F401
from tournament_scheduler.application.canonical_season.reviewed_scenario import ReviewedScenarioChangedError
from tournament_scheduler.infrastructure.canonical_season_layout import SeasonStateError
from tournament_scheduler.infrastructure.canonical_season_store import CanonicalRevisionConflictError
from tournament_scheduler.local_api.launcher import build_app

REMOVE_UNKNOWN = {"op": "remove_participant", "tournament_id": TID, "remove_team": "Z9"}


@pytest.fixture
def env(operate):  # noqa: F811
    _, service, workspace = operate
    app = build_app(workspace, SEASON, service=service, operator="op")
    app.security.set_port(5555)
    client = Client(app).login()
    session = client.result("POST", "/api/v1/operate/sessions", {"season": SEASON})["session_id"]
    return app, service, workspace, client, session


def _revision(service):
    return service.load(SEASON).decisions["canonical_state_revision"]


def _body(service, *changes, rid="req-change-01"):
    return {"request_id": rid, "gesture": "change_set", "season": SEASON,
            "expected_revision": _revision(service), "changes": list(changes)}


def _submit(env, *changes, rid="req-change-01"):
    _, service, _, client, session = env
    return client.result("POST", f"/api/v1/operate/sessions/{session}/intents", _body(service, *changes, rid=rid))


def _apply(env, proposal, confirm=None):
    _, _, _, client, session = env
    return client.call("POST", f"/api/v1/operate/sessions/{session}/proposals/{proposal['proposal_id']}/apply",
                       {"confirm": confirm or proposal["digest"]})


def test_a_confirmed_change_set_is_written_once_exactly_as_previewed(env):
    app, service, workspace, _, _ = env
    before, revision = _files(workspace), _revision(service)
    out = _submit(env, SWAP, MOVE)
    assert out["outcome"] == "previewed", out
    proposal = out["proposal"]
    assert _files(workspace) == before
    assert {row["kind"] for row in proposal["preview"]["change_table"]} == {"moves", "swaps"}
    assert _apply(env, proposal, confirm="not-the-digest").status == 400
    assert _files(workspace) == before

    applied = _apply(env, proposal)
    assert applied.status == 200, applied.payload
    result = applied.payload["result"]["result"]
    assert result["changed_tournament_ids"] == sorted([TID, OTHER])
    assert result["revision_before"] == revision != result["revision_after"] == _revision(service)
    plan = {t["id"]: t for t in service.load(SEASON).schedule["plan"]["tournaments"]}
    assert plan[OTHER]["date"] == "2026-09-27"
    assert "H1" in {team["label"] for team in plan[TID]["teams"]}
    history = service.load(SEASON).decisions["history"][-1]
    assert (history["event"], history["actor"]) == ("batch_maintenance", "op")
    assert history["details"]["request_id"] == "req-change-01"
    assert _apply(env, proposal).payload["error"]["code"] == "replayed"


@pytest.mark.parametrize("change", [REMOVE_UNKNOWN, {**MOVE, "tournament_id": "no-such-tournament"}])
def test_a_refused_change_set_cannot_be_confirmed(env, change):
    _, _, workspace, _, _ = env
    before = _files(workspace)
    out = _submit(env, change)
    assert out["outcome"] == "blocked"
    assert out["proposal"]["preview"]["blockers"]
    assert _apply(env, out["proposal"]).status == 422
    assert _files(workspace) == before


def test_another_change_to_the_season_makes_the_proposal_stale(env):
    _, service, _, _, _ = env
    proposal = _submit(env, SWAP)["proposal"]
    service.move_tournament(season=SEASON, tournament_id=OTHER, start_time="11:00", actor="other-tab")
    after = _revision(service)
    refused = _apply(env, proposal)
    assert (refused.status, refused.payload["error"]["code"]) == (409, "stale_revision")
    assert _revision(service) == after


def test_a_new_proposal_replaces_one_that_touches_the_same_tournament(env):
    app, service, _, client, session = env
    both = _submit(env, SWAP)["proposal"]
    move = client.result("POST", f"/api/v1/operate/sessions/{session}/intents",
                         move_intent("req-change-02", revision=_revision(service)))["proposal"]
    assert app.operate.proposals.get(both["proposal_id"]).status == "superseded"
    _submit(env, MOVE, rid="req-change-03")  # another tournament: leaves the move alone
    assert app.operate.proposals.get(move["proposal_id"]).status == "pending"


def _lost_race():
    refusal = SeasonStateError("the canonical revision changed; nothing was written")
    refusal.__cause__ = CanonicalRevisionConflictError(expected_revision="a", current_revision="b")
    return refusal


@pytest.mark.parametrize(("failure", "code", "status"), [
    (_lost_race, "stale_revision", "stale"),
    (lambda: ReviewedScenarioChangedError("preview again"), "stale_revision", "stale"),
    (lambda: SeasonStateError("something else"), "recovery_required", "recovery_required"),
    (lambda: OSError("disk"), "recovery_required", "recovery_required"),
])
def test_only_a_typed_refusal_counts_as_nothing_written(env, monkeypatch, failure, code, status):
    app, service, _, _, _ = env
    proposal = _submit(env, SWAP)["proposal"]

    def fail(**_):
        raise failure()

    monkeypatch.setattr(service, "batch_maintenance", fail)
    refused = _apply(env, proposal)
    assert (refused.status, refused.payload["error"]["code"]) == (409, code)
    assert app.operate.proposals.get(proposal["proposal_id"]).status == status


def test_a_sealed_season_stays_read_only(env, monkeypatch):
    _, service, _, _, _ = env
    monkeypatch.setattr(service, "season_lifecycle_report",
                        lambda s: {"state": "published_sealed", "sealed": True, "reconciliation": {"ok": True}})
    out = _submit(env, SWAP)
    assert (out["outcome"], out["reason"]) == ("blocked", "season_sealed_read_only")


@pytest.mark.parametrize("wrong", [
    {"changes": []}, {"changes": None}, {"changes": [{**MOVE, "date": "27.09.2026"}]}, {"expected_revision": None},
    {"tournament_id": TID}, {"gesture": "calendar_edit"},
])
def test_a_malformed_change_set_is_refused_at_the_door(env, wrong):
    _, service, _, client, session = env
    body = {**_body(service, SWAP), **wrong}
    assert client.call("POST", f"/api/v1/operate/sessions/{session}/intents", body).status == 400
