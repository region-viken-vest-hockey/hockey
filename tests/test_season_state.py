from __future__ import annotations

import json
from pathlib import Path

from tournament_scheduler.pipeline.state import PipelineState, StageName, StageStatus
from tournament_scheduler.testing.reviewed_export import (
    build_problem_from_candidate,
    write_reviewed_stage4_export,
)
import pytest

from tournament_scheduler.application.canonical_season.store_facade import (
    SeasonStateError,
    approve_tournament,
    canonical_state_revision,
    change_protection_report,
    load_decisions,
    load_schedule,
    move_tournament,
    replace_participant,
    rename_teams,
    swap_participants,
    normalize_placements,
    planning_checkpoint_from_schedule,
    promote_from_stage3,
    release_change_protections,
)


def _candidate() -> dict:
    teams = [
        {"club": "A", "label": "A1", "age_group": "U10"},
        {"club": "B", "label": "B1", "age_group": "U10"},
        {"club": "C", "label": "C1", "age_group": "U10"},
        {"club": "D", "label": "D1", "age_group": "U10"},
    ]
    return {
        "schema_version": 1,
        "start_date": "2026-09-01",
        "end_date": "2027-04-30",
        "tournaments": [
            {
                "id": "u10-a-20260912",
                "date": "2026-09-12",
                "arena": "Arena A",
                "age_group": "U10",
                "host_club": "A",
                "teams": teams,
                "games": [
                    {"home": "A1", "away": "B1", "parallel_slot": 0, "round_number": 1},
                    {"home": "C1", "away": "D1", "parallel_slot": 1, "round_number": 1},
                    {"home": "A1", "away": "C1", "parallel_slot": 0, "round_number": 2},
                    {"home": "B1", "away": "D1", "parallel_slot": 1, "round_number": 2},
                    {"home": "A1", "away": "D1", "parallel_slot": 0, "round_number": 3},
                    {"home": "B1", "away": "C1", "parallel_slot": 1, "round_number": 3},
                ],
                "start_time": "10:00",
            }
        ],
    }


def _stage_plan(state, candidate: dict | None = None) -> None:
    state.write_stage(StageName.PLANNING, {"plan": candidate or _candidate()}, status=StageStatus.DONE)
    write_reviewed_stage4_export(state)


def _two_tournament_candidate() -> dict:
    candidate = _candidate()
    second = dict(candidate["tournaments"][0])
    second.update(
        {
            "id": "u10-b-20260920",
            "date": "2026-09-20",
            "arena": "Arena B",
            "host_club": "B",
            "start_time": "12:00",
        }
    )
    candidate["tournaments"] = [candidate["tournaments"][0], second]
    return candidate


def test_promote_writes_separate_deterministic_schedule_and_decisions(tmp_path: Path) -> None:
    work_dir = tmp_path / ".pipeline"
    root = tmp_path / "season"
    state = PipelineState(work_dir)
    _stage_plan(state)

    schedule, decisions = promote_from_stage3(work_dir=work_dir, root=root, actor="tester")

    assert schedule["season"] == "2026-2027"
    assert schedule["plan"]["tournaments"][0]["id"] == "u10-a-20260912"
    assert decisions["decisions"]["u10-a-20260912"]["status"] == "pending_review"
    assert "decisions" not in schedule
    assert "plan" not in decisions

    first_schedule_bytes = (root / "2026-2027" / "schedule.json").read_bytes()
    first_decision_bytes = (root / "2026-2027" / "decisions.json").read_bytes()

    promote_from_stage3(work_dir=work_dir, root=root, actor="tester", force=True)

    second_schedule = json.loads((root / "2026-2027" / "schedule.json").read_text(encoding="utf-8"))
    assert second_schedule["fingerprint"] == schedule["fingerprint"]
    assert json.loads(first_schedule_bytes.decode("utf-8"))["plan"] == second_schedule["plan"]
    assert json.loads(first_decision_bytes.decode("utf-8"))["decisions"] == load_decisions("2026-2027", root=root)["decisions"]


def test_approval_updates_only_decisions_file(tmp_path: Path) -> None:
    work_dir = tmp_path / ".pipeline"
    root = tmp_path / "season"
    state = PipelineState(work_dir)
    _stage_plan(state)
    promote_from_stage3(work_dir=work_dir, root=root, actor="tester")
    schedule_file = root / "2026-2027" / "schedule.json"
    before_schedule = schedule_file.read_bytes()

    approve_tournament(
        season="2026-2027",
        tournament_id="u10-a-20260912",
        root=root,
        actor="ice-booker",
        note="ice booked",
        participants_locked=True,
    )

    assert schedule_file.read_bytes() == before_schedule
    decisions = load_decisions("2026-2027", root=root)
    record = decisions["decisions"]["u10-a-20260912"]
    assert record["status"] == "approved"
    assert record["placement_locked"] is True
    assert record["participants_locked"] is True
    assert record["approved_by"] == "ice-booker"
    assert record["note"] == "ice booked"
    assert load_schedule("2026-2027", root=root)["plan"]["tournaments"][0]["date"] == "2026-09-12"


def test_approval_advances_canonical_revision_without_touching_schedule(tmp_path: Path) -> None:
    """A decision-only approval is still an effective-state change."""
    work_dir = tmp_path / ".pipeline"
    root = tmp_path / "season"
    state = PipelineState(work_dir)
    _stage_plan(state)
    schedule, decisions = promote_from_stage3(work_dir=work_dir, root=root, actor="tester")
    before_revision = canonical_state_revision(schedule, decisions)
    schedule_file = root / "2026-2027" / "schedule.json"
    before_schedule = schedule_file.read_bytes()

    approve_tournament(
        season="2026-2027",
        tournament_id="u10-a-20260912",
        root=root,
        actor="ice-booker",
        note="ice booked",
    )

    updated_schedule = load_schedule("2026-2027", root=root)
    updated_decisions = load_decisions("2026-2027", root=root)
    after_revision = canonical_state_revision(updated_schedule, updated_decisions)
    assert after_revision != before_revision
    assert updated_decisions["canonical_state_revision"] == after_revision
    assert schedule_file.read_bytes() == before_schedule


def test_move_mutates_schedule_when_unlocked_and_rejects_locked_moves(tmp_path: Path) -> None:
    work_dir = tmp_path / ".pipeline"
    root = tmp_path / "season"
    state = PipelineState(work_dir)
    _stage_plan(state, _two_tournament_candidate())
    promote_from_stage3(work_dir=work_dir, root=root, actor="tester")

    moved = move_tournament(
        season="2026-2027",
        tournament_id="u10-a-20260912",
        root=root,
        date="2026-09-13",
        arena="Arena B",
        start_time="11:00",
        actor="mover",
        note="requested slot",
    )
    tournament = moved["plan"]["tournaments"][0]
    assert tournament["id"] == "u10-a-20260912"
    assert tournament["date"] == "2026-09-13"
    assert tournament["arena"] == "Arena B"
    assert tournament["start_time"] == "11:00"
    decisions = load_decisions("2026-2027", root=root)
    move_events = [event for event in decisions.get("history", []) if event.get("event") == "move"]
    assert len(move_events) == 1
    assert move_events[0]["actor"] == "mover"
    assert move_events[0]["note"] == "requested slot"
    assert move_events[0]["details"]["old_placement"]["date"] == "2026-09-12"
    assert move_events[0]["details"]["new_placement"]["date"] == "2026-09-13"

    approve_tournament(season="2026-2027", tournament_id="u10-a-20260912", root=root, actor="booker")
    before = (root / "2026-2027" / "schedule.json").read_bytes()
    before_decisions = (root / "2026-2027" / "decisions.json").read_bytes()
    with pytest.raises(SeasonStateError):
        move_tournament(season="2026-2027", tournament_id="u10-a-20260912", root=root, date="2026-09-14")
    assert (root / "2026-2027" / "schedule.json").read_bytes() == before
    assert (root / "2026-2027" / "decisions.json").read_bytes() == before_decisions


def test_move_clears_stale_movable_host_confirmation(tmp_path: Path) -> None:
    """issue #373: a placement that required the host to move a movable event
    must not keep claiming that confirmation after it is moved elsewhere."""
    work_dir = tmp_path / ".pipeline"
    root = tmp_path / "season"
    state = PipelineState(work_dir)
    candidate = _candidate()
    candidate["tournaments"][0]["requires_host_confirmation"] = True
    candidate["tournaments"][0]["host_confirmation_reason"] = "Åpen ishall — open ice"
    _stage_plan(state, candidate)
    promote_from_stage3(work_dir=work_dir, root=root, actor="tester")
    assert load_schedule("2026-2027", root=root)["plan"]["tournaments"][0]["requires_host_confirmation"] is True

    moved = move_tournament(
        season="2026-2027",
        tournament_id="u10-a-20260912",
        root=root,
        start_time="11:00",
    )["plan"]["tournaments"][0]

    assert "requires_host_confirmation" not in moved
    assert "host_confirmation_reason" not in moved


def test_move_changes_only_intended_fields(tmp_path: Path) -> None:
    work_dir = tmp_path / ".pipeline"
    root = tmp_path / "season"
    state = PipelineState(work_dir)
    _stage_plan(state, _two_tournament_candidate())
    promote_from_stage3(work_dir=work_dir, root=root, actor="tester")
    original = load_schedule("2026-2027", root=root)["plan"]["tournaments"][0]

    moved = move_tournament(
        season="2026-2027",
        tournament_id="u10-a-20260912",
        root=root,
        arena="Arena B",
    )["plan"]["tournaments"][0]

    for field in ("id", "date", "age_group", "host_club", "start_time", "teams", "games"):
        assert moved[field] == original[field], field
    assert moved["arena"] == "Arena B"


def test_unknown_or_invalid_move_leaves_canonical_files_unchanged(tmp_path: Path) -> None:
    work_dir = tmp_path / ".pipeline"
    root = tmp_path / "season"
    state = PipelineState(work_dir)
    _stage_plan(state)
    promote_from_stage3(work_dir=work_dir, root=root, actor="tester")
    before = (root / "2026-2027" / "schedule.json").read_bytes()
    before_decisions = (root / "2026-2027" / "decisions.json").read_bytes()

    with pytest.raises(SeasonStateError):
        move_tournament(season="2026-2027", tournament_id="does-not-exist", root=root, date="2026-09-13")

    assert (root / "2026-2027" / "schedule.json").read_bytes() == before
    assert (root / "2026-2027" / "decisions.json").read_bytes() == before_decisions


def test_dry_run_move_verifies_without_writing(tmp_path: Path) -> None:
    work_dir = tmp_path / ".pipeline"
    root = tmp_path / "season"
    state = PipelineState(work_dir)
    _stage_plan(state)
    promote_from_stage3(work_dir=work_dir, root=root, actor="tester")
    before = (root / "2026-2027" / "schedule.json").read_bytes()
    before_decisions = (root / "2026-2027" / "decisions.json").read_bytes()

    preview = move_tournament(
        season="2026-2027",
        tournament_id="u10-a-20260912",
        root=root,
        date="2026-09-13",
        dry_run=True,
    )

    assert preview["dry_run"] is True
    assert preview["move_preview"]["old_placement"]["date"] == "2026-09-12"
    assert preview["move_preview"]["new_placement"]["date"] == "2026-09-13"
    assert (root / "2026-2027" / "schedule.json").read_bytes() == before
    assert (root / "2026-2027" / "decisions.json").read_bytes() == before_decisions


def _export_tree_snapshot(root: Path) -> list[str]:
    export_root = root / "export"
    if not export_root.exists():
        return []
    return sorted(str(path.relative_to(root)) for path in export_root.rglob("*"))


def test_move_preview_rejection_retries_and_commit_do_not_materialize_exports(tmp_path: Path) -> None:
    """Canonical maintenance uses in-memory projection until explicit export.

    Regression for production maintenance: previewing, rejecting, retrying and
    successfully committing a move must not create timestamped Stage 4 export
    directories. Export materialization remains owned by ``season export``.
    """

    work_dir = tmp_path / ".pipeline"
    root = tmp_path / "season"
    state = PipelineState(work_dir)
    _stage_plan(state, _two_tournament_candidate())
    promote_from_stage3(work_dir=work_dir, root=root, actor="tester")
    before_export_tree = _export_tree_snapshot(tmp_path)

    preview = move_tournament(
        season="2026-2027",
        tournament_id="u10-a-20260912",
        root=root,
        date="2026-09-13",
        dry_run=True,
    )
    assert preview["dry_run"] is True
    assert _export_tree_snapshot(tmp_path) == before_export_tree

    rejected_targets = ["2026-09-20", "2027-01-10"]
    for target_date in rejected_targets:
        with pytest.raises(SeasonStateError):
            move_tournament(
                season="2026-2027",
                tournament_id="u10-a-20260912",
                root=root,
                date=target_date,
            )
        assert _export_tree_snapshot(tmp_path) == before_export_tree

    committed = move_tournament(
        season="2026-2027",
        tournament_id="u10-a-20260912",
        root=root,
        date="2026-09-13",
        actor="mover",
        note="requested slot",
        request_id="test:no-export",
    )
    assert committed["plan"]["tournaments"][0]["date"] == "2026-09-13"
    assert _export_tree_snapshot(tmp_path) == before_export_tree


def test_move_rejects_team_date_collision_and_cross_half_without_mutation(tmp_path: Path) -> None:
    work_dir = tmp_path / ".pipeline"
    root = tmp_path / "season"
    state = PipelineState(work_dir)
    _stage_plan(state, _two_tournament_candidate())
    promote_from_stage3(work_dir=work_dir, root=root, actor="tester")
    before = (root / "2026-2027" / "schedule.json").read_bytes()
    before_decisions = (root / "2026-2027" / "decisions.json").read_bytes()

    with pytest.raises(SeasonStateError) as collision:
        move_tournament(season="2026-2027", tournament_id="u10-a-20260912", root=root, date="2026-09-20")
    assert "scheduled in 2 tournaments" in str(collision.value)

    with pytest.raises(SeasonStateError) as cross_half:
        move_tournament(season="2026-2027", tournament_id="u10-a-20260912", root=root, date="2027-01-10")
    assert "crosses planning half" in str(cross_half.value)
    assert (root / "2026-2027" / "schedule.json").read_bytes() == before
    assert (root / "2026-2027" / "decisions.json").read_bytes() == before_decisions


def test_canonical_state_survives_pipeline_deletion_and_reloads(tmp_path: Path) -> None:
    work_dir = tmp_path / ".pipeline"
    root = tmp_path / "season"
    state = PipelineState(work_dir)
    _stage_plan(state)
    promote_from_stage3(work_dir=work_dir, root=root, actor="tester")

    import shutil

    shutil.rmtree(work_dir)

    schedule = load_schedule("2026-2027", root=root)
    decisions = load_decisions("2026-2027", root=root)
    checkpoint = planning_checkpoint_from_schedule(schedule)

    assert checkpoint["plan"] == schedule["plan"]
    assert checkpoint["plan"]["tournaments"][0]["id"] == "u10-a-20260912"
    assert decisions["decisions"]["u10-a-20260912"]["status"] == "pending_review"


def test_repeated_noop_promotion_keeps_ids_and_order(tmp_path: Path) -> None:
    work_dir = tmp_path / ".pipeline"
    root = tmp_path / "season"
    state = PipelineState(work_dir)
    _stage_plan(state)

    first, _ = promote_from_stage3(work_dir=work_dir, root=root, actor="tester")
    second, _ = promote_from_stage3(work_dir=work_dir, root=root, actor="tester", force=True)

    first_ids = [t["id"] for t in first["plan"]["tournaments"]]
    second_ids = [t["id"] for t in second["plan"]["tournaments"]]
    assert first_ids == second_ids
    assert first["fingerprint"] == second["fingerprint"]


def _legacy_unplaced_candidate() -> dict:
    candidate = _candidate()
    candidate["tournaments"][0]["manual_booking_reason"] = (
        "Ingen verifisert ledig istid for A 2026-09-12 — turneringen må plasseres manuelt."
    )
    candidate["unresolved_tournament_placements"] = [
        {
            "age_group": "U10",
            "date": "2026-09-12",
            "category": "manual_tournament_placement",
            "candidate_hosts": ["A", "B"],
            "search_hosts_tried": ["A", "B"],
        }
    ]
    return candidate


def test_normalize_placements_demotes_a_genuine_slot_failure(tmp_path: Path) -> None:
    work_dir = tmp_path / ".pipeline"
    root = tmp_path / "season"
    state = PipelineState(work_dir)
    _stage_plan(state, _legacy_unplaced_candidate())
    promote_from_stage3(work_dir=work_dir, root=root, actor="tester")

    schedule, _ = normalize_placements(season="2026-2027", root=root, actor="tester")

    assert schedule["plan"]["tournaments"] == []
    obligations = schedule["plan"]["unresolved_tournament_placements"]
    assert len(obligations) == 1
    assert obligations[0]["id"] == "unplaced_placement:U10:2026-09-12:1"
    # The richer pre-existing search evidence survives the normalization.
    assert obligations[0]["search_hosts_tried"] == ["A", "B"]
    # The canonical revision advanced and the corrected state is durable.
    assert load_schedule("2026-2027", root=root)["plan"]["tournaments"] == []


def test_normalize_placements_is_a_noop_for_a_valid_plan(tmp_path: Path) -> None:
    work_dir = tmp_path / ".pipeline"
    root = tmp_path / "season"
    state = PipelineState(work_dir)
    _stage_plan(state)
    before, _ = promote_from_stage3(work_dir=work_dir, root=root, actor="tester")
    before_bytes = (root / "2026-2027" / "schedule.json").read_bytes()

    after, _ = normalize_placements(season="2026-2027", root=root, actor="tester")

    assert after["plan"]["tournaments"] == before["plan"]["tournaments"]
    assert (root / "2026-2027" / "schedule.json").read_bytes() == before_bytes


def test_rename_teams_migrates_identity_without_changing_placements_or_locks(tmp_path: Path) -> None:
    work_dir = tmp_path / ".pipeline"
    root = tmp_path / "season"
    state = PipelineState(work_dir)
    _stage_plan(state)
    promote_from_stage3(work_dir=work_dir, root=root, actor="tester")
    approve_tournament(
        season="2026-2027",
        tournament_id="u10-a-20260912",
        root=root,
        actor="booker",
        note="ice booked",
        participants_locked=True,
    )

    decisions_path = root / "2026-2027" / "decisions.json"
    decisions = json.loads(decisions_path.read_text(encoding="utf-8"))
    decisions["request_constraints"] = [
        {
            "id": "request:test",
            "type": "team_unavailable",
            "status": "active",
            "request_id": "rename-test",
            "teams": [{"club": "A", "label": "A1", "age_group": "U10"}],
            "date_from": "2026-12-24",
            "date_to": "2026-12-24",
            "created_at": "2026-01-01T00:00:00+00:00",
            "created_by": "tester",
        }
    ]
    decisions["change_protections"] = [
        {
            "id": "change:test",
            "kind": "must_participate",
            "status": "active",
            "team": {"club": "A", "label": "A1", "age_group": "U10"},
            "tournament_id": "u10-a-20260912",
            "request_id": "rename-test",
            "created_at": "2026-01-01T00:00:00+00:00",
            "created_by": "tester",
        }
    ]
    decisions_path.write_text(json.dumps(decisions, ensure_ascii=False, indent=2), encoding="utf-8")

    preview = rename_teams(
        season="2026-2027",
        root=root,
        mappings=[{"club": "A", "age_group": "U10", "from_label": "A1", "to_label": "A Yellow"}],
        request_id="team-colours",
        dry_run=True,
    )
    assert preview["dry_run"] is True
    assert preview["renamed_team_identities"] == 1
    assert preview["placement_neutrality"]["tournaments_added"] == []
    assert preview["placement_neutrality"]["tournaments_removed"] == []
    assert preview["placement_neutrality"]["placement_changed_ids"] == []
    assert preview["placement_neutrality"]["participant_assignments_changed_except_rename"] is False

    result = rename_teams(
        season="2026-2027",
        root=root,
        mappings=[{"club": "A", "age_group": "U10", "from_label": "A1", "to_label": "A Yellow"}],
        request_id="team-colours",
        actor="tester",
    )
    assert result["dry_run"] is False
    schedule = load_schedule("2026-2027", root=root)
    tournament = schedule["plan"]["tournaments"][0]
    assert tournament["date"] == "2026-09-12"
    assert tournament["arena"] == "Arena A"
    assert tournament["host_club"] == "A"
    assert tournament["teams"][0] == {"club": "A", "label": "A Yellow", "age_group": "U10"}
    assert tournament["games"][0]["home"] == "A Yellow"
    assert {team["label"] for team in schedule["verification_context"]["problem"]["teams"]} >= {"A Yellow", "B1"}

    decisions = load_decisions("2026-2027", root=root)
    assert decisions["decisions"]["u10-a-20260912"]["status"] == "approved"
    assert decisions["decisions"]["u10-a-20260912"]["participants_locked"] is True
    assert decisions["request_constraints"][0]["teams"][0]["label"] == "A Yellow"
    assert decisions["change_protections"][0]["team"]["label"] == "A Yellow"


def test_rename_teams_refuses_colliding_target_identity(tmp_path: Path) -> None:
    work_dir = tmp_path / ".pipeline"
    root = tmp_path / "season"
    state = PipelineState(work_dir)
    candidate = _candidate()
    candidate["tournaments"][0]["teams"][3] = {"club": "A", "label": "A2", "age_group": "U10"}
    for game in candidate["tournaments"][0]["games"]:
        if game["home"] == "D1":
            game["home"] = "A2"
        if game["away"] == "D1":
            game["away"] = "A2"
    _stage_plan(state, candidate)
    promote_from_stage3(work_dir=work_dir, root=root, actor="tester")

    with pytest.raises(SeasonStateError, match="target identity already exists"):
        rename_teams(
            season="2026-2027",
            root=root,
            mappings=[{"club": "A", "age_group": "U10", "from_label": "A1", "to_label": "A2"}],
            request_id="bad-rename",
            dry_run=True,
        )


def test_replace_participant_handles_frisk_asker_one_tournament_substitution(tmp_path: Path) -> None:
    work_dir = tmp_path / ".pipeline"
    root = tmp_path / "season"
    state = PipelineState(work_dir)

    def team(label: str, club: str | None = None) -> dict:
        return {"club": club or label.split()[0], "label": label, "age_group": "U11"}

    candidate = {
        "schema_version": 1,
        "start_date": "2026-09-01",
        "end_date": "2027-04-30",
        "tournaments": [],
    }
    fixtures = [
        ("kongsberg-20261018", "2026-10-18", "Kongsberg", ["Kongsberg 1", "Frisk Asker 4", "Jar 1", "Jutul 1"]),
        ("jutul-20261114", "2026-11-14", "Jutul", ["Jutul 1", "Frisk Asker 4", "Jar 1", "Kongsberg 1"]),
        ("fa4-extra-1", "2026-12-05", "Jar", ["Jar 1", "Frisk Asker 4", "Kongsberg 1", "Jutul 1"]),
        ("fa4-extra-2", "2026-09-06", "Kongsberg", ["Kongsberg 1", "Frisk Asker 4", "Jar 1", "Jutul 1"]),
        ("fa4-extra-3", "2026-10-04", "Jutul", ["Jutul 1", "Frisk Asker 4", "Jar 1", "Kongsberg 1"]),
        ("fa4-extra-4", "2026-11-29", "Jar", ["Jar 1", "Frisk Asker 4", "Kongsberg 1", "Jutul 1"]),
        ("fa3-current-1", "2026-09-20", "Jar", ["Jar 2", "Frisk Asker 3", "Holmen 1", "Ringerike 1"]),
        ("fa3-current-2", "2026-12-13", "Jutul", ["Jutul 2", "Frisk Asker 3", "Ski 1", "Skien 1"]),
    ]
    for tid, tournament_date, host, labels in fixtures:
        candidate["tournaments"].append(
            {
                "id": tid,
                "date": tournament_date,
                "arena": f"{host} Arena",
                "age_group": "U11",
                "host_club": host,
                "teams": [team(label, "Frisk Asker" if label.startswith("Frisk") else label.split()[0]) for label in labels],
                "games": [],
                "start_time": "10:00",
            }
        )
    _stage_plan(state, candidate)
    promote_from_stage3(work_dir=work_dir, root=root, actor="tester")

    before_schedule = (root / "2026-2027" / "schedule.json").read_bytes()
    before_decisions = (root / "2026-2027" / "decisions.json").read_bytes()
    preview = replace_participant(
        season="2026-2027",
        tournament_id="kongsberg-20261018",
        remove_team_label="Frisk Asker 4",
        add_team_label="Frisk Asker 3",
        root=root,
        actor="tester",
        request_id="frisk-before-christmas-u11",
        dry_run=True,
    )
    assert preview["dry_run"] is True
    assert preview["replacement"]["can_apply_unchanged"] is True
    assert preview["replacement"]["verification_result"]["ok"] is True
    assert set(preview["replacement"]["team_consequences"]) == {"removed_team", "added_team"}
    counts = preview["replacement"]["participation_counts"]
    assert counts["Frisk Asker:Frisk Asker 3:U11"]["before"]["before_christmas"] == 2
    assert counts["Frisk Asker:Frisk Asker 3:U11"]["after"]["before_christmas"] == 3
    assert counts["Frisk Asker:Frisk Asker 4:U11"]["before"]["before_christmas"] == 6
    assert counts["Frisk Asker:Frisk Asker 4:U11"]["after"]["before_christmas"] == 5
    assert (root / "2026-2027" / "schedule.json").read_bytes() == before_schedule
    assert (root / "2026-2027" / "decisions.json").read_bytes() == before_decisions

    result = replace_participant(
        season="2026-2027",
        tournament_id="kongsberg-20261018",
        remove_team_label="Frisk Asker 4",
        add_team_label="Frisk Asker 3",
        root=root,
        actor="tester",
        request_id="frisk-before-christmas-u11",
        note="Frisk Asker asked to rebalance U11 siblings before Christmas",
    )
    assert result["dry_run"] is False
    updated = load_schedule("2026-2027", root=root)
    tournament = next(t for t in updated["plan"]["tournaments"] if t["id"] == "kongsberg-20261018")
    labels = {team["label"] for team in tournament["teams"]}
    assert "Frisk Asker 3" in labels
    assert "Frisk Asker 4" not in labels
    assert any(game["home"] == "Frisk Asker 3" or game["away"] == "Frisk Asker 3" for game in tournament["games"])
    assert tournament["date"] == "2026-10-18"
    assert tournament["host_club"] == "Kongsberg"
    decisions = load_decisions("2026-2027", root=root)
    events = [event for event in decisions.get("history", []) if event.get("event") == "participant_replacement"]
    assert len(events) == 1
    assert events[0]["details"]["request_id"] == "frisk-before-christmas-u11"
    assert change_protection_report("2026-2027", root=root)["active_count"] == 2

    before_reject = (root / "2026-2027" / "schedule.json").read_bytes()
    blocked = replace_participant(
        season="2026-2027",
        tournament_id="kongsberg-20261018",
        remove_team_label="Jar 1",
        add_team_label="Frisk Asker 3",
        root=root,
        dry_run=True,
        request_id="duplicate-dry-run",
    )
    assert blocked["verdict"]["status"] == "blocked"
    assert blocked["verdict"]["applicable"] is False
    assert "already participates" in blocked["verdict"]["blockers"][0]
    assert blocked["replacement"]["can_apply_unchanged"] is False
    assert (root / "2026-2027" / "schedule.json").read_bytes() == before_reject

    from tournament_scheduler.cli.rvv_cli import main as cli_main

    assert (
        cli_main(
            [
                "season",
                "replace-participant",
                "--season",
                "2026-2027",
                "--tournament-id",
                "kongsberg-20261018",
                "--remove-team",
                "Jar 1",
                "--add-team",
                "Frisk Asker 3",
                "--root",
                str(root),
                "--dry-run",
                "--fail-on-blocked",
                "--json",
            ]
        )
        == 3
    )

    with pytest.raises(SeasonStateError, match="already participates"):
        replace_participant(
            season="2026-2027",
            tournament_id="kongsberg-20261018",
            remove_team_label="Jar 1",
            add_team_label="Frisk Asker 3",
            root=root,
        )
    assert (root / "2026-2027" / "schedule.json").read_bytes() == before_reject


@pytest.mark.parametrize(
    ("declare_rotatable_pool", "expected_applicable"),
    [(True, True), (False, False)],
)
def test_replacement_uses_explicit_rotatable_pool_spacing_policy(
    tmp_path: Path,
    declare_rotatable_pool: bool,
    expected_applicable: bool,
) -> None:
    work_dir = tmp_path / ".pipeline"
    root = tmp_path / "season"
    state = PipelineState(work_dir)

    def team(club: str, label: str) -> dict:
        return {"club": club, "label": label, "age_group": "U11"}

    red = team("Jutul", "Jutul Rød")
    green = team("Jutul", "Jutul Grønn")
    stable = [team("A", "A1"), team("B", "B1"), team("C", "C1")]
    removed = team("D", "D1")

    def tournament(tournament_id: str, on_date: str, roster: list[dict]) -> dict:
        return {
            "id": tournament_id,
            "date": on_date,
            "arena": "Arena A",
            "age_group": "U11",
            "host_club": "A",
            "teams": roster,
            "games": [],
            "start_time": "10:00",
        }

    candidate = {
        "schema_version": 1,
        "start_date": "2026-09-01",
        "end_date": "2027-04-30",
        "tournaments": [
            tournament("red-1", "2026-11-01", [red, removed, *stable[:2]]),
            tournament("target", "2026-11-06", [removed, *stable]),
            tournament("red-2", "2026-11-15", [red, removed, *stable[:2]]),
            tournament("green-1", "2026-11-25", [green, removed, *stable[:2]]),
        ],
    }
    state.write_stage(StageName.PLANNING, {"plan": candidate}, status=StageStatus.DONE)
    problem = build_problem_from_candidate(candidate)
    if declare_rotatable_pool:
        problem["rotatable_participant_pools"] = [
            {
                "pool_id": "jutul-u11",
                "club": "Jutul",
                "age_group": "U11",
                "team_labels": ["Jutul Rød", "Jutul Grønn"],
            }
        ]
    write_reviewed_stage4_export(state, problem=problem)
    promote_from_stage3(work_dir=work_dir, root=root, actor="tester")

    preview = replace_participant(
        season="2026-2027",
        tournament_id="target",
        remove_team_label="D1",
        add_team_label="Jutul Rød",
        root=root,
        actor="tester",
        request_id="jutul-pool-spacing",
        dry_run=True,
    )

    assert preview["verdict"]["applicable"] is expected_applicable, preview
    added = preview["replacement"]["team_consequences"]["added_team"]
    exact_codes = {
        item["code"]
        for item in added.get("team_level", added)["material_regressions"]
    }
    assert "more_gaps_under_7_days" in exact_codes
    if declare_rotatable_pool:
        assert added["participant_pool"]["material_regressions"] == []
        assert "more_gaps_under_7_days" not in {
            item["code"] for item in added["material_regressions"]
        }
    else:
        assert "participant_pool" not in added


def test_participant_swap_is_verified_atomic_and_dry_runnable(tmp_path: Path) -> None:
    work_dir = tmp_path / ".pipeline"
    root = tmp_path / "season"
    state = PipelineState(work_dir)
    candidate = _candidate()

    def four_team_games(labels: list[str]) -> list[dict]:
        return [
            {"home": labels[0], "away": labels[1], "parallel_slot": 0, "round_number": 1},
            {"home": labels[2], "away": labels[3], "parallel_slot": 1, "round_number": 1},
            {"home": labels[0], "away": labels[2], "parallel_slot": 0, "round_number": 2},
            {"home": labels[1], "away": labels[3], "parallel_slot": 1, "round_number": 2},
            {"home": labels[0], "away": labels[3], "parallel_slot": 0, "round_number": 3},
            {"home": labels[1], "away": labels[2], "parallel_slot": 1, "round_number": 3},
        ]

    tournament_b = {
        "id": "u10-b-20260920",
        "date": "2026-09-20",
        "arena": "Arena B",
        "age_group": "U10",
        "host_club": "B",
        "teams": [
            {"club": "B", "label": "B2", "age_group": "U10"},
            {"club": "E", "label": "E1", "age_group": "U10"},
            {"club": "F", "label": "F1", "age_group": "U10"},
            {"club": "G", "label": "G1", "age_group": "U10"},
        ],
        "games": four_team_games(["B2", "E1", "F1", "G1"]),
        "start_time": "12:00",
    }
    candidate["tournaments"].append(tournament_b)
    _stage_plan(state, candidate)
    promote_from_stage3(work_dir=work_dir, root=root, actor="tester")

    before_schedule = (root / "2026-2027" / "schedule.json").read_bytes()
    before_decisions = (root / "2026-2027" / "decisions.json").read_bytes()
    preview = swap_participants(
        season="2026-2027",
        tournament_a_id="u10-a-20260912",
        team_a_label="D1",
        tournament_b_id="u10-b-20260920",
        team_b_label="E1",
        root=root,
        actor="tester",
        note="spread dates",
        dry_run=True,
    )
    assert preview["dry_run"] is True
    assert preview["verification_result"]["ok"] is True
    assert preview["swap"]["consequence_acceptable"] is True
    assert preview["swap"]["team_consequences"]["team_a"]["acceptable"] is True
    assert preview["swap"]["team_consequences"]["team_b"]["acceptable"] is True
    assert preview["candidate_revision"] != preview["current_revision"]
    assert (root / "2026-2027" / "schedule.json").read_bytes() == before_schedule
    assert (root / "2026-2027" / "decisions.json").read_bytes() == before_decisions

    result = swap_participants(
        season="2026-2027",
        tournament_a_id="u10-a-20260912",
        team_a_label="D1",
        tournament_b_id="u10-b-20260920",
        team_b_label="E1",
        root=root,
        actor="tester",
        note="spread dates",
    )
    assert result["dry_run"] is False
    assert result["verification_result"]["ok"] is True

    updated = load_schedule("2026-2027", root=root)
    by_id = {tournament["id"]: tournament for tournament in updated["plan"]["tournaments"]}
    assert {team["label"] for team in by_id["u10-a-20260912"]["teams"]} == {
        "A1",
        "B1",
        "C1",
        "E1",
    }
    assert {team["label"] for team in by_id["u10-b-20260920"]["teams"]} == {
        "B2",
        "D1",
        "F1",
        "G1",
    }
    assert all(
        game["home"] != "D1" and game["away"] != "D1"
        for game in by_id["u10-a-20260912"]["games"]
    )
    assert any(
        game["home"] == "D1" or game["away"] == "D1"
        for game in by_id["u10-b-20260920"]["games"]
    )

    decisions = load_decisions("2026-2027", root=root)
    events = [
        event
        for event in decisions.get("history", [])
        if event.get("event") == "participant_swap"
    ]
    assert len(events) == 1
    assert events[0]["actor"] == "tester"
    assert events[0]["note"] == "spread dates"
    assert events[0]["details"]["tournament_b_id"] == "u10-b-20260920"

    approve_tournament(
        season="2026-2027",
        tournament_id="u10-a-20260912",
        root=root,
        actor="booker",
        participants_locked=True,
    )
    locked_schedule = (root / "2026-2027" / "schedule.json").read_bytes()
    with pytest.raises(SeasonStateError, match="participant lock"):
        swap_participants(
            season="2026-2027",
            tournament_a_id="u10-a-20260912",
            team_a_label="E1",
            tournament_b_id="u10-b-20260920",
            team_b_label="D1",
            root=root,
        )
    assert (root / "2026-2027" / "schedule.json").read_bytes() == locked_schedule


def test_participant_swap_protects_request_intent_until_explicit_release(tmp_path: Path) -> None:
    work_dir = tmp_path / ".pipeline"
    root = tmp_path / "season"
    state = PipelineState(work_dir)
    candidate = _candidate()
    second = {
        "id": "u10-b-20260920",
        "date": "2026-09-20",
        "arena": "Arena B",
        "age_group": "U10",
        "host_club": "B",
        "teams": [
            {"club": "B", "label": "B2", "age_group": "U10"},
            {"club": "E", "label": "E1", "age_group": "U10"},
            {"club": "F", "label": "F1", "age_group": "U10"},
            {"club": "G", "label": "G1", "age_group": "U10"},
        ],
        "games": [],
        "start_time": "12:00",
    }
    candidate["tournaments"].append(second)
    _stage_plan(state, candidate)
    promote_from_stage3(work_dir=work_dir, root=root, actor="tester")

    first = swap_participants(
        season="2026-2027",
        tournament_a_id="u10-a-20260912",
        team_a_label="D1",
        tournament_b_id="u10-b-20260920",
        team_b_label="E1",
        root=root,
        actor="tester",
        note="club asked to spread dates",
        request_id="club-request-17",
    )
    assert first["dry_run"] is False
    report = change_protection_report("2026-2027", root=root)
    assert report["active_count"] == 4
    assert {item["request_id"] for item in report["protections"]} == {"club-request-17"}

    preview = swap_participants(
        season="2026-2027",
        tournament_a_id="u10-a-20260912",
        team_a_label="E1",
        tournament_b_id="u10-b-20260920",
        team_b_label="D1",
        root=root,
        dry_run=True,
    )
    assert preview["swap"]["change_protection_acceptable"] is False
    assert preview["swap"]["existing_change_protection_violations"]

    with pytest.raises(SeasonStateError, match="undo an accepted change"):
        swap_participants(
            season="2026-2027",
            tournament_a_id="u10-a-20260912",
            team_a_label="E1",
            tournament_b_id="u10-b-20260920",
            team_b_label="D1",
            root=root,
        )

    released = release_change_protections(
        season="2026-2027",
        root=root,
        request_id="club-request-17",
        actor="tester",
        note="superseded by club-request-18",
    )
    assert len(released["released_protection_ids"]) == 4
    assert released["active_count"] == 0
    all_report = change_protection_report(
        "2026-2027",
        root=root,
        include_released=True,
    )
    assert len(all_report["protections"]) == 4
    assert {item["status"] for item in all_report["protections"]} == {"released"}

    reversed_result = swap_participants(
        season="2026-2027",
        tournament_a_id="u10-a-20260912",
        team_a_label="E1",
        tournament_b_id="u10-b-20260920",
        team_b_label="D1",
        root=root,
        actor="tester",
        request_id="club-request-18",
        note="new request explicitly supersedes the earlier change",
    )
    assert reversed_result["dry_run"] is False
    assert change_protection_report("2026-2027", root=root)["active_count"] == 4


def test_move_protects_requested_placement_until_explicit_release(tmp_path: Path) -> None:
    work_dir = tmp_path / ".pipeline"
    root = tmp_path / "season"
    state = PipelineState(work_dir)
    _stage_plan(state)
    promote_from_stage3(work_dir=work_dir, root=root, actor="tester")

    moved = move_tournament(
        season="2026-2027",
        tournament_id="u10-a-20260912",
        root=root,
        date="2026-09-13",
        actor="tester",
        request_id="club-move-1",
        note="club cannot play 12 September",
    )
    assert moved["plan"]["tournaments"][0]["date"] == "2026-09-13"
    report = change_protection_report("2026-2027", root=root)
    assert report["active_count"] == 1
    assert report["protections"][0]["kind"] == "placement_field"
    assert report["protections"][0]["field"] == "date"
    assert report["protections"][0]["value"] == "2026-09-13"

    preview = move_tournament(
        season="2026-2027",
        tournament_id="u10-a-20260912",
        root=root,
        date="2026-09-14",
        dry_run=True,
    )
    assert preview["move_preview"]["change_protection_acceptable"] is False

    with pytest.raises(SeasonStateError, match="undo an accepted change"):
        move_tournament(
            season="2026-2027",
            tournament_id="u10-a-20260912",
            root=root,
            date="2026-09-14",
        )

    release_change_protections(
        season="2026-2027",
        root=root,
        request_id="club-move-1",
        actor="tester",
        note="superseded by club-move-2",
    )
    moved_again = move_tournament(
        season="2026-2027",
        tournament_id="u10-a-20260912",
        root=root,
        date="2026-09-14",
        actor="tester",
        request_id="club-move-2",
        note="replacement request",
    )
    assert moved_again["plan"]["tournaments"][0]["date"] == "2026-09-14"


def _tree_digest(root: Path) -> dict[str, str]:
    import hashlib

    return {
        str(file.relative_to(root)): hashlib.sha256(file.read_bytes()).hexdigest()
        for file in sorted(root.rglob("*"))
        if file.is_file()
    }


def _normalize_args(root: Path, *, dry_run: bool, as_json: bool = False):
    from types import SimpleNamespace

    return SimpleNamespace(
        season="2026-2027", root=str(root), actor="tester", note="", json=as_json, dry_run=dry_run
    )


def test_normalize_placements_cli_dry_run_writes_no_canonical_state(tmp_path: Path, capsys) -> None:
    """`--dry-run` previews the demotion and changes no canonical file (#824)."""
    from tournament_scheduler.cli.season_normalization_command import _cmd_season_normalize_placements

    work_dir = tmp_path / ".pipeline"
    root = tmp_path / "season"
    _stage_plan(PipelineState(work_dir), _legacy_unplaced_candidate())
    promote_from_stage3(work_dir=work_dir, root=root, actor="tester")
    before = _tree_digest(root)

    assert _cmd_season_normalize_placements(_normalize_args(root, dry_run=True)) == 0

    assert _tree_digest(root) == before
    assert load_schedule("2026-2027", root=root)["plan"]["tournaments"] != []
    assert "dry" in capsys.readouterr().out.lower()


def test_normalize_placements_cli_real_run_commits_without_crashing(tmp_path: Path, capsys) -> None:
    """A real run commits the demotion and prints a summary (#824).

    The handler used to read the service's (schedule, decisions) tuple as a dict,
    so the non-JSON output raised after the write.
    """
    from tournament_scheduler.cli.season_normalization_command import _cmd_season_normalize_placements

    work_dir = tmp_path / ".pipeline"
    root = tmp_path / "season"
    _stage_plan(PipelineState(work_dir), _legacy_unplaced_candidate())
    promote_from_stage3(work_dir=work_dir, root=root, actor="tester")

    assert _cmd_season_normalize_placements(_normalize_args(root, dry_run=False)) == 0

    assert load_schedule("2026-2027", root=root)["plan"]["tournaments"] == []
    assert "normalized placements" in capsys.readouterr().out.lower()


def test_normalize_placements_cli_second_run_reports_no_change(tmp_path: Path, capsys) -> None:
    """A repeated run changes nothing and must say so, even though the stored schedule still
    carries the earlier run's normalized_from (#824 review)."""
    import json as _json

    from tournament_scheduler.cli.season_normalization_command import _cmd_season_normalize_placements

    work_dir = tmp_path / ".pipeline"
    root = tmp_path / "season"
    _stage_plan(PipelineState(work_dir), _legacy_unplaced_candidate())
    promote_from_stage3(work_dir=work_dir, root=root, actor="tester")

    assert _cmd_season_normalize_placements(_normalize_args(root, dry_run=False, as_json=True)) == 0
    first = _json.loads(capsys.readouterr().out)
    obligations = load_schedule("2026-2027", root=root)["plan"]["unresolved_tournament_placements"]
    assert first["changed"] is True
    assert first["removed_tournament_ids"] == [obligations[0]["source_tournament_id"]]
    assert first["obligation_count"] == len(obligations) == 1

    before = _tree_digest(root)
    assert _cmd_season_normalize_placements(_normalize_args(root, dry_run=False, as_json=True)) == 0
    second = _json.loads(capsys.readouterr().out)
    assert second["changed"] is False
    assert second["removed_tournament_ids"] == []
    # The outstanding obligation is still reported, and nothing was written.
    assert second["obligation_count"] == 1
    assert _tree_digest(root) == before


def test_normalize_placements_cli_dry_run_json_names_the_proposed_demotion(tmp_path: Path, capsys) -> None:
    import json as _json

    from tournament_scheduler.cli.season_normalization_command import _cmd_season_normalize_placements

    work_dir = tmp_path / ".pipeline"
    root = tmp_path / "season"
    _stage_plan(PipelineState(work_dir), _legacy_unplaced_candidate())
    promote_from_stage3(work_dir=work_dir, root=root, actor="tester")

    assert _cmd_season_normalize_placements(_normalize_args(root, dry_run=True, as_json=True)) == 0
    summary = _json.loads(capsys.readouterr().out)

    assert summary["dry_run"] is True
    assert summary["changed"] is True
    assert len(summary["removed_tournament_ids"]) == 1
    assert summary["obligation_count"] == 1
    assert load_schedule("2026-2027", root=root)["plan"]["tournaments"] != []


def test_normalize_placements_honours_a_recorded_holiday_exception(tmp_path: Path) -> None:
    """A tournament on a holiday date with a recorded exception is not a hard violation (#829).

    Normalization verified its candidate against the stored problem, which does not
    carry the season's holiday exceptions, so a permitted date was reported as an
    excluded holiday and the dry run refused.
    """
    from tournament_scheduler.application.canonical_season.store_facade import allow_holiday_date, move_tournament

    work_dir = tmp_path / ".pipeline"
    root = tmp_path / "season"
    candidate = _legacy_unplaced_candidate()
    other = dict(candidate["tournaments"][0])
    other.pop("manual_booking_reason", None)
    other.update({"id": "u10-other", "date": "2026-09-19", "arena": "Arena B", "host_club": "B"})
    candidate["tournaments"].append(other)
    _stage_plan(PipelineState(work_dir), candidate)
    promote_from_stage3(work_dir=work_dir, root=root, actor="tester")
    allow_holiday_date(
        season="2026-2027", date="2026-12-19", reason="RVV permits this weekend", root=root, actor="tester"
    )
    move_tournament(season="2026-2027", tournament_id="u10-other", date="2026-12-19", root=root, actor="tester")

    schedule, _ = normalize_placements(season="2026-2027", root=root, actor="tester", dry_run=True)

    assert schedule["placement_normalization"]["removed_tournament_ids"] == ["u10-a-20260912"]
