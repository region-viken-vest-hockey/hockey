"""The governing booking floor is a slot-search rule, never a booked-ice comparison finding."""

from __future__ import annotations

from tournament_scheduler.booking.club_source_projection import SLOT_SEARCH_ONLY_CODES as PROJECTION_CODES
from tournament_scheduler.planning.booking_comparison import without_slot_search_only
from tournament_scheduler.shape.occupancy import SLOT_SEARCH_ONLY_CODES


def test_governing_minimum_is_the_slot_search_only_code():
    assert SLOT_SEARCH_ONLY_CODES == {"ice_time_governing_minimum"}
    assert PROJECTION_CODES is SLOT_SEARCH_ONLY_CODES


def test_without_slot_search_only_drops_only_those_codes_and_recomputes_ok():
    floor = {"code": "ice_time_governing_minimum", "tournament_id": "t1"}
    overlap = {"code": "arena_interval_conflict", "tournament_id": "t2"}

    only_floor = without_slot_search_only({"ok": False, "violations": [floor], "extra": 1})
    assert only_floor == {"ok": True, "violations": [], "extra": 1}

    mixed = without_slot_search_only({"ok": False, "violations": [floor, overlap]})
    assert mixed["ok"] is False and mixed["violations"] == [overlap]

    assert without_slot_search_only({"ok": True, "violations": []})["ok"] is True

