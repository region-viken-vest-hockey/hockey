"""Repair search and apply never change a tournament that has been played."""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import pytest

from tests.test_cpsat_maintenance import U11, _scenario
from tests.test_season_maintenance import YEAR, _write_season
from tournament_scheduler.application.canonical_season.consequence_preview import (
    STATUS_BLOCKED,
    preview_canonical_operation,
)
from tournament_scheduler.application.canonical_season.store_facade import load_schedule
from tournament_scheduler.application.canonical_season_service import CanonicalSeasonService
from tournament_scheduler.planning.contract import verify_candidate
from tournament_scheduler.season.completed_tournaments import protect_completed_tournaments
from tournament_scheduler.season.baseline_overlay import build_canonical_baseline
from tournament_scheduler.season.maintenance import apply_repair, repair_options
from tournament_scheduler.stage3.maintenance_problem import build_participant_maintenance_problem

# t0 and t1 are over, t2 to t4 are still ahead.
AS_OF = "2025-10-20"
FINDING = "participation_deviation:E:E 1:U11:before_christmas"


def _protected(as_of: str | None = AS_OF) -> tuple[dict[str, Any], dict[str, Any]]:
    plan, problem = _scenario()
    problem["canonical_baseline"] = build_canonical_baseline({"plan": plan}, {})
    return plan, protect_completed_tournaments(problem, plan, as_of)


def _codes(plan: dict[str, Any], problem: dict[str, Any]) -> set[str]:
    return {violation["code"] for violation in verify_candidate(plan, problem)["violations"]}


def test_played_tournaments_are_fixed_and_the_day_itself_is_not() -> None:
    plan, problem = _protected("2025-11-01")
    maintenance = build_participant_maintenance_problem(plan, problem, age_groups=[U11])
    assert maintenance.fixed_reasons == {"t0": "already_played", "t1": "already_played"}
    assert maintenance.mutable_tournament_ids == ("t2", "t3", "t4")


def test_projection_does_not_change_its_input_and_none_protects_nothing() -> None:
    plan, problem = _scenario()
    before = copy.deepcopy(problem)
    protect_completed_tournaments(problem, plan, AS_OF)
    assert problem == before
    assert protect_completed_tournaments(problem, plan, None) == before


def test_unusable_reference_day_is_an_error() -> None:
    plan, problem = _scenario()
    with pytest.raises(ValueError, match="reference day"):
        protect_completed_tournaments(problem, plan, "2025-13-40")


def test_changing_a_played_tournament_is_a_hard_violation_for_every_provider() -> None:
    plan, problem = _protected()
    assert _codes(plan, problem) == set()

    restaffed = copy.deepcopy(plan)
    restaffed["tournaments"][0]["teams"][3] = {"club": "E", "label": "E 1", "age_group": U11}
    assert "canonical_participants_locked" in _codes(restaffed, problem)

    moved = copy.deepcopy(plan)
    moved["tournaments"][0]["start_time"] = "12:00"
    assert "canonical_placement_locked" in _codes(moved, problem)


def test_no_tournament_is_added_or_moved_to_a_day_that_has_passed() -> None:
    plan, problem = _protected()
    moved = copy.deepcopy(plan)
    moved["tournaments"][4]["date"] = "2025-09-20"
    assert _codes(moved, problem) == {"completed_date_used"}

    added = copy.deepcopy(plan)
    added["tournaments"].append({**copy.deepcopy(plan["tournaments"][4]), "id": "t9", "date": "2025-09-20"})
    assert "completed_date_used" in _codes(added, problem)


def test_a_participants_only_lock_does_not_let_a_tournament_move_to_a_passed_day() -> None:
    plan, problem = _scenario()
    decisions = {"decisions": {"t4": {"participants_locked": True}}}
    problem["canonical_baseline"] = build_canonical_baseline({"plan": plan}, decisions)
    problem = protect_completed_tournaments(problem, plan, AS_OF)
    assert _codes(plan, problem) == set()

    moved = copy.deepcopy(plan)
    moved["tournaments"][4]["date"] = "2025-09-20"
    assert _codes(moved, problem) == {"completed_date_used"}


def test_previewed_repair_is_applied_exactly_and_leaves_played_tournaments_alone(tmp_path: Path) -> None:
    pytest.importorskip("ortools", reason="OR-Tools is the optional cpsat extra")
    plan, problem = _scenario(ice_time_minutes={U11: 120})
    root = tmp_path / "season"
    revision = _write_season(root, plan, problem)

    report = repair_options(YEAR, FINDING, root=root, allow_search=True, as_of=AS_OF)
    assert report["as_of"] == AS_OF
    option = report["options"][0]
    assert set(option["arguments"]["patched_tournament_ids"]) <= {"t2", "t3", "t4"}

    applied = apply_repair(YEAR, option["option_id"], revision, root=root, finding_id=FINDING, as_of=AS_OF)

    assert applied["ok"] is True, applied
    rosters = {t["id"]: t["teams"] for t in load_schedule(YEAR, root=root)["plan"]["tournaments"]}
    for tournament in plan["tournaments"][:2]:
        assert rosters[tournament["id"]] == tournament["teams"]


def test_repair_that_undoes_an_accepted_change_is_refused_before_it_is_offered(tmp_path: Path) -> None:
    pytest.importorskip("ortools", reason="OR-Tools is the optional cpsat extra")
    plan, problem = _scenario(ice_time_minutes={U11: 120})
    root = tmp_path / "season"
    _write_season(root, plan, problem)
    offered = repair_options(YEAR, FINDING, root=root, allow_search=True, as_of=AS_OF)
    assert offered["options"][0]["change_protection_acceptable"] is True
    assert offered["escalation"]["needed"] is False

    decisions_path = root / YEAR / "decisions.json"
    decisions = json.loads(decisions_path.read_text(encoding="utf-8"))
    decisions["change_protections"] = [
        {
            "id": f"change:{tournament['id']}:{team['label']}",
            "kind": "must_participate",
            "status": "active",
            "team": {key: team[key] for key in ("club", "label", "age_group")},
            "tournament_id": tournament["id"],
            "request_id": "request-1",
        }
        for tournament in plan["tournaments"]
        for team in tournament["teams"]
    ]
    decisions_path.write_text(json.dumps(decisions), encoding="utf-8")

    report = repair_options(YEAR, FINDING, root=root, allow_search=True, as_of=AS_OF)
    option = report["options"][0]
    assert option["change_protection_violations"]
    assert option["change_protection_acceptable"] is False
    assert option["non_dominated"] is False
    assert report["pareto"]["change_protection_rejected_option_ids"] == [option["option_id"]]
    assert report["escalation"]["needed"] is True

    for dry_run in (True, False):
        result = apply_repair(
            YEAR,
            option["option_id"],
            report["revision"],
            root=root,
            finding_id=FINDING,
            as_of=AS_OF,
            dry_run=dry_run,
        )
        assert result["ok"] is False
        assert result["reason"] == "change_protection_violation"
        assert result["change_protection_violations"]

    preview = preview_canonical_operation(
        CanonicalSeasonService(root=root),
        operation="repair",
        as_of=AS_OF,
        season=YEAR,
        expected_revision=report["revision"],
        option_id=option["option_id"],
        finding_id=FINDING,
    )
    assert preview["verdict"]["status"] == STATUS_BLOCKED
    assert "change_protection_violation" in preview["verdict"]["blockers"]
    assert load_schedule(YEAR, root=root)["plan"] == plan
