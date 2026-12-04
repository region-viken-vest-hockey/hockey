"""``season move --dry-run`` prints a compact verdict summary; ``--verbose`` and apply stay as before."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from tests.test_consequence_preview import SEASON as CLUB_SEASON
from tests.test_consequence_preview import _write
from tests.test_season_maintenance import YEAR, _plan, _problem, _teams, _tournament, _write_season
from tests import test_single_operation_baseline_gate as gate
from tests.test_single_operation_baseline_gate import (
    SEASON,
    TOURNAMENT_A,
    TOURNAMENT_B,
    _accepted_static_debt,
    _pipeline_season,
    _static_debt,
)
from tournament_scheduler.application.canonical_season import placements
from tournament_scheduler.application.canonical_season.move_summary import project_move_summary
from tournament_scheduler.application.canonical_season.move_gates import MoveDiagnostics
from tournament_scheduler.application.canonical_season.store_facade import add_request_constraint
from tournament_scheduler.application.canonical_season_service import CanonicalSeasonService
from tournament_scheduler.cli.rvv_cli import main as cli_main
from tournament_scheduler.infrastructure.canonical_season_store import CanonicalSeasonStore, SeasonStateError
from tournament_scheduler.season.change_protections import PLACEMENT_FIELD
from tournament_scheduler.season.state import CHANGE_PROTECTIONS_KEY

# Reuse the baseline gate's hard-finding model fixture.
debt = gate.debt

COMPACT_KEYS = {
    "contract", "season", "tournament_id", "dry_run", "placement", "verdict", "reasons", "violations",
    "candidate_fingerprint",
}


def _tree(root: Path) -> dict[str, bytes]:
    """Every byte under the season root: schedule, decisions and any evidence files."""

    return {str(p.relative_to(root)): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}


def _argv(root: Path, season: str, tournament_id: str, *extra: str) -> list[str]:
    return ["season", "move", "--season", season, "--root", str(root), "--tournament-id", tournament_id, *extra]


def _run(capsys: pytest.CaptureFixture[str], argv: list[str], rc: int = 0) -> str:
    assert cli_main(argv) == rc
    return capsys.readouterr().out


def _compact(capsys, root: Path, season: str, tournament_id: str, *extra: str) -> dict[str, Any]:
    return json.loads(_run(capsys, _argv(root, season, tournament_id, "--dry-run", "--json", *extra)))


def _service_json(root: Path, season: str, **arguments: Any) -> str:
    """Legacy serialization: the service result exactly as the CLI printed it before this change."""

    result = CanonicalSeasonService(root=root).move_tournament(season=season, dry_run=True, **arguments)
    return json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True)


@pytest.fixture
def frozen_clock(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(placements, "_now_iso", lambda: "2026-09-22T00:00:00+00:00")


def _clubs_root(path: Path) -> Path:
    root = path / "season"
    _write(root)
    return root


def _reasons(summary: dict, gate: str) -> list[dict]:
    return [reason for reason in summary["reasons"] if reason["gate"] == gate]


# --- compact schema -------------------------------------------------------------------------


def test_applicable_move_compact_schema_and_placement(tmp_path: Path, capsys) -> None:
    root = tmp_path / "season"
    _write(root)
    before = _tree(root)

    summary = _compact(capsys, root, CLUB_SEASON, "u10-a", "--date", "2026-10-05")

    assert set(summary) == COMPACT_KEYS
    assert summary["contract"] == "canonical-move-dry-run/1"
    assert summary["verdict"]["status"] == "safe_to_apply"
    assert summary["verdict"]["applicable"] is True
    assert summary["verdict"]["blockers"] == []
    assert summary["reasons"] == []
    assert summary["placement"]["before"] == {
        "date": "2026-10-03", "arena": "Alfa Arena", "host_club": "Alfa", "start_time": "10:00",
    }
    assert summary["placement"]["after"] == {**summary["placement"]["before"], "date": "2026-10-05"}
    assert summary["violations"] == {
        "new": [], "worsened": [], "modified": [], "improved": [], "resolved": [],
        "unchanged": {"accepted": 0, "unaccepted": 0},
    }
    assert _tree(root) == before

    text = _run(capsys, _argv(root, CLUB_SEASON, "u10-a", "--dry-run", "--date", "2026-10-05"))
    assert "applicable" in text and "blocked" not in text
    assert "date=2026-10-03" in text and "date=2026-10-05" in text


def test_noop_move_reports_no_change_with_the_current_placement(tmp_path: Path, capsys) -> None:
    root = tmp_path / "season"
    _write(root)

    summary = _compact(capsys, root, CLUB_SEASON, "u10-a", "--date", "2026-10-03")

    assert summary["verdict"] == {
        "status": "no_change", "applicable": False, "blockers": [], "checks": {}, "not_evaluated": [],
    }
    assert summary["placement"]["before"] == summary["placement"]["after"]
    assert summary["placement"]["after"]["date"] == "2026-10-03"
    text = _run(capsys, _argv(root, CLUB_SEASON, "u10-a", "--dry-run", "--date", "2026-10-03"))
    assert "no change" in text


def test_multiple_hard_violations_are_all_represented(tmp_path: Path, capsys) -> None:
    root = tmp_path / "season"
    _write(root)

    # u10-b holds the same five teams on 2026-10-10: five distinct double-bookings.
    summary = _compact(capsys, root, CLUB_SEASON, "u10-a", "--date", "2026-10-10")

    assert summary["verdict"]["status"] == "blocked"
    assert summary["verdict"]["blockers"] == ["schedule_acceptable"]
    schedule = _reasons(summary, "schedule_acceptable")
    assert len(schedule) == 5
    assert {reason["kind"] for reason in schedule} == {"introduced"}
    assert len({reason["message"] for reason in schedule}) == 5
    assert [item["message"] for item in summary["violations"]["new"]] == [r["message"] for r in schedule]
    text = _run(capsys, _argv(root, CLUB_SEASON, "u10-a", "--dry-run", "--date", "2026-10-10"))
    for reason in schedule:
        assert reason["message"] in text


def test_identical_messages_are_not_collapsed() -> None:
    twin = {"code": "rule", "tournament_id": "t1", "message": "same words"}
    both = [twin, dict(twin, tournament_id="t2")]
    classification = {"acceptable": False, "introduced": both, "blocking": both}
    diagnostics = MoveDiagnostics(changed=True, old_placement={"date": "a"}, new_placement={"date": "b"})
    result = {"move_preview": {"verification_result": {"ok": False, "violation_classification": classification}}}

    summary = project_move_summary(result, diagnostics, season="s", tournament_id="t1")

    assert [r["tournament_ids"] for r in _reasons(summary, "schedule_acceptable")] == [["t1"], ["t2"]]
    assert len(summary["violations"]["new"]) == 2


# --- classification ---------------------------------------------------------------------------


def _floor_by_date(tournament: dict) -> list[dict]:
    if tournament["id"] != TOURNAMENT_A:
        return []
    shortfall = 30 if tournament["date"] == "2026-09-19" else 10
    return [{"code": "test_floor", "tournament_id": TOURNAMENT_A, "deviation": shortfall, "message": "floor shortfall"}]


def _resolved_by_move(tournament: dict) -> list[dict]:
    if tournament["id"] != TOURNAMENT_A or tournament["date"] != "2026-09-12":
        return []
    return [{"code": "test_resolved", "tournament_id": TOURNAMENT_A, "message": "goes away"}]


def _modified_by_move(tournament: dict) -> list[dict]:
    if tournament["id"] != TOURNAMENT_A:
        return []
    return [{"code": "test_modified", "tournament_id": TOURNAMENT_A, "date": tournament["date"], "message": "facts moved"}]


def _introduced_by_move(tournament: dict) -> list[dict]:
    if tournament["id"] != TOURNAMENT_A or tournament["date"] != "2026-09-19":
        return []
    return [{"code": "test_introduced", "tournament_id": TOURNAMENT_A, "message": "new hard rule"}]


def _accepted_plus_introduced(tournament: dict) -> list[dict]:
    return [*_accepted_static_debt(tournament), *_introduced_by_move(tournament)]


def _summary(tmp_path: Path, capsys) -> tuple[Path, dict]:
    root = _pipeline_season(tmp_path)
    return root, _compact(capsys, root, SEASON, TOURNAMENT_A, "--date", "2026-09-19")


def test_worsened_violation_keeps_its_identity_and_classification(tmp_path: Path, capsys, debt) -> None:
    debt(_floor_by_date)
    _root, summary = _summary(tmp_path, capsys)

    assert [item["code"] for item in summary["violations"]["worsened"]] == ["test_floor"]
    assert summary["violations"]["new"] == [] and summary["violations"]["modified"] == []
    (reason,) = _reasons(summary, "schedule_acceptable")
    assert (reason["kind"], reason["code"], reason["tournament_ids"]) == ("worsened", "test_floor", [TOURNAMENT_A])


def test_resolved_violation_is_reported_and_does_not_block(tmp_path: Path, capsys, debt) -> None:
    debt(_resolved_by_move)
    _root, summary = _summary(tmp_path, capsys)

    assert [item["code"] for item in summary["violations"]["resolved"]] == ["test_resolved"]
    assert summary["verdict"]["status"] == "safe_to_apply"
    assert summary["reasons"] == []


def test_materially_modified_is_not_reported_as_worsened(tmp_path: Path, capsys, debt) -> None:
    debt(_modified_by_move)
    _root, summary = _summary(tmp_path, capsys)

    assert [item["code"] for item in summary["violations"]["modified"]] == ["test_modified"]
    assert summary["violations"]["worsened"] == []
    (reason,) = _reasons(summary, "schedule_acceptable")
    assert reason["kind"] == "materially_modified"


def test_unchanged_unaccepted_debt_is_a_blocker_with_its_own_kind(tmp_path: Path, capsys, debt) -> None:
    debt(_static_debt)
    _root, summary = _summary(tmp_path, capsys)

    assert summary["verdict"]["status"] == "blocked"
    (reason,) = _reasons(summary, "schedule_acceptable")
    assert (reason["kind"], reason["tournament_ids"]) == ("unchanged_unaccepted", [TOURNAMENT_B])
    assert summary["violations"]["unchanged"] == {"accepted": 0, "unaccepted": 1}


def test_accepted_baseline_debt_is_not_a_blocker_next_to_a_new_hard_violation(tmp_path: Path, capsys, debt) -> None:
    debt(_accepted_plus_introduced)
    root, summary = _summary(tmp_path, capsys)

    assert summary["verdict"]["blockers"] == ["schedule_acceptable"]
    reasons = _reasons(summary, "schedule_acceptable")
    assert [(r["kind"], r["code"]) for r in reasons] == [("introduced", "test_introduced")]
    assert summary["violations"]["unchanged"]["accepted"] == 1
    assert [item["code"] for item in summary["violations"]["new"]] == ["test_introduced"]
    text = _run(capsys, _argv(root, SEASON, TOURNAMENT_A, "--dry-run", "--date", "2026-09-19"))
    assert "new hard rule" in text and "test_static_debt" not in text and "pre-existing debt" not in text


# --- every failing gate -----------------------------------------------------------------------


def _all_gates_failing_root(tmp_path: Path) -> Path:
    """Moving T1 to 2026-10-17 fails four gates at once.

    T3 already holds the same teams that day (hard double-booking), the host is
    busy then (new operational work), a protection pins T1 to its current date,
    and a request constraint makes Nordby 1 unavailable that day.
    """

    teams = _teams(["Nordby", "Sorby"])
    problem = _problem(teams)
    problem["club_calendar_status"] = {"Nordby": "known", "Sorby": "known"}
    problem["club_busy_intervals"] = {"Nordby": [{"date": "2026-10-17", "start": "07:00", "end": "14:00"}]}
    plan = _plan(
        [
            _tournament("T1", "2026-10-10", "Nordby", teams),
            _tournament("T2", "2026-11-14", "Sorby", teams),
            _tournament("T3", "2026-10-17", "Sorby", teams),
        ]
    )
    root = tmp_path / "season"
    _write_season(root, plan, problem)
    service = CanonicalSeasonService(root=root)
    snapshot = service.load(YEAR)
    snapshot.decisions[CHANGE_PROTECTIONS_KEY] = [
        {
            "id": "protect-t1-date",
            "kind": PLACEMENT_FIELD,
            "status": "active",
            "team": {"club": "", "label": "T1:date", "age_group": ""},
            "tournament_id": "T1",
            "field": "date",
            "value": "2026-10-10",
            "request_id": "earlier-request",
        }
    ]
    CanonicalSeasonStore(root).write(snapshot)
    add_request_constraint(
        season=YEAR,
        type="team_unavailable",
        request_id="nordby-away",
        teams=[{"club": "Nordby", "label": "Nordby 1", "age_group": "U10"}],
        date_from="2026-10-17",
        date_to="2026-10-17",
        root=root,
        actor="tester",
    )
    return root


GATES = ("schedule_acceptable", "consequences_acceptable", "change_protection_acceptable", "request_constraints_acceptable")


def test_one_candidate_fails_every_gate_and_each_reason_is_reported(tmp_path: Path, capsys) -> None:
    root = _all_gates_failing_root(tmp_path)
    before = _tree(root)

    summary = _compact(capsys, root, YEAR, "T1", "--date", "2026-10-17")

    assert summary["verdict"]["status"] == "blocked"
    assert summary["verdict"]["blockers"] == list(GATES)
    assert [name for name in GATES if summary["verdict"]["checks"][name] is False] == list(GATES)
    by_gate = {gate: _reasons(summary, gate) for gate in GATES}
    assert all(by_gate.values()), by_gate
    assert {r["kind"] for r in by_gate["schedule_acceptable"]} == {"introduced"}
    assert len(by_gate["schedule_acceptable"]) == 4
    assert all(r["tournament_ids"] == ["T1", "T3"] for r in by_gate["schedule_acceptable"])
    assert [(r["code"], r["tournament_ids"]) for r in by_gate["consequences_acceptable"]] == [("fixed_busy_placement", ["T1"])]
    assert [(r["code"], r["tournament_ids"]) for r in by_gate["change_protection_acceptable"]] == [
        ("change_protection_violation", ["T1"])
    ]
    assert [(r["code"], r["tournament_ids"]) for r in by_gate["request_constraints_acceptable"]] == [
        ("team_unavailable", ["T1"])
    ]

    text = _run(capsys, _argv(root, YEAR, "T1", "--dry-run", "--date", "2026-10-17"))
    assert "blocked" in text
    for gate_name in GATES:
        assert gate_name in text
    for reasons in by_gate.values():
        for reason in reasons:
            assert reason["message"] in text

    # The dry-run, however many gates it evaluated, left the season untouched.
    assert _tree(root) == before


def test_apply_refuses_on_the_first_gate_and_writes_nothing(tmp_path: Path) -> None:
    root = _all_gates_failing_root(tmp_path)
    before = _tree(root)
    service = CanonicalSeasonService(root=root)

    with pytest.raises(SeasonStateError) as excinfo:
        service.move_tournament(season=YEAR, tournament_id="T1", date="2026-10-17", actor="tester")

    assert str(excinfo.value).startswith("Refusing canonical mutation: candidate fails hard verification:")
    assert _tree(root) == before


def test_shared_gate_function_is_the_only_gate_evaluator() -> None:
    import inspect

    source = inspect.getsource(placements)
    for name in ("check_operational_acceptability(", "protection_violations(", "compare_request_constraint_violations(", "reconcile_plan_derived_state("):
        assert name not in source, f"placements must delegate {name} to move_gates"
    assert "evaluate_move_gates(" in source


# --- verbose / legacy contract ---------------------------------------------------------------


def test_verbose_applicable_move_is_the_legacy_payload(tmp_path: Path, capsys, frozen_clock) -> None:
    root = tmp_path / "season"
    _write(root)
    arguments = {"tournament_id": "u10-a", "date": "2026-10-05"}

    verbose = _run(capsys, _argv(root, CLUB_SEASON, "u10-a", "--dry-run", "--json", "--verbose", "--date", "2026-10-05"))

    assert verbose.rstrip("\n") == _service_json(root, CLUB_SEASON, **arguments)
    payload = json.loads(verbose)
    assert payload["dry_run"] is True and "plan" in payload and "verification_result" in payload["move_preview"]
    assert set(payload["move_preview"]) == {
        "tournament_id", "old_placement", "new_placement", "before_fingerprint", "after_fingerprint",
        "before_canonical_revision", "verification_result", "run_id", "existing_change_protection_violations",
        "change_protection_acceptable", "request_constraint_violations", "request_constraint_regressions",
        "request_constraint_unchanged_violations", "request_constraint_acceptable", "operational_acceptability",
        "protections_to_add", "request_id",
        # Public applicability verdict: an admitted dry-run preview is applicable.
        "applicable",
    }


def test_verbose_refused_move_keeps_the_legacy_envelope(tmp_path: Path, capsys, frozen_clock) -> None:
    root = _all_gates_failing_root(tmp_path)
    arguments = {"tournament_id": "T1", "date": "2026-10-17"}

    verbose = _run(capsys, _argv(root, YEAR, "T1", "--dry-run", "--json", "--verbose", "--date", "2026-10-17"))

    assert verbose.rstrip("\n") == _service_json(root, YEAR, **arguments)
    payload = json.loads(verbose)
    assert set(payload) == {
        "season", "dry_run", "current_revision", "candidate_revision", "candidate_fingerprint",
        "verification_result", "change_cost", "verdict", "move_preview",
    }
    assert set(payload["move_preview"]) == {"tournament_id", "verification_result"}
    (blocker,) = payload["verdict"]["blockers"]
    assert blocker.startswith("candidate fails hard verification: ")
    assert payload["verdict"]["checks"] == {}


def test_diagnostics_do_not_change_the_legacy_result(tmp_path: Path, frozen_clock) -> None:
    cases = (
        (_all_gates_failing_root(tmp_path / "refused"), YEAR, {"tournament_id": "T1", "date": "2026-10-17"}),
        (_clubs_root(tmp_path / "ok"), CLUB_SEASON, {"tournament_id": "u10-a", "date": "2026-10-05"}),
    )
    for root, season, arguments in cases:
        service = CanonicalSeasonService(root=root)
        plain = service.move_tournament(season=season, dry_run=True, **arguments)
        collected = placements.move_tournament(
            service, season=season, dry_run=True, diagnostics=MoveDiagnostics(), **arguments
        )
        assert json.dumps(plain, sort_keys=True) == json.dumps(collected, sort_keys=True)


# --- apply is unchanged ----------------------------------------------------------------------


def test_apply_success_output_and_persistence_are_unchanged(tmp_path: Path, capsys) -> None:
    root = tmp_path / "season"
    _write(root)

    text = _run(capsys, _argv(root, CLUB_SEASON, "u10-a", "--date", "2026-10-05", "--json"))

    applied = json.loads(text)
    assert "plan" in applied and "move_preview" not in applied
    assert applied["plan"]["tournaments"][0]["date"] == "2026-10-05"
    persisted = CanonicalSeasonService(root=root).load(CLUB_SEASON).schedule
    assert persisted["plan"]["tournaments"][0]["date"] == "2026-10-05"

    root2 = tmp_path / "season2"
    _write(root2)
    plain = _run(capsys, _argv(root2, CLUB_SEASON, "u10-a", "--date", "2026-10-05"))
    assert plain.strip() == "✓ Applied move of u10-a for 2026-2027"


def test_apply_refusal_raises_through_the_cli_and_writes_nothing(tmp_path: Path, capsys) -> None:
    root = tmp_path / "season"
    _write(root)
    before = _tree(root)

    rc = cli_main(_argv(root, CLUB_SEASON, "u10-a", "--date", "2026-10-10"))

    assert rc == 1
    out = capsys.readouterr().out
    assert "Refusing canonical mutation: candidate fails hard verification" in out
    assert _tree(root) == before
