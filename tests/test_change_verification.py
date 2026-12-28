"""``season verify-change``: what an applied change did, from evidence recorded at its commit."""

from __future__ import annotations

import json
from copy import deepcopy
from pathlib import Path
from typing import Any

import pytest

from tests.test_canonical_batch_maintenance import (
    _add_unavailable,
    _decisions_bytes,
    _promote,
    _schedule_bytes,
)
from tests.test_published_season_sealing import _current_revision, _seal_full
from tournament_scheduler.application.canonical_season import change_evidence
from tournament_scheduler.application.canonical_season.change_effects import finding_effects
from tournament_scheduler.application.canonical_season.change_evidence import EVIDENCE_KEY, EVIDENCE_SCHEMA
from tournament_scheduler.application.canonical_season.change_selection import RecordedChange
from tournament_scheduler.application.canonical_season.change_verification import (
    NOT_CHECKABLE,
    NOT_VERIFIED,
    REGRESSED,
    VERIFICATION_CONTRACT,
    VERIFIED,
    verify_applied_change,
)
from tournament_scheduler.application.canonical_season_service import CanonicalSeasonService
from tournament_scheduler.application.ports.store_config import LocalStoreConfig
from tournament_scheduler.cli.rvv_cli import main as cli_main
from tournament_scheduler.infrastructure.store_factory import make_local_store_adapter
from tournament_scheduler.season.findings_comparison import classify_findings_change
from tournament_scheduler.season.state import compute_canonical_state_revision

SEASON = "2026-2027"
A, B, C = "u10-a-20260912", "u10-b-20260920", "u10-c-20261018"


@pytest.fixture
def root(tmp_path: Path) -> Path:
    return _promote(tmp_path)[1]


def _service(root: Path) -> CanonicalSeasonService:
    return CanonicalSeasonService(root=root)


def _move(root: Path, tournament_id: str, request_id: str, **placement: Any) -> None:
    _service(root).move_tournament(
        season=SEASON, tournament_id=tournament_id, request_id=request_id, actor="tester", **placement
    )


def _verify(root: Path, request_id: str | None = None, **options: Any) -> dict[str, Any]:
    return verify_applied_change(_service(root), season=SEASON, request_id=request_id, **options)


def _constraint_id(root: Path, request_id: str) -> str:
    report = _service(root).request_constraint_report(SEASON)
    return next(item["id"] for item in report["constraints"] if item["request_id"] == request_id)


def _history(root: Path) -> list[dict[str, Any]]:
    return _service(root).load(SEASON).decisions["history"]


def _rewrite_history(root: Path, change) -> None:
    service = _service(root)
    snapshot = service.load(SEASON)
    decisions = deepcopy(snapshot.decisions)
    decisions["history"] = [change(dict(event)) for event in decisions["history"]]
    service.store.write(snapshot.with_decisions(decisions))


def _without_evidence(event: dict[str, Any]) -> dict[str, Any]:
    event.pop(EVIDENCE_KEY, None)
    return event


def _ids(report: dict[str, Any], bucket: str) -> list[str]:
    return [row["finding_id"] for row in report["findings"]["buckets"][bucket]]


def test_a_change_that_resolves_its_request_is_verified(root: Path) -> None:
    _add_unavailable(root, "away", "2026-09-12")
    target = _constraint_id(root, "away")
    _move(root, A, "fix-away", date="2026-10-03")

    report = _verify(root, "fix-away", finding_ids=[target])

    assert (report["status"], report["exit_code"], report["reasons"]) == (VERIFIED, 0, [])
    assert _ids(report, "resolved") == [target]
    assert report["findings"]["open_after"] == report["findings"]["open_before"] - 1
    assert report["intended_findings"][0]["status"] == "resolved"
    assert "K1" in report["intended_findings"][0]["message"]
    assert report["in_effect"] is True
    assert report["season_verification"]["ok"] is True
    assert report["warnings"] == []


def test_a_change_that_misses_its_target_is_not_verified(root: Path) -> None:
    _add_unavailable(root, "away", "2026-09-12")
    target = _constraint_id(root, "away")
    _move(root, C, "wrong-one", start_time="15:00")

    report = _verify(root, "wrong-one", finding_ids=[target])

    assert (report["status"], report["exit_code"]) == (NOT_VERIFIED, 1)
    assert report["intended_findings"][0]["status"] == "unchanged"
    assert [reason["code"] for reason in report["reasons"]] == ["intended_finding_not_resolved"]
    assert report["findings"]["counts"]["unchanged"] >= 1
    assert _verify(root, "wrong-one")["status"] == VERIFIED


def test_a_target_that_was_never_open_is_not_reported_as_resolved(root: Path) -> None:
    _move(root, C, "later-start", start_time="15:00")

    report = _verify(root, "later-start", finding_ids=["no-such-finding"])

    assert (report["status"], report["exit_code"]) == (NOT_CHECKABLE, 2)
    assert report["intended_findings"][0]["status"] == "not_open_before"


def test_a_change_that_leaves_a_new_finding_is_regressed(root: Path) -> None:
    _service(root).batch_maintenance(
        season=SEASON,
        operations=[{"op": "cancel", "tournament_id": C, "reason": "lost ice"}],
        scope=[C],
        request_id="cancel-c",
        accept_regressions=[
            f"{team}={code}"
            for team in ("C1", "C2", "D1", "D2")
            for code in ("participation_count_changed", "temporal_coverage_materially_worse")
        ],
        accept_regression_reason="host lost the ice",
        actor="tester",
    )

    report = _verify(root, "cancel-c")

    assert (report["status"], report["exit_code"]) == (REGRESSED, 1)
    assert "hosting_balance:U10:C" in _ids(report, "introduced")
    teams = {row["team"]: row for row in report["affected_teams"]}
    assert teams["C1"]["planned"]["delta"]["season"] == -1
    assert teams["C1"]["accepted_regressions"] == [
        "participation_count_changed",
        "temporal_coverage_materially_worse",
    ]


def test_effects_are_attributed_to_each_change_in_a_sequence(root: Path) -> None:
    _add_unavailable(root, "away", "2026-09-12")
    target = _constraint_id(root, "away")
    start = _current_revision(root)
    _move(root, A, "first", date="2026-10-03")
    _move(root, C, "second", start_time="15:00")

    first, second = _verify(root, "first", finding_ids=[target]), _verify(root, "second")
    assert (first["status"], second["status"]) == (VERIFIED, VERIFIED)
    assert _ids(first, "resolved") == [target] and _ids(second, "resolved") == []
    assert [item["request_id"] for item in first["later_changes"]] == ["second"]
    assert [item["code"] for item in first["warnings"]] == ["later_commits"]

    both = _verify(root, since_revision=start, finding_ids=[target])
    assert [item["request_id"] for item in both["changes"]] == ["first", "second"]
    assert both["status"] == VERIFIED and _ids(both, "resolved") == [target]


def test_a_finding_from_a_later_commit_is_not_blamed_on_the_change(root: Path) -> None:
    _add_unavailable(root, "away", "2026-09-12")
    target = _constraint_id(root, "away")
    _move(root, A, "first", date="2026-10-03")
    # The same club is now also away on the new date, recorded after the change.
    _add_unavailable(root, "away-again", "2026-10-03")

    report = _verify(root, "first", finding_ids=[target])
    assert report["status"] == VERIFIED
    assert _ids(report, "introduced") == []
    assert report["findings"]["open_now"] == report["findings"]["open_after"] + 1


def test_a_change_undone_later_is_not_in_effect(root: Path) -> None:
    _move(root, A, "first", date="2026-10-03")
    _add_unavailable(root, "away", "2026-10-03")
    target = _constraint_id(root, "away")
    _service(root).release_change_protections(season=SEASON, request_id="first", actor="tester")
    _move(root, A, "second", date="2026-10-04")

    first, second = _verify(root, "first"), _verify(root, "second", finding_ids=[target])

    assert first["status"] == NOT_VERIFIED
    assert first["superseded_tournament_ids"] == [A]
    assert [reason["code"] for reason in first["reasons"]] == ["not_in_effect"]
    assert second["status"] == VERIFIED


@pytest.mark.parametrize(
    "operation",
    [
        lambda service: service.swap_participants(
            season=SEASON, tournament_a_id=A, team_a_label="Y1", tournament_b_id=B, team_b_label="W1",
            request_id="op", accept_regression_reason="reviewed",
        ),
        lambda service: service.replace_participant(
            season=SEASON, tournament_id=A, remove_team_label="X1", add_team_label="D2", request_id="op",
            note="X asked to leave",
        ),
        lambda service: service.batch_maintenance(
            season=SEASON, scope=[A, C], request_id="op",
            operations=[
                {"op": "move", "tournament_id": A, "date": "2026-10-03"},
                {"op": "move", "tournament_id": C, "start_time": "15:00"},
            ],
        ),
    ],
    ids=["swap", "replace", "batch"],
)
def test_every_kind_of_change_is_checkable(root: Path, operation) -> None:
    operation(_service(root))
    report = _verify(root, "op")
    assert report["status"] in (VERIFIED, REGRESSED), report["reasons"]
    assert report["in_effect"] is True and report["changes"][0]["checkable"] is True


def test_a_repair_is_checked_against_the_finding_it_was_chosen_for(tmp_path: Path) -> None:
    from tests.test_repair_option_preview import _season_with_unplaced_obligation
    from tournament_scheduler.repair.apply import apply_repair

    repaired = tmp_path / "season"
    options = _season_with_unplaced_obligation(repaired)
    revision = _current_revision(repaired)
    finding = options["finding"]["finding_id"]
    applied = apply_repair(
        SEASON, options["options"][0]["option_id"], revision, root=str(repaired), finding_id=finding, actor="tester"
    )
    assert applied["ok"], applied

    report = _verify(repaired, since_revision=revision)
    assert report["changes"][0]["event"] == "repair_option_applied"
    assert report["intended_findings"][0] == {
        "finding_id": finding, "status": "resolved", "message": report["intended_findings"][0]["message"],
    }


def test_unknown_and_non_schedule_requests_are_not_checkable(root: Path) -> None:
    _add_unavailable(root, "only-a-constraint", "2026-12-05")

    unknown, recorded = _verify(root, "nope"), _verify(root, "only-a-constraint")
    assert (unknown["status"], unknown["reasons"][0]["code"]) == (NOT_CHECKABLE, "unknown_request_id")
    assert (recorded["status"], recorded["reasons"][0]["code"]) == (NOT_CHECKABLE, "no_schedule_change")
    revision = _current_revision(root)
    assert _verify(root, since_revision=revision)["reasons"][0]["code"] == "no_change_since_revision"
    assert _verify(root, since_revision="f" * 64)["reasons"][0]["code"] == "unknown_revision"


def test_a_change_from_before_evidence_was_recorded_is_not_guessed(root: Path) -> None:
    _add_unavailable(root, "away", "2026-09-12")
    target = _constraint_id(root, "away")
    _move(root, A, "legacy", date="2026-10-03")
    _rewrite_history(root, _without_evidence)

    report = _verify(root, "legacy", finding_ids=[target])

    assert (report["status"], report["exit_code"]) == (NOT_CHECKABLE, 2)
    assert report["reasons"][0]["code"] == "no_change_evidence"
    assert report["findings"] is None and report["intended_findings"] == []
    assert report["changes"][0]["tournament_ids"] == [A]
    assert report["season_verification"]["ok"] is True


def test_failure_to_produce_evidence_does_not_block_the_commit(root: Path, monkeypatch) -> None:
    def fail(*_args, **_kwargs):
        raise KeyError("verification context")

    monkeypatch.setattr(change_evidence, "build_change_evidence", fail)
    _move(root, C, "applied", start_time="15:00")
    monkeypatch.undo()

    report = _verify(root, "applied")
    assert report["status"] == NOT_CHECKABLE
    assert "verification context" in report["reasons"][0]["message"]


def test_a_dry_run_records_nothing(root: Path) -> None:
    before = _schedule_bytes(root), _decisions_bytes(root)
    _service(root).move_tournament(season=SEASON, tournament_id=C, start_time="15:00", request_id="dry", dry_run=True)
    assert (_schedule_bytes(root), _decisions_bytes(root)) == before


def test_evidence_changes_neither_the_revision_nor_the_published_reconciliation(root: Path) -> None:
    _seal_full(root, publication_id="p1", canonical_revision=_current_revision(root), run_id="run-1")
    _move(root, C, "after-publication", start_time="15:00")
    snapshot = _service(root).load(SEASON)
    with_evidence = _service(root).season_lifecycle_report(season=SEASON)
    assert with_evidence["reconciliation"]["ok"] is True
    assert _verify(root, "after-publication")["season_verification"]["published_baseline_reconciles"] is True

    _rewrite_history(root, _without_evidence)
    stripped = _service(root).load(SEASON)
    assert _service(root).season_lifecycle_report(season=SEASON) == with_evidence
    for state in (snapshot, stripped):
        assert compute_canonical_state_revision(state.schedule, state.decisions) == with_evidence["canonical_state_revision"]


def test_evidence_stays_compact(root: Path) -> None:
    _move(root, C, "small", start_time="15:00")
    evidence = _history(root)[-1][EVIDENCE_KEY]
    assert evidence["schema"] == EVIDENCE_SCHEMA
    assert evidence["teams"] == [] and list(evidence["tournaments"]) == [C]
    assert len(json.dumps(evidence, indent=2)) < 1000


def test_the_git_free_store_records_and_verifies_a_change(root: Path, tmp_path: Path) -> None:
    store = make_local_store_adapter(LocalStoreConfig(data_root=str(tmp_path / "local")))
    store.write(_service(root).load(SEASON), require_absent=True)
    service = CanonicalSeasonService(store)
    service.move_tournament(season=SEASON, tournament_id=C, start_time="15:00", request_id="local", actor="tester")
    assert verify_applied_change(service, season=SEASON, request_id="local")["status"] == VERIFIED


def _deviation(finding_id: str, deviation: int, **extra: Any) -> dict[str, Any]:
    return {
        "finding_id": finding_id,
        "code": "participation_deviation",
        "category": "participation",
        "severity": "strong_goal",
        "deviation": deviation,
        **extra,
    }


def test_findings_are_classified_by_their_existing_owners() -> None:
    hard = {"code": "team_double_booked", "category": "hard_violation", "severity": "hard", "tournament_id": "t1"}
    shape = {"code": "input_constrained_shape", "category": "roster_shape", "severity": "strong_goal"}
    before = [
        _deviation("same", -1), _deviation("worse", -1), _deviation("better", -3), _deviation("gone", 1),
        {**shape, "finding_id": "input_constrained_shape:U8:2", "age_group": "U8"},
    ]
    after = [
        _deviation("same", -1), _deviation("worse", -2), _deviation("better", -2), _deviation("new", 1),
        {**hard, "finding_id": "team_double_booked:t1"},
        # Same constrained age group, renumbered because another one disappeared.
        {**shape, "finding_id": "input_constrained_shape:U8:1", "age_group": "U8"},
    ]
    assert classify_findings_change(before, after, {}, {}, {}) == {
        "worse": "worsened",
        "better": "improved",
        "gone": "resolved",
        "new": "introduced",
        "team_double_booked:t1": "introduced",
    }


def test_sequence_reports_the_net_effect_on_a_finding() -> None:
    def change(index: int, **buckets: Any) -> RecordedChange:
        findings = {"open": [2, 2], "unchanged": 0, "digest": "", **buckets}
        evidence = {"schema": EVIDENCE_SCHEMA, "findings": findings}
        return RecordedChange(index, {"event": "move", EVIDENCE_KEY: evidence}, "")

    changes = [
        change(0, introduced=[{"id": "brief", "after": 1.0}], worsened=[{"id": "worse", "before": 1.0, "after": 2.0}]),
        change(1, resolved=[{"id": "brief", "before": 1.0}], worsened=[{"id": "worse", "before": 2.0, "after": 3.0}]),
    ]
    rows = {"worse": {"score": 3.0, "actionable": True, "message": "", "team": None}}
    effects = finding_effects(changes, rows, {})
    assert effects["counts"] == {
        "resolved": 0, "introduced": 0, "worsened": 1, "materially_modified": 0, "improved": 0, "unchanged": None,
    }
    row = effects["buckets"]["worsened"][0]
    assert (row["before"], row["after"], row["still_stands"]) == (1.0, 3.0, True)


def test_cli_prints_one_versioned_document_and_never_writes(root: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _add_unavailable(root, "away", "2026-09-12")
    target = _constraint_id(root, "away")
    _move(root, A, "fix-away", date="2026-10-03")
    before = _schedule_bytes(root), _decisions_bytes(root)
    command = ["season", "verify-change", "--season", SEASON, "--root", str(root)]
    capsys.readouterr()

    keys = set()
    for arguments, expected in (
        (["--request-id", "fix-away", "--finding", target], 0),
        (["--request-id", "fix-away", "--finding", "x"], 2),
        (["--request-id", "nope"], 2),
    ):
        assert cli_main([*command, *arguments, "--json"]) == expected
        report = json.loads(capsys.readouterr().out)
        assert report["contract"] == VERIFICATION_CONTRACT
        assert report["exit_code"] == expected
        assert report["writes_canonical_state"] is False
        keys.add(frozenset(report))
        assert cli_main([*command, *arguments]) == expected
        assert f"Verdict: {report['status']} - " in capsys.readouterr().out
    assert len(keys) == 1, "every outcome carries the same keys"
    assert (_schedule_bytes(root), _decisions_bytes(root)) == before

    missing = [*command[:-1], str(root / "absent"), "--request-id", "x", "--json"]
    assert cli_main(missing) == 2
    assert json.loads(capsys.readouterr().out)["reasons"][0]["code"] == "verification_failed_to_run"

