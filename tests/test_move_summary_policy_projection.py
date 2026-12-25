"""Focused regressions for the compact move summary's policy projections."""

import pytest

from tests.test_move_dry_run_summary import _argv, _compact, _reasons, _run, _tree
from tests.test_consequence_preview import SEASON, _write
from tournament_scheduler.application.canonical_season import placements
from tournament_scheduler.application.canonical_season.move_gates import MoveDiagnostics
from tournament_scheduler.application.canonical_season.move_summary import project_move_summary
from tournament_scheduler.application.canonical_season_service import CanonicalSeasonService
from tournament_scheduler.infrastructure.canonical_season_store import CanonicalSeasonStore, SeasonStateError
from tournament_scheduler.season.placement_exceptions import parse_specification


def test_blocking_membership_is_not_inferred_from_bucket_names():
    blocking = {"code": "one", "tournament_id": "t1", "message": "same text"}
    nonblocking = {"code": "two", "tournament_id": "t2", "message": "same text"}
    classification = {
        "acceptable": False,
        "blocking": [blocking],
        "introduced": [blocking],
        "improved": [nonblocking],
    }
    summary = project_move_summary(
        {"move_preview": {"verification_result": {"ok": False, "violation_classification": classification}}},
        MoveDiagnostics(changed=True), season="s", tournament_id="t1",
    )
    assert [(r["code"], r["kind"]) for r in _reasons(summary, "schedule_acceptable")] == [("one", "introduced")]
    assert [v["code"] for v in summary["violations"]["improved"]] == ["two"]


def test_hard_refusal_projection_does_not_parse_error_wording(tmp_path, capsys, monkeypatch):
    root = tmp_path / "season"
    _write(root)
    real_refuse = placements.refuse_on_verification

    def refuse(*args, **kwargs):
        result = real_refuse(*args, **kwargs)
        if result is not None:
            result["verdict"]["blockers"] = ["arbitrary legacy wording"]
        return result

    monkeypatch.setattr(placements, "refuse_on_verification", refuse)
    summary = _compact(capsys, root, SEASON, "u10-a", "--date", "2026-10-10")
    assert summary["verdict"]["blockers"] == ["schedule_acceptable"]
    assert len(_reasons(summary, "schedule_acceptable")) == 5


@pytest.mark.parametrize("named", [(), ("fixed_busy_placement",), ("host_confirmation_dependency",),
                                   ("fixed_busy_placement", "host_confirmation_dependency")])
def test_operational_reasons_match_apply_for_every_named_rule_set(tmp_path, monkeypatch, capsys, named):
    root = tmp_path / "season"
    _write(root)
    real_verify = placements.verify_canonical_candidate

    def verify(plan, *args, **kwargs):
        result = real_verify(plan, *args, **kwargs)
        if plan["tournaments"][0]["date"] == "2026-10-05":
            # Supply independent verification evidence for both operational
            # categories; the real shared evaluator and apply gate remain live.
            result["manual_external_conflict_placements"] = [{"tournament_id": "u10-a"}]
            result["movable_allocations_used"] = [{"tournament_id": "u10-a"}]
        return result

    monkeypatch.setattr(placements, "verify_canonical_candidate", verify)
    before = _tree(root)
    [needed] = _compact(capsys, root, SEASON, "u10-a", "--date", "2026-10-05")["required_placement_exceptions"]
    assert needed["rules"] == ["fixed_busy_placement", "host_confirmation_dependency"]
    scope = needed["exception"].replace(",".join(needed["rules"]), ",".join(named))
    why = ("--placement-exception-reason", "agreed", "--placement-exception-source", "phone")
    flags = ("--placement-exception", scope, *why) if named else ()
    summary = _compact(capsys, root, SEASON, "u10-a", "--date", "2026-10-05", *flags)
    expected = [rule for rule in needed["rules"] if rule not in named]
    reasons = _reasons(summary, "consequences_acceptable")
    assert [r["code"] for r in reasons] == expected
    assert summary["verdict"]["applicable"] is (not expected)
    assert _tree(root) == before
    service = CanonicalSeasonService(root=root)
    arguments = dict(season=SEASON, tournament_id="u10-a", date="2026-10-05",
                     placement_exceptions=[parse_specification(scope, reason="agreed", source="phone")] if named else None)
    if expected:
        with pytest.raises(SeasonStateError) as exc:
            service.move_tournament(**arguments)
        for reason in reasons:
            assert reason["message"] in str(exc.value)
        assert needed["exception"] in str(exc.value)
        assert _tree(root) == before
    else:
        service.move_tournament(**arguments)


@pytest.mark.parametrize("date,hard_failure", [("2026-10-05", False), ("2026-10-10", True)])
def test_locked_compact_move_explains_prerequisite_alongside_other_rules(tmp_path, capsys, date, hard_failure):
    root = tmp_path / "season"
    _write(root)
    service = CanonicalSeasonService(root=root)
    snapshot = service.load(SEASON)
    snapshot.decisions["decisions"]["u10-a"].update(status="approved", placement_locked=True)
    CanonicalSeasonStore(root).write(snapshot)
    before = _tree(root)
    summary = _compact(capsys, root, SEASON, "u10-a", "--date", date)
    assert summary["verdict"]["status"] == "blocked"
    assert "would_require_unapprove_first" in summary["verdict"]["blockers"]
    assert summary["verdict"]["checks"]["schedule_acceptable"] is (not hard_failure)
    assert bool(_reasons(summary, "schedule_acceptable")) is hard_failure
    text = _run(capsys, _argv(root, SEASON, "u10-a", "--dry-run", "--date", date))
    assert "unapprove" in text and "first" in text
    if hard_failure:
        assert "schedule_acceptable" in text
        for reason in _reasons(summary, "schedule_acceptable"):
            assert reason["message"] in text
    else:
        assert summary["verdict"]["blockers"] == ["would_require_unapprove_first"]
    assert _tree(root) == before
