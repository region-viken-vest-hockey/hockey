"""Cancel in one step when the tournament has guests, was held back, or leaves a team with a long break."""

from __future__ import annotations

import pytest

from tests.shortage_support import SEASON, THIRD, leave_open_place, make_season
from tournament_scheduler.application.canonical_season import batch as batch_module
from tournament_scheduler.application.canonical_season.batch import batch_maintenance
from tournament_scheduler.application.canonical_season.cancel_tournament import cancel_tournament
from tournament_scheduler.application.canonical_season.cancellation import cancelled_for_good, held_back_ids
from tournament_scheduler.application.canonical_season.guest_slots import fill_guest_slot, reserve_guest_slot
from tournament_scheduler.application.canonical_season.plain_consequences import other_consequences
from tournament_scheduler.cli.cancel_tournament_command import render_cancel_tournament
from tournament_scheduler.infrastructure.canonical_season_store import SeasonStateError
from tournament_scheduler.publication.mutation_history import replay_recorded_mutations
from tournament_scheduler.publication.projection_guard import tournament_projection


def _cancel(service, confirm=None):
    return cancel_tournament(service, season=SEASON, tournament_id=THIRD, reason="No ice", confirm=confirm, actor="tester")


def _projected(snapshot):
    return tournament_projection(snapshot.schedule["plan"], snapshot.schedule.get("problem"), strict=False)[THIRD]


@pytest.mark.parametrize("filled", [False, True])
def test_a_tournament_with_a_guest_place_is_cancelled_with_the_code_from_an_earlier_preview(tmp_path, monkeypatch, filled):
    service = make_season(tmp_path)
    leave_open_place(service, THIRD, "D2")
    reserve_guest_slot(service, season=SEASON, tournament_id=THIRD, actor="tester")
    if filled:
        fill_guest_slot(service, season=SEASON, tournament_id=THIRD, slot_id=None, actor="tester",
                        external_team={"club": "Guest", "label": "Guest 1", "age_group": "U10"})
    before = service.load(SEASON)
    # Every call happens at another time, and the guest place is released at that time.
    clock = iter(f"2026-10-01T10:00:{second:02d}+00:00" for second in range(60))
    monkeypatch.setattr(batch_module, "_now_iso", lambda: next(clock))

    preview = _cancel(service)
    assert preview["confirm"] == _cancel(service)["confirm"]
    assert _cancel(service, confirm=preview["confirm"])["applied"] is True

    after = service.load(SEASON)
    assert _projected(after)["guest_slots"][0]["status"] == "released"
    # A published season is compared with the published plan plus what the history explains.
    new_events = after.decisions["history"][len(before.decisions["history"]):]
    replayed, _ = replay_recorded_mutations({THIRD: _projected(before)}, new_events)
    for field in ("cancelled", "guest_slots", "participants"):
        assert replayed[THIRD][field] == _projected(after)[field]


def test_a_held_back_tournament_can_be_cancelled_for_good_but_only_once(tmp_path):
    service = make_season(tmp_path)
    hold = {"season": SEASON, "operations": [{"op": "cancel", "tournament_id": THIRD, "reason": "waiting"}],
            "scope": [THIRD], "request_id": "hold", "actor": "tester"}
    review = batch_maintenance(service, dry_run=True, **hold)["verdict"]["review"]
    batch_maintenance(service, accept_reviewed_consequences=review["token"], accept_regression_reason="waiting", **hold)
    held = service.load(SEASON)
    assert held_back_ids(held.schedule["plan"], held.decisions) == {THIRD}
    with pytest.raises(SeasonStateError, match="already cancelled"):
        batch_maintenance(service, dry_run=True, **hold)

    preview = _cancel(service)
    assert preview["was_held_back"] is True
    assert "held back until now" in render_cancel_tournament(preview)
    assert _cancel(service, confirm=preview["confirm"])["applied"] is True
    after = service.load(SEASON)
    assert cancelled_for_good(after.schedule["plan"], after.decisions) == {THIRD}
    assert held_back_ids(after.schedule["plan"], after.decisions) == set()
    with pytest.raises(SeasonStateError, match="already cancelled"):
        _cancel(service)


def test_everything_that_is_accepted_is_said_in_plain_words(tmp_path):
    def item(code):
        return {"consequence": "A|A1|U10", "club": "A", "team": "A1", "age_group": "U10", "code": code}

    details = [{"code": "participation_count_changed", "before": 5, "after": 4},
               {"code": "temporal_coverage_materially_worse", "before": 49, "after": 76},
               {"code": "a_new_rule", "before": 1, "after": 2}]
    report = {"verdict": {"review": {"consequences": [item(detail["code"]) for detail in details]}},
              "team_consequences": {"A|A1|U10": {"material_regressions": details}}}
    rows = other_consequences(report)
    assert [row["text"] for row in rows] == ["its longest break goes from 49 to 76 days", "a new rule"]
    shown = render_cancel_tournament({**_cancel(make_season(tmp_path)), "also_worse": rows})
    assert "A1: its longest break goes from 49 to 76 days" in shown
