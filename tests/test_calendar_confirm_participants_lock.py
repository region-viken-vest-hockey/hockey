"""A calendar booking confirmation keeps the operator's participants lock."""

from __future__ import annotations

import copy
import json

import pytest

from tournament_scheduler.application.canonical_season.calendars.booking_approval import resolve_participants_lock
from tournament_scheduler.application.canonical_season.store_facade import (
    approve_tournament,
    confirm_calendar_booking,
    load_decisions,
    load_schedule,
    replace_participant,
    set_manual_booking_assertion,
)
from tournament_scheduler.booking.calendar_bookings import event_fingerprint
from tournament_scheduler.cli.season_canonical_commands import _cmd_season_confirm_calendar_booking
from tournament_scheduler.infrastructure.canonical_season_store import SeasonStateError
from tests.test_accepted_short_booking import _event, _problem, _promote, _teams, _tournament

SEASON = "2026-2027"
DATE = "2026-11-21"
TOURNAMENT = "rvv-0900"
SAME_SLOT = ("10:00", "12:00")
MOVED_SLOT = ("11:00", "12:30")


def _setup(tmp_path, *, lock):
    teams = _teams("U10", ("A", "B", "C", "D"))
    root = _promote(tmp_path, [_tournament(TOURNAMENT, age_group="U10", start="10:00", date_str=DATE, teams=teams)])
    if lock is not None:
        approve_tournament(season=SEASON, tournament_id=TOURNAMENT, root=root, actor="operator", participants_locked=lock)
    return root


def _problem_with(*events):
    # E1 is registered but not placed, so it is a valid incoming replacement.
    return _problem(age_group="U10", ice=120, teams=_teams("U10", ("A", "B", "C", "D", "E")), events=list(events), parallel_games=2)


def _confirm(root, slot, *, dry_run=False):
    event = _event(date=DATE, start=slot[0], end=slot[1], title="TURNERING U10")
    return confirm_calendar_booking(
        season=SEASON,
        root=root,
        event_fingerprint=event_fingerprint({**event, "club": "A"}),
        tournament_id=TOURNAMENT,
        actor="operator",
        note="accepted host calendar booking",
        problem=_problem_with(event),
        dry_run=dry_run,
    )


def _replace(root, *, dry_run=False):
    return replace_participant(
        season=SEASON, root=root, tournament_id=TOURNAMENT,
        remove_team_label="D1", add_team_label="E1", problem=_problem_with(), actor="operator",
        dry_run=dry_run,
    )


def _record(root):
    return load_decisions(SEASON, root=root)["decisions"][TOURNAMENT]


def _last_confirmation(root):
    return [e for e in load_decisions(SEASON, root=root)["history"] if e["event"] == "confirm_calendar_booking"][-1]


def _start(root):
    return load_schedule(SEASON, root=root)["plan"]["tournaments"][0]["start_time"]


def _change_roster_outside_the_lifecycle(root):
    path = root / SEASON / "schedule.json"
    saved = json.loads(path.read_text(encoding="utf-8"))
    tournament = saved["plan"]["tournaments"][0]
    tournament["teams"] = [team for team in tournament["teams"] if team["label"] != "D1"] + _teams("U10", ("E",))
    for game in tournament["games"]:
        game.update({side: "E1" for side in ("home", "away") if game[side] == "D1"})
    path.write_text(json.dumps(saved), encoding="utf-8")


@pytest.mark.parametrize("slot", [SAME_SLOT, MOVED_SLOT])
def test_lock_survives_confirmation_and_still_refuses_replacement(tmp_path, slot):
    root = _setup(tmp_path, lock=True)
    with pytest.raises(SeasonStateError, match="participant lock"):
        _replace(root)

    result = _confirm(root, slot)

    assert _start(root) == slot[0]
    assert result["approved"]["participants_locked"] is True
    assert result["participants_lock"] == {"previously_locked": True, "locked": True, "reason": "lock_current"}
    assert _record(root)["participants_locked"] is True
    assert _record(root)["placement_locked"] is True
    assert _last_confirmation(root)["details"]["participants_lock"] == result["participants_lock"]
    assert "canonical_participants_locked" in json.dumps(_replace(root, dry_run=True))
    with pytest.raises(SeasonStateError, match="participant lock"):
        _replace(root)


def test_dry_run_reports_the_applied_lock_without_writing(tmp_path):
    root = _setup(tmp_path, lock=True)
    before = load_decisions(SEASON, root=root)

    preview = _confirm(root, MOVED_SLOT, dry_run=True)

    assert load_decisions(SEASON, root=root) == before
    applied = _confirm(root, MOVED_SLOT)
    assert preview["participants_lock"] == applied["participants_lock"]
    volatile = {"approved_at"}
    assert {k: v for k, v in preview["approved"].items() if k not in volatile} == {
        k: v for k, v in applied["approved"].items() if k not in volatile
    }


@pytest.mark.parametrize("lock", [None, False])
def test_unlocked_roster_stays_unlocked_and_editable(tmp_path, lock):
    root = _setup(tmp_path, lock=lock)

    result = _confirm(root, MOVED_SLOT)

    assert result["participants_lock"] == {"previously_locked": False, "locked": False, "reason": "not_locked"}
    assert _record(root)["participants_locked"] is False
    # The preview evaluates the replacement itself instead of stopping at a lock.
    preview = json.dumps(_replace(root, dry_run=True))
    assert "canonical_participants_locked" not in preview
    assert "participation_count_changed" in preview


def test_repeat_confirmation_keeps_the_lock(tmp_path):
    root = _setup(tmp_path, lock=True)
    _confirm(root, MOVED_SLOT)

    result = _confirm(root, MOVED_SLOT)

    assert result["participants_lock"]["reason"] == "lock_current"
    assert _record(root)["participants_locked"] is True


@pytest.mark.parametrize("slot", [SAME_SLOT, MOVED_SLOT])
def test_lock_over_a_changed_roster_is_not_carried(tmp_path, slot):
    root = _setup(tmp_path, lock=True)
    _change_roster_outside_the_lifecycle(root)

    result = _confirm(root, slot)

    expected = {"previously_locked": True, "locked": False, "reason": "stale_lock_roster_not_proven_unchanged"}
    assert result["participants_lock"] == expected
    assert _record(root)["participants_locked"] is False
    assert _last_confirmation(root)["details"]["participants_lock"] == expected


def _move_by_club_statement(root):
    """A stated club window moves the start and leaves the locked approval stale."""
    set_manual_booking_assertion(
        season=SEASON, root=root, tournament_id=TOURNAMENT, booking_status="booked", actor="operator",
        note="club stated its window", reference="club email", problem=_problem_with(),
        stated_date=DATE, stated_start="10:30", stated_end="12:30",
    )
    assert _start(root) == "10:30"


def test_lock_made_stale_only_by_a_recorded_slot_change_is_carried(tmp_path):
    root = _setup(tmp_path, lock=True)
    _move_by_club_statement(root)

    result = _confirm(root, MOVED_SLOT)

    assert result["participants_lock"] == {
        "previously_locked": True, "locked": True, "reason": "stale_placement_only_roster_unchanged",
    }
    with pytest.raises(SeasonStateError, match="participant lock"):
        _replace(root)


def test_recorded_slot_change_does_not_hide_a_roster_change(tmp_path):
    root = _setup(tmp_path, lock=True)
    _move_by_club_statement(root)
    _change_roster_outside_the_lifecycle(root)

    result = _confirm(root, MOVED_SLOT)

    assert result["participants_lock"]["locked"] is False
    assert _record(root)["participants_locked"] is False


def test_explicitly_stale_approval_never_carries_its_lock(tmp_path):
    root = _setup(tmp_path, lock=True)
    decisions = copy.deepcopy(load_decisions(SEASON, root=root))
    decisions["decisions"][TOURNAMENT]["status"] = "stale_approval"
    tournament = load_schedule(SEASON, root=root)["plan"]["tournaments"][0]

    assert resolve_participants_lock(decisions, tournament) == {
        "previously_locked": True, "locked": False, "reason": "stale_approval_requires_explicit_reapproval",
    }


@pytest.mark.parametrize(("locked", "warns"), [(True, False), (False, True)])
def test_cli_warns_only_when_a_lock_is_not_carried(monkeypatch, capsys, locked, warns):
    from argparse import Namespace

    monkeypatch.setattr(
        "tournament_scheduler.application.canonical_season.store_facade.confirm_calendar_booking",
        lambda **_: {"participants_lock": {"previously_locked": True, "locked": locked, "reason": "why"}},
    )
    args = Namespace(
        season=SEASON, event_fingerprint="fp", tournament_id=TOURNAMENT, root="unused", actor=None, note="",
        dry_run=False, supersede_manual_assertion=None, json=False,
    )

    assert _cmd_season_confirm_calendar_booking(args) == 0
    assert ("Participants lock not carried over" in capsys.readouterr().out) is warns
