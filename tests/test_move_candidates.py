"""Move discovery is read-only, scoped and unranked, and reports the shared move preview verdict."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from tournament_scheduler.application.canonical_season import move_search
from tournament_scheduler.application.canonical_season.consequence_preview import preview_canonical_operation
from tournament_scheduler.application.canonical_season.move_search import search_tournament_moves
from tournament_scheduler.application.canonical_season_service import CanonicalSeasonService
from tournament_scheduler.infrastructure.canonical_season_store import SeasonStateError

from tests.test_approval_lifecycle import _host_a_problem, _manual_set, _promote, _tournament as _lifecycle_tournament
from tests.test_consequence_preview import CLUBS, SEASON, _state_bytes, _tournament
from tests.test_swap_candidates import _tournaments, _write


def _service(root: Path) -> CanonicalSeasonService:
    return CanonicalSeasonService(root=root)


def test_discovery_proposes_same_host_free_ice_dates_through_the_shared_move_preview(tmp_path: Path) -> None:
    root = tmp_path / "season"
    _write(root, _tournaments())
    result = search_tournament_moves(_service(root), season=SEASON, tournament_ids=["u10-a", "u10-b"])

    assert result["candidate_count"] == len(result["candidates"]) > 0
    assert result["empty_reason"] is None
    assert result["truncated"] is False
    assert result["complete"] is True
    assert result["ranking_policy"].startswith("none:")

    order = [(c["tournament_id"], c["date"], c["start_time"], c["arena"]) for c in result["candidates"]]
    assert order == sorted(order)

    current = {"u10-a": "2026-10-03", "u10-b": "2026-10-10"}
    for candidate in result["candidates"]:
        assert candidate["date"] != current[candidate["tournament_id"]]
        assert candidate["host_club"] == candidate["arena"].removesuffix(" Arena")
        direct = preview_canonical_operation(
            _service(root),
            operation="move",
            season=SEASON,
            expected_revision=result["canonical_state_revision"],
            tournament_id=candidate["tournament_id"],
            date=candidate["date"],
        )
        assert candidate["verdict"] == direct["verdict"]
        assert candidate["candidate_fingerprint"] == direct["candidate_fingerprint"]
        assert candidate["safe_to_apply"] == direct["verdict"]["applicable"]


def test_discovery_writes_nothing_and_keeps_the_revision(tmp_path: Path) -> None:
    root = tmp_path / "season"
    _write(root, _tournaments())
    before = _state_bytes(root)

    result = search_tournament_moves(_service(root), season=SEASON, tournament_ids=["u10-a", "u10-b"])

    assert _state_bytes(root) == before
    assert all(c["canonical_preview"]["expected_revision"] == result["canonical_state_revision"] for c in result["candidates"])


def _tree_bytes(root: Path) -> dict[str, bytes]:
    return {str(path.relative_to(root)): path.read_bytes() for path in sorted(root.rglob("*")) if path.is_file()}


def test_placement_locked_tournaments_are_evaluated_read_only_and_labelled(tmp_path: Path) -> None:
    root = tmp_path / "season"
    overrides = {
        "u10-a": {"status": "approved", "placement_locked": True, "participants_locked": False, "approved_fingerprint": None},
        "u10-b": {"status": "approved", "placement_locked": False, "participants_locked": True, "approved_fingerprint": None},
    }
    _write(root, _tournaments(), decisions_overrides=overrides)
    before = _tree_bytes(root)

    result = search_tournament_moves(_service(root), season=SEASON, tournament_ids=["u10-a", "u10-b", "u10-c"])

    assert _tree_bytes(root) == before
    assert result["excluded_tournaments"] == []
    assert result["locked_tournaments"] == ["u10-a"]
    locked = [c for c in result["candidates"] if c["tournament_id"] == "u10-a"]
    assert locked
    for candidate in locked:
        assert candidate["requires_unapprove"] is True
        assert candidate["safe_to_apply"] is False
        assert "would_require_unapprove_first" in candidate["blockers"]
        # The full verdict was still computed, not a bare refusal.
        assert candidate["verdict"]["checks"]
    assert all(not c["requires_unapprove"] for c in result["candidates"] if c["tournament_id"] != "u10-a")
    assert {c["tournament_id"] for c in result["candidates"]} >= {"u10-a", "u10-b", "u10-c"}


def test_locked_preview_matches_unlocked_preview_except_the_lock_restriction(tmp_path: Path) -> None:
    locked_root, open_root = tmp_path / "locked", tmp_path / "open"
    lock = {"u10-a": {"status": "approved", "placement_locked": True, "participants_locked": False, "approved_fingerprint": None}}
    _write(locked_root, _tournaments(), decisions_overrides=lock)
    _write(open_root, _tournaments())
    before = _tree_bytes(locked_root)
    date = search_tournament_moves(_service(open_root), season=SEASON, tournament_ids=["u10-a"])["candidates"][0]["date"]

    locked = preview_canonical_operation(_service(locked_root), operation="move", season=SEASON, tournament_id="u10-a", date=date)
    plain = preview_canonical_operation(_service(open_root), operation="move", season=SEASON, tournament_id="u10-a", date=date)

    assert locked["candidate_fingerprint"] == plain["candidate_fingerprint"]
    assert locked["verdict"]["checks"] == plain["verdict"]["checks"]
    assert locked["verdict"]["not_evaluated"] == plain["verdict"]["not_evaluated"]
    assert sorted(locked["verdict"]["blockers"]) == sorted([*plain["verdict"]["blockers"], "would_require_unapprove_first"])
    assert locked["verdict"]["applicable"] is False
    assert locked["consequences"] == plain["consequences"]
    # Only these differ legitimately: the lock metadata, and the canonical revision/fingerprints,
    # which fold in the decisions file (locked fixture has a lock record, the open one does not).
    ignored = {"requires_unapprove", "placement_lock_label", "before_canonical_revision", "after_fingerprint", "before_fingerprint"}
    def strip(details: dict) -> dict:
        return {k: v for k, v in details.items() if k not in ignored}

    assert strip(locked["details"]) == strip(plain["details"])
    assert locked["details"]["requires_unapprove"] is True
    assert "requires_unapprove" not in plain["details"]
    # No decision, evidence, history or any other file appears or changes.
    assert _tree_bytes(locked_root) == before


def test_locked_move_apply_still_refuses_and_dry_run_is_labelled(tmp_path: Path) -> None:
    root = tmp_path / "season"
    overrides = {"u10-a": {"status": "approved", "placement_locked": True, "participants_locked": False, "approved_fingerprint": None}}
    _write(root, _tournaments(), decisions_overrides=overrides)
    service = _service(root)
    before = _tree_bytes(root)
    date = search_tournament_moves(service, season=SEASON, tournament_ids=["u10-a"])["candidates"][0]["date"]
    assert _tree_bytes(root) == before

    dry = service.move_tournament(season=SEASON, tournament_id="u10-a", date=date, dry_run=True)
    assert dry["move_preview"]["placement_lock_label"] == "would require unapprove first"
    with pytest.raises(SeasonStateError, match="active placement lock"):
        service.move_tournament(season=SEASON, tournament_id="u10-a", date=date)
    assert _tree_bytes(root) == before


def test_candidate_requires_unapprove_comes_from_the_canonical_preview(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = tmp_path / "season"
    _write(root, _tournaments())
    real = move_search.preview_canonical_operation

    def flagged(*args, **kwargs):
        preview = real(*args, **kwargs)
        preview["details"] = {**preview["details"], "requires_unapprove": True}
        return preview

    monkeypatch.setattr(move_search, "preview_canonical_operation", flagged)
    result = search_tournament_moves(_service(root), season=SEASON, tournament_ids=["u10-a"])

    # The tournament is not locked, yet the preview's own answer is what is reported.
    assert result["locked_tournaments"] == []
    assert result["candidates"] and all(c["requires_unapprove"] for c in result["candidates"])


def test_locked_slots_do_not_starve_actionable_candidates_under_the_limit(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = tmp_path / "season"
    overrides = {"u10-a": {"status": "approved", "placement_locked": True, "participants_locked": False, "approved_fingerprint": None}}
    _write(root, _tournaments(), decisions_overrides=overrides)
    # u10-a sorts first and has more slots than the limit, so id order alone would fill it with locked slots.
    monkeypatch.setattr(move_search, "MAX_EVALUATED_CANDIDATES", 3)

    result = search_tournament_moves(_service(root), season=SEASON, tournament_ids=["u10-a", "u10-b", "u10-c"])

    assert result["truncated"] is True and result["complete"] is False
    assert result["candidate_count"] == 3
    assert {c["tournament_id"] for c in result["candidates"]} <= {"u10-b", "u10-c"}
    order = [(c["tournament_id"], c["date"], c["start_time"], c["arena"]) for c in result["candidates"]]
    assert order == sorted(order)


def _diag(result: dict, tournament_id: str) -> dict:
    return next(d for d in result["tournament_diagnostics"] if d["tournament_id"] == tournament_id)


def test_eligibility_diagnostics_separate_evaluation_from_application(tmp_path: Path) -> None:
    root = tmp_path / "season"
    tournaments = _tournaments()
    tournaments.append({**_tournament("u10-d", "2026-10-24", "Delta"), "teams": tournaments[0]["teams"]})
    tournaments[1]["cancelled"] = True  # u10-b
    overrides = {
        "u10-a": {"status": "approved", "placement_locked": True, "participants_locked": False, "approved_fingerprint": None},
        "u10-c": {"status": "approved", "placement_locked": False, "participants_locked": True, "approved_fingerprint": None},
        "u10-d": {"status": "approved", "placement_locked": False, "participants_locked": False, "approved_fingerprint": None},
    }
    _write(root, tournaments, decisions_overrides=overrides)

    result = search_tournament_moves(_service(root), season=SEASON, tournament_ids=["u10-a", "u10-b", "u10-c", "u10-d"])

    locked, cancelled, participant, approved = (_diag(result, t) for t in ("u10-a", "u10-b", "u10-c", "u10-d"))
    assert (locked["evaluable"], locked["immediately_applicable"], locked["application_blockers"]) == (True, False, ["placement_locked"])
    assert locked["approval_status"] == "approved" and locked["placement_locked"] is True
    assert (cancelled["evaluable"], cancelled["evaluation_blockers"], cancelled["application_blockers"]) == (False, ["cancelled"], ["cancelled"])
    assert (participant["evaluable"], participant["immediately_applicable"], participant["participants_locked"]) == (True, True, True)
    assert participant["application_blockers"] == []
    assert (approved["evaluable"], approved["immediately_applicable"], approved["approval_status"]) == (True, True, "approved")
    assert result["evaluation_ineligible_reasons"] == {"cancelled": 1}
    assert result["application_ineligible_reasons"] == {"cancelled": 1, "placement_locked": 1}
    assert result["excluded_tournaments"] == [{"tournament_id": "u10-b", "reason": "cancelled"}]
    assert result["locked_tournaments"] == ["u10-a"]


def test_locked_only_search_says_why_nothing_is_immediately_applicable(tmp_path: Path) -> None:
    root = tmp_path / "season"
    overrides = {"u10-a": {"status": "approved", "placement_locked": True, "participants_locked": False, "approved_fingerprint": None}}
    _write(root, _tournaments(), decisions_overrides=overrides)

    result = search_tournament_moves(_service(root), season=SEASON, tournament_ids=["u10-a"])

    assert result["candidates"] and result["safe_candidate_count"] == 0
    assert result["empty_reason"] is None
    assert result["no_applicable_reason"] == "all_evaluated_tournaments_placement_locked"


def test_no_applicable_reason_is_absent_when_a_candidate_is_safe(tmp_path: Path) -> None:
    root = tmp_path / "season"
    _write(root, _tournaments())
    result = search_tournament_moves(_service(root), season=SEASON, tournament_ids=["u10-a", "u10-b"])
    if result["safe_candidate_count"]:
        assert result["no_applicable_reason"] is None


def test_all_cancelled_scope_states_why_it_is_empty(tmp_path: Path) -> None:
    root = tmp_path / "season"
    tournaments = _tournaments()
    tournaments[0]["cancelled"] = True
    _write(root, tournaments)

    result = search_tournament_moves(_service(root), season=SEASON, tournament_ids=["u10-a"])

    assert result["empty_reason"] == "no_eligible_tournaments"
    assert result["evaluation_ineligible_reasons"] == {"cancelled": 1}
    assert result["no_applicable_reason"] == "no_evaluable_tournaments"


def test_cancelled_tournaments_are_excluded(tmp_path: Path) -> None:
    root = tmp_path / "season"
    tournaments = _tournaments()
    tournaments[1]["cancelled"] = True
    _write(root, tournaments)

    result = search_tournament_moves(_service(root), season=SEASON, tournament_ids=["u10-a", "u10-b"])

    assert result["excluded_tournaments"] == [{"tournament_id": "u10-b", "reason": "cancelled"}]
    assert {c["tournament_id"] for c in result["candidates"]} == {"u10-a"}


def test_no_verified_free_ice_is_reported_as_no_available_ice(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = tmp_path / "season"
    _write(root, _tournaments())
    monkeypatch.setattr(move_search, "_free_ice_dates", lambda problem, tournament: [])

    result = search_tournament_moves(_service(root), season=SEASON, tournament_ids=["u10-a"])

    assert result["candidates"] == []
    assert result["empty_reason"] == "no_available_ice"


def test_tournament_without_a_configured_duration_is_excluded_not_searched(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = tmp_path / "season"
    _write(root, _tournaments())
    monkeypatch.setattr(move_search, "_duration_minutes", lambda problem, age_group: 0)

    result = search_tournament_moves(_service(root), season=SEASON, tournament_ids=["u10-a", "u10-b"])

    assert result["candidates"] == []
    assert result["excluded_tournaments"] == [
        {"tournament_id": "u10-a", "reason": "no_duration_configured"},
        {"tournament_id": "u10-b", "reason": "no_duration_configured"},
    ]
    assert result["empty_reason"] == "no_eligible_tournaments"


def test_evaluated_candidates_are_capped_and_truncation_is_reported(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = tmp_path / "season"
    _write(root, _tournaments())
    monkeypatch.setattr(move_search, "MAX_EVALUATED_CANDIDATES", 2)

    result = search_tournament_moves(_service(root), season=SEASON, tournament_ids=["u10-a", "u10-b"])

    assert result["candidate_count"] == 2
    assert result["truncated"] is True
    assert result["complete"] is False


def test_scope_must_name_one_to_ten_distinct_tournaments(tmp_path: Path) -> None:
    root = tmp_path / "season"
    _write(root, _tournaments())
    with pytest.raises(ValueError):
        search_tournament_moves(_service(root), season=SEASON, tournament_ids=[])
    with pytest.raises(ValueError):
        search_tournament_moves(_service(root), season=SEASON, tournament_ids=[f"x{i}" for i in range(11)])


def test_unknown_scoped_tournament_is_refused(tmp_path: Path) -> None:
    root = tmp_path / "season"
    _write(root, _tournaments())
    with pytest.raises(SeasonStateError):
        search_tournament_moves(_service(root), season=SEASON, tournament_ids=["u10-a", "missing"])


def test_played_days_are_never_proposed(tmp_path: Path) -> None:
    root = tmp_path / "season"
    _write(root, _tournaments())
    search = {"season": SEASON, "tournament_ids": ["u10-a"]}
    days = {row["date"] for row in search_tournament_moves(_service(root), **search)["candidates"]}
    cutoff = date.fromisoformat(max(days))
    remaining = search_tournament_moves(_service(root), **search, as_of=cutoff)["candidates"]
    assert len(days) > 1 and {row["date"] for row in remaining} == {max(days)}


def test_cli_move_candidates_reports_json_without_writing(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    from tournament_scheduler.cli.rvv_cli import main as cli_main

    root = tmp_path / "season"
    _write(root, _tournaments())
    before = _state_bytes(root)

    assert (
        cli_main(
            ["season", "move-candidates", "--season", SEASON, "--root", str(root),
             "--tournament-ids", "u10-a", "--json"]
        )
        == 0
    )
    assert _state_bytes(root) == before
    assert '"ranking_policy"' in capsys.readouterr().out


def _full_roster_tournaments() -> list[dict]:
    # Full five-club rosters: a three-team fixture cannot pass the shared gates
    # for any move, so it cannot exercise a real apply.
    return [
        _tournament("u10-a", "2026-10-03", "Alfa"),
        _tournament("u10-b", "2026-10-10", "Bravo"),
        _tournament("u10-c", "2026-10-17", "Charlie"),
    ]


def test_applying_a_candidate_at_the_reviewed_revision_commits(tmp_path: Path) -> None:
    root = tmp_path / "season"
    _write(root, _full_roster_tournaments())
    result = search_tournament_moves(_service(root), season=SEASON, tournament_ids=["u10-a"])
    safe = [c for c in result["candidates"] if c["safe_to_apply"]]
    assert safe, "fixture must offer at least one safe candidate"
    candidate = safe[0]

    committed = _service(root).move_tournament(
        season=SEASON,
        tournament_id=candidate["tournament_id"],
        date=candidate["date"],
        expected_revision=result["canonical_state_revision"],
    )

    assert committed["revision"] != result["canonical_state_revision"]
    moved = next(t for t in committed["plan"]["tournaments"] if t["id"] == candidate["tournament_id"])
    assert moved["date"] == candidate["date"]


def test_applying_a_candidate_against_a_stale_reviewed_revision_is_refused(tmp_path: Path) -> None:
    root = tmp_path / "season"
    _write(root, _full_roster_tournaments())
    result = search_tournament_moves(_service(root), season=SEASON, tournament_ids=["u10-a"])
    safe = [c for c in result["candidates"] if c["safe_to_apply"]]
    assert safe, "fixture must offer at least one safe candidate"
    candidate = safe[0]
    reviewed = result["canonical_state_revision"]

    # A real, safe move of another tournament commits and moves the revision on.
    other = search_tournament_moves(_service(root), season=SEASON, tournament_ids=["u10-c"])
    other_safe = [c for c in other["candidates"] if c["safe_to_apply"]]
    assert other_safe, "fixture must offer a second safe candidate"
    _service(root).move_tournament(
        season=SEASON,
        tournament_id="u10-c",
        date=other_safe[0]["date"],
    )

    # The candidate must still pass hard verification in the new state, so the
    # only reason left to refuse it is the stale reviewed revision.
    current = search_tournament_moves(_service(root), season=SEASON, tournament_ids=["u10-a"])
    still_valid = [c for c in current["candidates"] if c["safe_to_apply"]]
    assert still_valid, "fixture must offer a candidate that is valid after the change"

    before = _state_bytes(root)
    with pytest.raises(SeasonStateError, match="revision"):
        _service(root).move_tournament(
            season=SEASON,
            tournament_id="u10-a",
            date=still_valid[0]["date"],
            expected_revision=reviewed,
        )
    assert _state_bytes(root) == before

    # Replaying the originally reviewed candidate with the stale revision is
    # also refused, and the refused attempt leaves canonical state unchanged.
    with pytest.raises(SeasonStateError):
        _service(root).move_tournament(
            season=SEASON,
            tournament_id=candidate["tournament_id"],
            date=candidate["date"],
            expected_revision=reviewed,
        )
    assert _state_bytes(root) == before


def test_move_preview_reports_booked_reality_for_every_team_in_the_moved_tournament(tmp_path: Path) -> None:
    root = tmp_path / "season"
    _write(root, _full_roster_tournaments())
    preview = preview_canonical_operation(
        _service(root), operation="move", season=SEASON, tournament_id="u10-a", date="2026-10-04",
    )

    consequences = preview["consequences"]
    assert consequences["basis"] == "booked_reality"
    assert consequences["booked_evaluated"] is True
    assert {row["club"] for row in consequences["affected_teams"]} == set(CLUBS)
    assert consequences["provisional"] is True


def test_moving_a_manually_booked_tournament_drops_its_old_slot_from_booked_counts(tmp_path: Path) -> None:
    root = _promote(tmp_path, [_lifecycle_tournament("t1")])
    problem = _host_a_problem([])
    _manual_set(root, problem=problem, note="confirmed at current slot")
    before = _state_bytes(root)

    preview = preview_canonical_operation(
        _service(root), operation="move", season="2026-2027", tournament_id="t1", date="2026-09-19",
    )

    rows = preview["consequences"]["affected_teams"]
    assert rows and all(row["before"]["booked"] == 1 for row in rows)
    assert all(row["after"]["booked"] == 0 for row in rows)
    assert all(row["delta"]["booked"] == -1 for row in rows)
    assert _state_bytes(root) == before


def test_moving_an_unbooked_tournament_keeps_a_confirmed_booking_elsewhere(tmp_path: Path) -> None:
    root = _promote(tmp_path, [_lifecycle_tournament("t1"), _lifecycle_tournament("t2", date_str="2026-09-26")])
    problem = _host_a_problem([])
    _manual_set(root, problem=problem, note="confirmed at current slot")

    preview = preview_canonical_operation(
        _service(root), operation="move", season="2026-2027", tournament_id="t2", date="2026-10-03",
    )

    rows = preview["consequences"]["affected_teams"]
    assert rows
    assert all(row["delta"]["booked"] == 0 for row in rows)
    assert all(row["before"]["booked"] == 1 for row in rows)


def test_refused_move_preview_reports_booked_reality_as_unevaluated_without_raising(tmp_path: Path) -> None:
    root = tmp_path / "season"
    _write(root, _full_roster_tournaments())
    # u10-b already plays on 2026-10-10, so moving u10-a there is refused by verification.
    preview = preview_canonical_operation(
        _service(root), operation="move", season=SEASON, tournament_id="u10-a", date="2026-10-10",
    )

    assert preview["verdict"]["applicable"] is False
    consequences = preview["consequences"]
    assert consequences["booked_evaluated"] is False
    assert consequences["provisional"] is True
    assert consequences["affected_teams"] == []


def test_truncated_search_without_a_safe_candidate_is_not_reported_as_exhaustive(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = tmp_path / "season"
    _write(root, _tournaments())
    monkeypatch.setattr(move_search, "MAX_EVALUATED_CANDIDATES", 1)
    real = move_search.preview_canonical_operation

    def blocked(*args, **kwargs):
        preview = real(*args, **kwargs)
        preview["verdict"] = {**preview["verdict"], "applicable": False, "status": "blocked", "blockers": ["forced"]}
        return preview

    monkeypatch.setattr(move_search, "preview_canonical_operation", blocked)
    result = search_tournament_moves(_service(root), season=SEASON, tournament_ids=["u10-a", "u10-b"])

    assert result["truncated"] is True and result["safe_candidate_count"] == 0
    assert result["no_applicable_reason"] == "none_applicable_within_evaluation_budget"

    monkeypatch.setattr(move_search, "MAX_EVALUATED_CANDIDATES", 100)
    full = search_tournament_moves(_service(root), season=SEASON, tournament_ids=["u10-a"])
    assert full["complete"] is True and full["no_applicable_reason"] == "no_candidate_passes_gates"
