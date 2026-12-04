"""Regression contracts for slot verdicts, refusals and operator explanations."""

from datetime import date

import pytest

from tests.test_slot_candidates import _edit, _search, _seed
from tournament_scheduler.application.canonical_season import placements, slot_search
from tournament_scheduler.application.canonical_season.slot_verdict import slot_verdict
from tournament_scheduler.booking.assessment_candidates import source_supports_negative_absence
from tournament_scheduler.booking.source_coverage import source_supports_date_coverage
from tournament_scheduler.booking.calendar_date_support import date_support
from tournament_scheduler.cli.season_slot_render import render_slot_lines
from tournament_scheduler.infrastructure.canonical_season_store import SeasonStateError

GATES = dict.fromkeys(("schedule_acceptable", "consequences_acceptable", "change_protection_acceptable", "request_constraints_acceptable"), True)
OK = {"status": "safe_to_apply", "applicable": True, "blockers": [], "checks": GATES}


@pytest.mark.parametrize("changes,locked", [
    ({"checks": {**GATES, "schedule_acceptable": False}}, False),
    ({"checks": {**GATES, "schedule_acceptable": 1}}, False),
    ({"checks": {**GATES, "schedule_acceptable": None}}, False),
    ({"applicable": False}, False),
    ({"not_evaluated": ["schedule_acceptable"]}, False),
    ({"checks": {**GATES, "consequences_acceptable": False}, "status": "blocked", "applicable": False,
      "blockers": ["would_require_unapprove_first"]}, True),
    ({}, True),
    ({"status": "blocked", "applicable": False}, True),
    ({"status": "blocked", "blockers": ["would_require_unapprove_first"]}, True),
    ({"blockers": ["would_require_unapprove_first"]}, False),
])
def test_contradictory_verdicts_never_claim_feasibility(changes, locked):
    verdict = slot_verdict({**OK, **changes}, [], placement_locked=locked)
    assert verdict["status"] == "blocked"
    assert verdict["blockers"] and not verdict["feasible"] and not verdict["applicable"]


@pytest.mark.parametrize("phase", ["verification", "consequences"])
def test_unexpected_evaluation_failure_aborts_discovery(tmp_path, monkeypatch, phase):
    root = _seed(tmp_path)
    def fail(*args, **kwargs):
        raise SeasonStateError("unexpected evaluation failure")
    if phase == "verification":
        monkeypatch.setattr(placements, "verify_canonical_candidate", fail)
    else:
        from tournament_scheduler.application.canonical_season import move_summary
        monkeypatch.setattr(move_summary, "attach_move_booked_fairness", fail)
    with pytest.raises(SeasonStateError, match="unexpected evaluation failure"):
        _search(root)


def test_coverage_owner_supports_empty_calendar_not_identity_loss():
    source = {"status": "ok", "source_trust": "trusted", "source_integrity": "complete", "coverage_proven": True,
              "event_count": 0, "observed_window": {"start": "2026-10-01", "end": "2026-10-31"}}
    args = {"tournament": {"date": "2026-10-04"}, "source": source, "date_window_days": 0}
    assert source_supports_date_coverage(**args) == (True, [])
    assert source_supports_negative_absence(**args) == (False, ["no_other_events_in_source"])
    assert date_support(source, "2026-10-04")["state"] == "covered"
    source["coverage_proven"] = False
    assert source_supports_date_coverage(**args) == (False, ["source_coverage_not_proven"])
    assert date_support(source, "2026-10-04") == {"state": "not_covered", "reasons": ["source_coverage_not_proven"]}


def test_permissions_are_disclosed_in_json_and_text(tmp_path):
    result = _search(_seed(tmp_path), allow_cross_half=True)
    assert result["evaluation_permissions"] == {"allow_cross_half": True}
    text = "\n".join(render_slot_lines(result))
    assert "--allow-cross-half" in text and "applying requires the same permission" in text
    assert "same evaluation permissions" in result["apply_command"]


def test_cancelled_human_diagnostic_is_not_an_empty_search(tmp_path):
    root = _seed(tmp_path)
    _edit(root, schedule_update=lambda s: s["plan"]["tournaments"][0].update(cancelled=True))
    text = "\n".join(render_slot_lines(_search(root)))
    assert "Tournament ineligible for slot evaluation: cancelled" in text
    assert "No feasible slot in the configured enumeration" not in text


def test_human_reason_counts_count_slots_not_duplicate_findings(tmp_path):
    result = _search(_seed(tmp_path))
    slot = result["rejected_slots"][0]
    slot["reasons"] = [{"code": "same_code"}, {"code": "same_code"}]
    result["rejected_slots"] = [slot]
    text = "\n".join(render_slot_lines(result))
    assert "same_code: 1 slots" in text and "same_code: 2 slots" not in text


def test_truncated_empty_search_describes_only_evaluated_candidates(tmp_path, monkeypatch):
    root = _seed(tmp_path)
    monkeypatch.setattr(slot_search, "MAX_EVALUATED_SLOTS", 0)
    result = _search(root)
    remaining = result["enumeration"]["unevaluated_count"]
    assert remaining > 0
    assert f"No feasible slot among evaluated candidates; {remaining} combinations remain unevaluated" in result["empty_result_meaning"]
    assert "not exhaustive" in "\n".join(render_slot_lines(result))


def test_ranking_uses_full_date_distance_across_months():
    tournament = {"date": "2026-10-31", "start_time": "10:00"}
    def candidate(day):
        return {"date": day, "start_time": "10:00", "host_club": "Alfa", "arena": "A"}
    candidates = [candidate(day) for day in ("2026-10-01", "2026-11-07", "2026-11-01", "2026-10-30")]
    ranked = sorted(candidates, key=lambda c: slot_search._rank(c, tournament, "Alfa"))
    assert [c["date"] for c in ranked] == ["2026-10-30", "2026-11-01", "2026-11-07", "2026-10-01"]
    assert [abs((date.fromisoformat(c["date"]) - date(2026, 10, 31)).days) for c in ranked] == [1, 1, 7, 30]
