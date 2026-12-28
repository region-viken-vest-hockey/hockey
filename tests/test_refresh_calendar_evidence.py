from __future__ import annotations

import copy
import dataclasses
import json
from pathlib import Path

import pytest

from tests.calendar_coverage import FIRST_DAY, LAST_DAY, known_calendars
from tournament_scheduler.infrastructure.canonical_calendar_snapshot_archive import (
    load_calendar_snapshot,
)
from tournament_scheduler.pipeline.state import PipelineState, StageName, StageStatus
from tournament_scheduler.season.maintenance import list_findings, repair_options, search
from tournament_scheduler.application.canonical_season.store_facade import (
    SeasonStateError,
    booking_status_report,
    canonical_state_revision,
    confirm_calendar_booking,
    load_decisions,
    load_schedule,
    move_tournament,
    promote_from_stage3,
    refresh_calendars,
    schedule_fingerprint,
    season_baseline_create,
    set_manual_booking_assertion,
)
from tournament_scheduler.testing.reviewed_export import build_problem_from_candidate, write_reviewed_stage4_export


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


def _promote(tmp_path: Path, *, host_club: str = "A") -> Path:
    work_dir = tmp_path / ".pipeline"
    root = tmp_path / "season"
    state = PipelineState(work_dir)
    candidate = _candidate()
    if host_club != "A":
        candidate["tournaments"][0]["host_club"] = host_club
        for team in candidate["tournaments"][0]["teams"]:
            if team["club"] == "A":
                team["club"] = host_club
    state.write_stage(StageName.PLANNING, {"plan": candidate}, status=StageStatus.DONE)
    problem = build_problem_from_candidate(candidate)
    problem["ice_time_minutes"] = {"U10": 120}
    problem["round_length_minutes"] = {"U10": 30}
    problem["parallel_games"] = {"U10": 2}
    problem["rounds_per_tournament"] = {"U10": 3}
    write_reviewed_stage4_export(state, problem=problem)
    promote_from_stage3(work_dir=work_dir, root=root, actor="tester")
    return root


def _patch_refresh_inputs(
    monkeypatch,
    *,
    busy: bool,
    source_url: str = "https://example.test/a.ics",
    source_type: str = "ical",
    sources: list[dict] | None = None,
    source_name: str = "Arena A",
    club: str = "A",
    events_override: list[dict] | None = None,
    calendar_status: str = "known",
) -> None:
    from tournament_scheduler.clubs import registry
    from tournament_scheduler.pipeline import stage1_config, stage2_scraping

    read = calendar_status == "known"
    registered_club = registry.club_for_source_name
    monkeypatch.setattr(
        registry, "club_for_source_name", lambda name: club if name == source_name else registered_club(name)
    )

    def fake_stage1_run(input_path, state, *, strict=True):
        state.write_stage(StageName.CONFIG, {"teams": [], "input_path": str(input_path)}, status=StageStatus.DONE)
        return {}

    def fake_effective_config(state, *, input_path=None):
        if sources is not None:
            return {"sources": sources}
        return {"sources": [{"name": source_name, "type": source_type, "url": source_url}]}

    def fake_stage2_run(config, state, start_date, end_date, **kwargs):
        if events_override is not None:
            events = events_override
        elif busy:
            events = [
                {
                    "date": "12.09.2026",
                    "name": "External booking",
                    "datetime": "2026-09-12T10:00:00",
                    "duration_hours": 2.0,
                }
            ]
        else:
            events = []
        return {
            "sources": [
                {
                    "name": source_name,
                    "type": source_type,
                    "url": source_url,
                    "events": events,
                    "event_count": len(events),
                    "blocked": False,
                    "block_reason": "",
                    "llm_fallback": False,
                    "scrape_timestamp": "2026-08-01T12:00:00+00:00",
                    **({"integrity": {"status": "complete", "observed_start": FIRST_DAY, "observed_end": LAST_DAY}} if read else {}),
                }
            ],
            "events_by_club": {club: events},
            **(known_calendars([club]) if read else {"club_calendar_status": {club: calendar_status}}),
            "blocked": [],
            "empty_sources": [],
            "cached": [],
            "start_date": "2026-09-01",
            "end_date": "2027-04-30",
        }

    monkeypatch.setattr(stage1_config, "run", fake_stage1_run)
    monkeypatch.setattr(stage1_config, "load_effective_config", fake_effective_config)
    monkeypatch.setattr(stage2_scraping, "run", fake_stage2_run)


def test_refresh_calendars_dry_run_does_not_mutate_schedule_or_decisions(tmp_path: Path, monkeypatch) -> None:
    root = _promote(tmp_path)
    _patch_refresh_inputs(monkeypatch, busy=True)
    before_schedule_bytes = (root / "2026-2027" / "schedule.json").read_bytes()
    before_decisions_bytes = (root / "2026-2027" / "decisions.json").read_bytes()

    result = refresh_calendars(season="2026-2027", root=root, input_path="input.xlsx", dry_run=True)

    assert result["dry_run"] is True
    assert result["changed"] is True
    assert result["manual_external_conflict_placements"]
    assert (root / "2026-2027" / "schedule.json").read_bytes() == before_schedule_bytes
    assert (root / "2026-2027" / "decisions.json").read_bytes() == before_decisions_bytes


def test_refresh_calendars_dry_run_projects_per_tournament_consequences_without_mutation(
    tmp_path: Path, monkeypatch
) -> None:
    """A dry run states each affected tournament's consequence before any commit (#869)."""

    root = _promote(tmp_path)
    _patch_refresh_inputs(monkeypatch, busy=True)
    before_schedule_bytes = (root / "2026-2027" / "schedule.json").read_bytes()
    before_decisions_bytes = (root / "2026-2027" / "decisions.json").read_bytes()

    result = refresh_calendars(season="2026-2027", root=root, input_path="input.xlsx", dry_run=True)

    assert "tournament_consequences" in result
    consequence = next(
        row for row in result["tournament_consequences"] if row["tournament_id"] == "u10-a-20260912"
    )
    assert consequence["effective_canonical"] == {"date": "2026-09-12", "start": "10:00", "end": "12:00"}
    assert consequence["fresh_observed_interval"] == {"date": "2026-09-12", "start": "10:00", "end": "12:00"}
    assert consequence["current_bucket"] == "no_calendar_coverage"
    assert consequence["proposed_bucket"] == "unconfirmed_ambiguous"
    assert consequence["action"] == "resolve_candidate"
    assert consequence["proposed_delta"]["status"] == "matches"
    assert (root / "2026-2027" / "schedule.json").read_bytes() == before_schedule_bytes
    assert (root / "2026-2027" / "decisions.json").read_bytes() == before_decisions_bytes


def test_scoped_refresh_scrapes_and_replaces_only_requested_club(
    tmp_path: Path, monkeypatch
) -> None:
    from tournament_scheduler.pipeline import stage1_config, stage2_scraping

    root = _promote(tmp_path, host_club="Kongsberg")
    configured_sources = [
        {"name": "Kongsberg", "type": "outlook", "url": "https://example.test/kongsberg"},
        {"name": "Ringerike", "type": "ical", "url": "https://example.test/ringerike"},
    ]
    scraped_source_names: list[list[str]] = []
    generation = 0

    def fake_stage1_run(input_path, state, *, strict=True):
        state.write_stage(StageName.CONFIG, {"teams": []}, status=StageStatus.DONE)
        return {}

    def fake_effective_config(state, *, input_path=None):
        return {"sources": [dict(source) for source in configured_sources]}

    def fake_stage2_run(config, state, start_date, end_date, **kwargs):
        nonlocal generation
        generation += 1
        names = [source["name"] for source in config["sources"]]
        scraped_source_names.append(names)
        events_by_club = {
            name: [
                {
                    "date": "12.09.2026",
                    "name": f"{name} evidence {generation}",
                    "datetime": f"2026-09-{12 + generation:02d}T10:00:00",
                    "duration_hours": 2.0,
                }
            ]
            for name in names
        }
        return {
            "sources": [
                {
                    **source,
                    "events": events_by_club[source["name"]],
                    "event_count": 1,
                    "blocked": False,
                    "scrape_timestamp": f"2026-08-0{generation}T12:00:00+00:00",
                }
                for source in config["sources"]
            ],
            "events_by_club": events_by_club,
            "club_calendar_status": {name: "known" for name in names},
            "blocked": [],
            "empty_sources": [],
            "start_date": "2026-09-01",
            "end_date": "2027-04-30",
        }

    monkeypatch.setattr(stage1_config, "run", fake_stage1_run)
    monkeypatch.setattr(stage1_config, "load_effective_config", fake_effective_config)
    monkeypatch.setattr(stage2_scraping, "run", fake_stage2_run)

    refresh_calendars(season="2026-2027", root=root, actor="tester")
    before = load_schedule("2026-2027", root=root)
    before_problem = before["verification_context"]["problem"]
    before_evidence = before["verification_context"]["calendar_evidence"]
    ringerike_problem = {
        key: json.loads(json.dumps(value.get("Ringerike")))
        for key, value in _calendar_payload(before_problem).items()
        if key != "unclassified_calendar_events" and isinstance(value, dict)
    }
    ringerike_summary = next(
        dict(source) for source in before_evidence["sources"] if source["name"] == "Ringerike"
    )
    ringerike_policy = next(
        dict(source)
        for source in before_evidence["source_policy"]["sources"]
        if source["name"] == "Ringerike"
    )

    # An unrelated current-workbook change must neither be contacted nor count
    # as source-policy drift during the Kongsberg-only refresh.
    configured_sources[1]["url"] = "https://example.test/unrelated-current-drift"
    preview = refresh_calendars(
        season="2026-2027", root=root, club="kongsberg", dry_run=True
    )
    assert preview["target_club"] == "Kongsberg"
    assert preview.get("refused") is not True
    assert preview["evidence_summary"]["club"] == "Kongsberg"
    assert preview["verification_impact"]["after_violation_count"] >= 0
    assert preview["canonical_state_consequences"] == {
        "will_commit": False,
        "will_advance_revision": False,
        "will_mark_export_stale": False,
        "will_require_fresh_audit": False,
        "schedule_placements_unchanged": True,
        "unrelated_club_evidence_preserved": True,
    }
    reconciliation = preview["planned_tournament_reconciliation"]
    assert reconciliation["clubs"]["Kongsberg"]["count"] == 1
    assert reconciliation["assessment"]["clubs"] == ["Kongsberg"]

    result = refresh_calendars(season="2026-2027", root=root, club="Kongsberg", actor="tester")
    assert scraped_source_names == [
        ["Kongsberg", "Ringerike"],
        ["Kongsberg"],
        ["Kongsberg"],
    ]
    assert result["source_policy_changes"] == []
    after = load_schedule("2026-2027", root=root)
    after_problem = after["verification_context"]["problem"]
    after_evidence = after["verification_context"]["calendar_evidence"]
    assert {
        key: value.get("Ringerike")
        for key, value in _calendar_payload(after_problem).items()
        if key != "unclassified_calendar_events" and isinstance(value, dict)
    } == ringerike_problem
    assert next(
        source for source in after_evidence["sources"] if source["name"] == "Ringerike"
    ) == ringerike_summary
    assert next(
        source
        for source in after_evidence["source_policy"]["sources"]
        if source["name"] == "Ringerike"
    ) == ringerike_policy


def test_scoped_refresh_refuses_only_target_source_policy_drift(
    tmp_path: Path, monkeypatch
) -> None:
    root = _promote(tmp_path)
    sources = [
        {"name": "Kongsberg", "type": "outlook", "url": "https://example.test/old"},
        {"name": "Ringerike", "type": "ical", "url": "https://example.test/ringerike"},
    ]
    _patch_refresh_inputs(
        monkeypatch,
        busy=False,
        sources=sources,
        source_name="Kongsberg",
        club="Kongsberg",
    )
    refresh_calendars(season="2026-2027", root=root, actor="tester")

    sources[0]["url"] = "https://example.test/new"
    preview = refresh_calendars(
        season="2026-2027", root=root, club="Kongsberg", dry_run=True
    )
    assert preview["refused"] is True
    assert preview["target_club"] == "Kongsberg"
    assert preview["source_policy_changes"][0]["fields"]["url"]["after"] == (
        "https://example.test/new"
    )
    with pytest.raises(SeasonStateError, match="source policy changed"):
        refresh_calendars(season="2026-2027", root=root, club="Kongsberg")
    accepted = refresh_calendars(
        season="2026-2027",
        root=root,
        club="Kongsberg",
        allow_source_policy_change=True,
        actor="tester",
    )
    assert accepted["source_policy_changes"] == preview["source_policy_changes"]
    policy = load_schedule("2026-2027", root=root)["verification_context"][
        "calendar_evidence"
    ]["source_policy"]
    urls = {source["name"]: source["url"] for source in policy["sources"]}
    assert urls == {
        "Kongsberg": "https://example.test/new",
        "Ringerike": "https://example.test/ringerike",
    }


def test_scoped_refresh_keeps_missing_source_safety_explicit(
    tmp_path: Path, monkeypatch
) -> None:
    from tournament_scheduler.pipeline import stage2_scraping

    root = _promote(tmp_path)
    _patch_refresh_inputs(
        monkeypatch,
        busy=False,
        sources=[
            {"name": "Kongsberg", "type": "outlook", "url": "https://example.test/k"},
            {"name": "Ringerike", "type": "ical", "url": "https://example.test/r"},
        ],
        source_name="Kongsberg",
        club="Kongsberg",
    )
    refresh_calendars(season="2026-2027", root=root, actor="tester")
    calls: list[tuple[list[str], bool, bool]] = []

    def blocked_stage2(config, state, start_date, end_date, **kwargs):
        names = [source["name"] for source in config["sources"]]
        calls.append((names, kwargs["strict"], kwargs["allow_missing_sources"]))
        if kwargs["strict"]:
            raise RuntimeError("target source blocked")
        return {
            "sources": [
                {
                    **config["sources"][0],
                    "events": [],
                    "event_count": 0,
                    "blocked": True,
                    "scrape_timestamp": "2026-08-02T12:00:00+00:00",
                }
            ],
            "events_by_club": {"Kongsberg": []},
            "club_calendar_status": {"Kongsberg": "unknown"},
            "blocked": ["Kongsberg"],
            "empty_sources": ["Kongsberg"],
        }

    monkeypatch.setattr(stage2_scraping, "run", blocked_stage2)
    with pytest.raises(RuntimeError, match="target source blocked"):
        refresh_calendars(season="2026-2027", root=root, club="Kongsberg")

    result = refresh_calendars(
        season="2026-2027",
        root=root,
        club="Kongsberg",
        allow_missing_sources=True,
        actor="tester",
    )
    assert calls == [
        (["Kongsberg"], True, False),
        (["Kongsberg"], False, True),
    ]
    assert result["blocked_sources"] == ["Kongsberg"]
    assert result["target_club"] == "Kongsberg"


def test_refresh_calendars_updates_only_evidence_and_marks_export_stale(tmp_path: Path, monkeypatch) -> None:
    root = _promote(tmp_path)
    _patch_refresh_inputs(monkeypatch, busy=False)
    before_schedule = load_schedule("2026-2027", root=root)
    before_decisions = load_decisions("2026-2027", root=root)
    before_revision = canonical_state_revision(before_schedule, before_decisions)
    before_plan = json.dumps(before_schedule["plan"], sort_keys=True)

    result = refresh_calendars(season="2026-2027", root=root, input_path="input.xlsx", actor="tester")

    after_schedule = load_schedule("2026-2027", root=root)
    after_decisions = load_decisions("2026-2027", root=root)
    assert json.dumps(after_schedule["plan"], sort_keys=True) == before_plan
    assert schedule_fingerprint(after_schedule["plan"]) == schedule_fingerprint(before_schedule["plan"])
    assert canonical_state_revision(after_schedule, after_decisions) != before_revision
    assert result["calendar_fingerprint"] == after_schedule["verification_context"]["calendar_evidence"]["calendar_fingerprint"]
    assert after_schedule["verification_context"]["calendar_evidence"]["sources"][0]["fingerprint"]
    assert after_decisions["export_state"]["status"] == "stale"
    assert after_decisions["export_state"]["requires_fresh_audit"] is True
    assert after_decisions["history"][-1]["event"] == "refresh_calendar_evidence"


def test_refresh_calendars_new_conflict_is_not_hidden_by_approval(tmp_path: Path, monkeypatch) -> None:
    root = _promote(tmp_path)
    # Simulate a pre-existing approval; a refreshed fixed-busy calendar conflict
    # must still be reported by verification/findings instead of waived.
    decisions_path = root / "2026-2027" / "decisions.json"
    decisions = json.loads(decisions_path.read_text())
    record = decisions["decisions"]["u10-a-20260912"]
    record["status"] = "approved"
    record["placement_locked"] = True
    record["approved_fingerprint"] = "legacy"
    decisions_path.write_text(json.dumps(decisions, ensure_ascii=False, indent=2, sort_keys=True) + "\n")
    _patch_refresh_inputs(monkeypatch, busy=True)

    result = refresh_calendars(season="2026-2027", root=root, input_path="input.xlsx", actor="tester")

    assert result["manual_external_conflict_placements"] == [
        {
            "tournament_id": "u10-a-20260912",
            "host_club": "A",
            "age_group": "U10",
            "date": "2026-09-12",
        }
    ]
    after_decisions = load_decisions("2026-2027", root=root)
    assert after_decisions["decisions"]["u10-a-20260912"]["status"] == "approved"


def test_refresh_calendars_preserves_manual_booking_assertion(tmp_path: Path, monkeypatch) -> None:
    """A calendar refresh must not erase or demote an explicit manual assertion."""

    from tournament_scheduler.booking.calendar_bookings import MANUAL_BOOKING_ASSERTIONS_KEY

    root = _promote(tmp_path)
    set_manual_booking_assertion(
        season="2026-2027",
        root=root,
        tournament_id="u10-a-20260912",
        booking_status="booked",
        actor="booker",
        note="club confirmed by email; public calendar is not maintained",
        reference="email:1",
    )
    before = booking_status_report(season="2026-2027", root=root)
    assert before["tournaments"][0]["status"] == "manually_booked"

    _patch_refresh_inputs(monkeypatch, busy=True)
    refresh_calendars(season="2026-2027", root=root, input_path="input.xlsx", actor="tester")

    decisions = load_decisions("2026-2027", root=root)
    records = decisions[MANUAL_BOOKING_ASSERTIONS_KEY]
    assert [record["status"] for record in records] == ["active"]
    assert records[0]["authority"] == "manual_club_confirmation"
    after = booking_status_report(season="2026-2027", root=root)
    row = after["tournaments"][0]
    assert row["status"] == "manually_booked"
    assert row["authority"] == "manual_club_confirmation"


def _calendar_payload(problem: dict) -> dict:
    return {
        key: problem.get(key)
        for key in (
            "club_busy_dates",
            "club_busy_intervals",
            "club_calendar_status",
            "club_source_integrity",
            "club_source_integrity_details",
            "club_coverage_proven",
            "unclassified_calendar_events",
        )
    }


def test_repeated_dry_runs_have_stable_fingerprints_for_reordered_events(
    tmp_path: Path, monkeypatch
) -> None:
    root = _promote(tmp_path)
    events = [
        {
            "date": "12.09.2026",
            "name": "Booking B",
            "datetime": "2026-09-12T10:00:00",
            "duration_hours": 2.0,
            "location": "Rink 2",
        },
        {
            "date": "12.09.2026",
            "name": "Booking A",
            "datetime": "2026-09-12T10:00:00",
            "duration_hours": 1.0,
            "location": "Rink 1",
        },
    ]
    _patch_refresh_inputs(monkeypatch, busy=True, events_override=events)
    first = refresh_calendars(
        season="2026-2027", root=root, input_path="input.xlsx", dry_run=True
    )

    _patch_refresh_inputs(monkeypatch, busy=True, events_override=list(reversed(events)))
    second = refresh_calendars(
        season="2026-2027", root=root, input_path="input.xlsx", dry_run=True
    )

    assert second["calendar_fingerprint"] == first["calendar_fingerprint"]
    assert second["sources"][0]["fingerprint"] == first["sources"][0]["fingerprint"]

    changed = copy.deepcopy(events)
    changed[0]["name"] = "Materially changed booking"
    _patch_refresh_inputs(monkeypatch, busy=True, events_override=changed)
    third = refresh_calendars(
        season="2026-2027", root=root, input_path="input.xlsx", dry_run=True
    )
    assert third["calendar_fingerprint"] != first["calendar_fingerprint"]
    assert third["sources"][0]["fingerprint"] != first["sources"][0]["fingerprint"]


def test_refresh_records_source_policy_and_is_idempotent_for_unchanged_config(
    tmp_path: Path, monkeypatch
) -> None:
    """A refresh persists the promoted source policy; an unchanged config is not drift."""

    root = _promote(tmp_path)
    _patch_refresh_inputs(monkeypatch, busy=False)
    first = refresh_calendars(season="2026-2027", root=root, input_path="input.xlsx", actor="tester")

    assert first["source_policy_changes"] == []
    evidence = load_schedule("2026-2027", root=root)["verification_context"]["calendar_evidence"]
    assert evidence["source_policy"]["sources"][0]["name"] == "Arena A"
    assert evidence["source_policy_fingerprint"] == first["source_policy_fingerprint"]
    assert evidence["previous_source_policy_fingerprint"] is None

    second = refresh_calendars(season="2026-2027", root=root, input_path="input.xlsx", actor="tester")

    assert second["source_policy_changes"] == []
    assert second["previous_source_policy_fingerprint"] == first["source_policy_fingerprint"]


def test_refresh_refuses_source_policy_drift_without_explicit_opt_in(
    tmp_path: Path, monkeypatch
) -> None:
    """Today's workbook cannot silently change the meaning of promoted evidence."""

    root = _promote(tmp_path)
    _patch_refresh_inputs(monkeypatch, busy=False)
    refresh_calendars(season="2026-2027", root=root, input_path="input.xlsx", actor="tester")

    _patch_refresh_inputs(monkeypatch, busy=False, source_url="https://example.test/CHANGED.ics")
    before_revision = canonical_state_revision(
        load_schedule("2026-2027", root=root), load_decisions("2026-2027", root=root)
    )

    with pytest.raises(SeasonStateError):
        refresh_calendars(season="2026-2027", root=root, input_path="input.xlsx", actor="tester")
    assert (
        canonical_state_revision(
            load_schedule("2026-2027", root=root), load_decisions("2026-2027", root=root)
        )
        == before_revision
    )

    preview = refresh_calendars(season="2026-2027", root=root, input_path="input.xlsx", dry_run=True)
    assert preview["refused"] is True
    assert preview["source_policy_changes"] == [
        {
            "field": "sources",
            "source": "Arena A",
            "change": "modified",
            "fields": {
                "url": {
                    "before": "https://example.test/a.ics",
                    "after": "https://example.test/CHANGED.ics",
                }
            },
        }
    ]
    assert (
        canonical_state_revision(
            load_schedule("2026-2027", root=root), load_decisions("2026-2027", root=root)
        )
        == before_revision
    )

    accepted = refresh_calendars(
        season="2026-2027",
        root=root,
        input_path="input.xlsx",
        actor="tester",
        allow_source_policy_change=True,
    )

    assert accepted["source_policy_changes"] == preview["source_policy_changes"]
    evidence = load_schedule("2026-2027", root=root)["verification_context"]["calendar_evidence"]
    assert evidence["source_policy"]["sources"][0]["url"] == "https://example.test/CHANGED.ics"
    assert evidence["previous_source_policy_fingerprint"] == preview["previous_source_policy_fingerprint"]


def test_refresh_archives_pre_refresh_snapshot_on_first_refresh(tmp_path: Path, monkeypatch) -> None:
    """A pre-`calendar_evidence` season keeps the actual replaced payload, not just a hash."""

    root = _promote(tmp_path)
    before_context = load_schedule("2026-2027", root=root)["verification_context"]
    assert before_context.get("calendar_evidence") is None
    before_payload = _calendar_payload(before_context["problem"])

    _patch_refresh_inputs(monkeypatch, busy=True)
    result = refresh_calendars(season="2026-2027", root=root, input_path="input.xlsx", actor="tester")

    ref = result["previous_snapshot"]
    assert ref["had_prior_calendar_evidence"] is False
    assert ref["had_prior_source_policy"] is False
    snapshot = load_calendar_snapshot("2026-2027", ref, root=root)
    assert snapshot["calendar_payload"] == before_payload
    assert snapshot["calendar_fingerprint"] == result["previous_calendar_fingerprint"]
    assert snapshot["source_policy"] is None
    assert (root / "2026-2027" / ref["path"]).exists()


def test_refresh_drives_findings_repair_search_and_baseline(tmp_path: Path, monkeypatch) -> None:
    """Refreshed evidence feeds findings/repair/search/move and surfaces NEW findings."""

    root = _promote(tmp_path)
    _patch_refresh_inputs(monkeypatch, busy=False)
    refresh_calendars(season="2026-2027", root=root, input_path="input.xlsx", actor="tester")
    season_baseline_create(season="2026-2027", root=root, actor="tester", note="clean baseline")

    clean = list_findings("2026-2027", root=root)
    assert clean["baseline_comparison"]["active"] is True
    assert clean["baseline_comparison"]["ok_to_advance"] is True
    assert "manual_placement:u10-a-20260912" not in {f["finding_id"] for f in clean["findings"]}

    _patch_refresh_inputs(monkeypatch, busy=True)
    refresh_calendars(season="2026-2027", root=root, input_path="input.xlsx", actor="tester")

    after = list_findings("2026-2027", root=root)
    conflict_id = "manual_placement:u10-a-20260912"
    assert conflict_id in {finding["finding_id"] for finding in after["findings"]}
    comparison = after["baseline_comparison"]
    assert comparison["new_count"] >= 1
    assert comparison["ok_to_advance"] is False
    assert any(
        entry["status"] == "NEW" and entry["finding_id"] == conflict_id
        for entry in comparison["entries"]
    )

    options = repair_options("2026-2027", conflict_id, root=root)
    assert options["finding"]["finding_id"] == conflict_id
    search_result = search("2026-2027", conflict_id, root=root, dimensions=("host",))
    assert search_result["finding"]["finding_id"] == conflict_id

    preview = move_tournament(
        season="2026-2027",
        root=root,
        tournament_id="u10-a-20260912",
        start_time="11:00",
        dry_run=True,
        actor="tester",
    )
    moved_conflicts = preview["move_preview"]["verification_result"]["manual_external_conflict_placements"]
    assert any(placement["tournament_id"] == "u10-a-20260912" for placement in moved_conflicts)


def test_calendar_snapshot_archive_fails_closed_on_corruption(tmp_path: Path, monkeypatch) -> None:
    from tournament_scheduler.infrastructure.canonical_calendar_snapshot_archive import (
        CalendarSnapshotArchiveError,
    )

    root = _promote(tmp_path)
    _patch_refresh_inputs(monkeypatch, busy=True)
    result = refresh_calendars(season="2026-2027", root=root, input_path="input.xlsx", actor="tester")

    ref = result["previous_snapshot"]
    archive_path = root / "2026-2027" / ref["path"]
    archive_path.write_text("{not valid json", encoding="utf-8")

    with pytest.raises(CalendarSnapshotArchiveError):
        load_calendar_snapshot("2026-2027", ref, root=root)


def test_refresh_detects_drift_after_zero_source_policy(tmp_path: Path, monkeypatch) -> None:
    """An empty recorded policy is authoritative, not treated as absent."""

    root = _promote(tmp_path)
    _patch_refresh_inputs(monkeypatch, busy=False, sources=[])
    refresh_calendars(
        season="2026-2027",
        root=root,
        input_path="input.xlsx",
        actor="tester",
        allow_missing_sources=True,
    )
    evidence = load_schedule("2026-2027", root=root)["verification_context"]["calendar_evidence"]
    assert evidence["source_policy"]["sources"] == []

    _patch_refresh_inputs(monkeypatch, busy=False)
    preview = refresh_calendars(season="2026-2027", root=root, input_path="input.xlsx", dry_run=True)

    assert preview["refused"] is True
    change = preview["source_policy_changes"][0]
    assert change["change"] == "added"
    assert change["source"] == "Arena A"


def test_refresh_detects_duplicate_source_name_drift(tmp_path: Path, monkeypatch) -> None:
    """A surviving same-name row must not mask an added/removed sibling."""

    root = _promote(tmp_path)
    base = [{"name": "Arena A", "type": "ical", "url": "https://example.test/a.ics"}]
    _patch_refresh_inputs(monkeypatch, busy=False, sources=base)
    refresh_calendars(season="2026-2027", root=root, input_path="input.xlsx", actor="tester")

    duplicate = base + [{"name": "Arena A", "type": "ical", "url": "https://example.test/b.ics"}]
    _patch_refresh_inputs(monkeypatch, busy=False, sources=duplicate)
    preview = refresh_calendars(season="2026-2027", root=root, input_path="input.xlsx", dry_run=True)

    assert preview["refused"] is True
    change = preview["source_policy_changes"][0]
    assert change["change"] == "multiset_changed"
    assert change["before_count"] == 1
    assert change["after_count"] == 2
    assert preview["refusal_reasons"]


def test_refresh_detects_stage2_dispatch_strategy_change(tmp_path: Path, monkeypatch) -> None:
    """A code-owned strategy/engine change is source-policy drift, not silence."""

    from tournament_scheduler.pipeline import scraper_strategies

    root = _promote(tmp_path)
    sources = [{"name": "Jutul", "type": "outlook", "url": "https://example.test/jutul/"}]
    _patch_refresh_inputs(monkeypatch, busy=False, sources=sources, source_name="Jutul")
    first = refresh_calendars(season="2026-2027", root=root, input_path="input.xlsx", actor="tester")

    assert first["source_policy_changes"] == []
    evidence = load_schedule("2026-2027", root=root)["verification_context"]["calendar_evidence"]
    entry = evidence["source_policy"]["sources"][0]
    assert entry["engine"] == "styled_calendar"
    assert entry["deterministic_scraper"] == "styledcalendar"
    assert entry["needs_llm_agent"] is True

    original = scraper_strategies.STRATEGIES["Jutul"]
    monkeypatch.setitem(
        scraper_strategies.STRATEGIES,
        "Jutul",
        dataclasses.replace(original, engine=scraper_strategies.CalendarEngine.OUTLOOK_IFRAME),
    )
    preview = refresh_calendars(season="2026-2027", root=root, input_path="input.xlsx", dry_run=True)

    assert preview["refused"] is True
    change = preview["source_policy_changes"][0]
    assert change["change"] == "modified"
    assert change["fields"]["engine"] == {"before": "styled_calendar", "after": "outlook_iframe"}


def test_load_calendar_snapshot_rejects_mismatched_reference(tmp_path: Path, monkeypatch) -> None:
    """A substituted path/digest must not resolve to valid-looking content."""

    from tournament_scheduler.infrastructure.canonical_calendar_snapshot_archive import (
        CalendarSnapshotArchiveError,
    )

    root = _promote(tmp_path)
    _patch_refresh_inputs(monkeypatch, busy=True)
    result = refresh_calendars(season="2026-2027", root=root, input_path="input.xlsx", actor="tester")
    ref = result["previous_snapshot"]

    with pytest.raises(CalendarSnapshotArchiveError):
        load_calendar_snapshot("2026-2027", {**ref, "sha256": "not-a-digest"}, root=root)
    with pytest.raises(CalendarSnapshotArchiveError):
        load_calendar_snapshot(
            "2026-2027",
            {**ref, "path": f"evidence/calendar/{'0' * 64}.json"},
            root=root,
        )


def test_refresh_legacy_duplicate_source_name_policy_has_no_false_drift(
    tmp_path: Path, monkeypatch
) -> None:
    """A legacy name/type/url-only duplicate-name policy compares on those fields."""

    root = _promote(tmp_path)
    legacy_sources = [
        {"name": "Arena A", "type": "ical", "url": "https://example.test/a.ics"},
        {"name": "Arena A", "type": "ical", "url": "https://example.test/b.ics"},
    ]
    schedule_path = root / "2026-2027" / "schedule.json"
    schedule = json.loads(schedule_path.read_text(encoding="utf-8"))
    schedule["verification_context"]["calendar_evidence"] = {
        "schema_version": 1,
        "sources": legacy_sources,
    }
    schedule_path.write_text(
        json.dumps(schedule, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )

    _patch_refresh_inputs(monkeypatch, busy=False, sources=legacy_sources)
    result = refresh_calendars(season="2026-2027", root=root, input_path="input.xlsx", actor="tester")

    assert result["source_policy_changes"] == []
    evidence = load_schedule("2026-2027", root=root)["verification_context"]["calendar_evidence"]
    # The current entries carry extra registry fields; the persisted policy now
    # pins them for the next refresh.
    assert evidence["source_policy"]["sources"][0]["club"] is None


def test_refresh_reconciles_kongsberg_planned_tournament_without_confirmation(
    tmp_path: Path, monkeypatch
) -> None:
    """#467: a refresh must independently classify Kongsberg-hosted placements, not just rescrape."""

    root = _promote(tmp_path, host_club="Kongsberg")
    _patch_refresh_inputs(
        monkeypatch, busy=False, source_name="Kongsberg ishall", club="Kongsberg"
    )

    result = refresh_calendars(season="2026-2027", root=root, input_path="input.xlsx", actor="tester")

    reconciliation = result["planned_tournament_reconciliation"]["clubs"]["Kongsberg"]
    assert reconciliation["count"] == 1
    assert reconciliation["requires_review_count"] == 1
    assert reconciliation["classified"][0]["tournament_id"] == "u10-a-20260912"
    assert reconciliation["classified"][0]["status"] == "ambiguous"
    assert reconciliation["classified"][0]["reason"] == "no_covering_event_for_current_slot"
    assert reconciliation["classified"][0]["manual_conflict"] is False
    assert result["planned_tournament_reconciliation"]["assessment"] is not None

    evidence = load_schedule("2026-2027", root=root)["verification_context"]["calendar_evidence"]
    assert evidence["planned_tournament_reconciliation"]["clubs"]["Kongsberg"]["count"] == 1
    # Evidence-only: the reconciliation must never itself write booking decisions.
    decisions = load_decisions("2026-2027", root=root)
    assert "tournament_booking_evidence" not in decisions
    assert decisions["decisions"]["u10-a-20260912"]["status"] != "approved"


def test_refresh_reconciles_ringerike_planned_tournament_without_confirmation(
    tmp_path: Path, monkeypatch
) -> None:
    """The #467 automatic reconciliation covers Ringerike as well as Kongsberg."""

    root = _promote(tmp_path, host_club="Ringerike")
    _patch_refresh_inputs(
        monkeypatch, busy=False, source_name="Ringerike ishall", club="Ringerike"
    )

    result = refresh_calendars(season="2026-2027", root=root, input_path="input.xlsx", actor="tester")

    reconciliation = result["planned_tournament_reconciliation"]["clubs"]["Ringerike"]
    assert reconciliation["count"] == 1
    assert reconciliation["requires_review_count"] == 1
    assert reconciliation["classified"][0]["status"] == "ambiguous"
    assert reconciliation["classified"][0]["reason"] == "no_covering_event_for_current_slot"
    assert "Kongsberg" not in result["planned_tournament_reconciliation"]["clubs"]


def test_refresh_reconciles_kongsberg_planned_tournament_with_overlapping_event(
    tmp_path: Path, monkeypatch
) -> None:
    """A single overlapping event is surfaced as ambiguous, requiring explicit confirmation."""

    root = _promote(tmp_path, host_club="Kongsberg")
    _patch_refresh_inputs(
        monkeypatch, busy=True, source_name="Kongsberg ishall", club="Kongsberg"
    )

    result = refresh_calendars(season="2026-2027", root=root, input_path="input.xlsx", actor="tester")

    reconciliation = result["planned_tournament_reconciliation"]["clubs"]["Kongsberg"]
    assert reconciliation["requires_review_count"] == 1
    assert reconciliation["classified"][0]["reason"] == "single_overlapping_event_requires_confirmation"


def test_refresh_reconciles_kongsberg_planned_tournament_with_valid_association(
    tmp_path: Path, monkeypatch
) -> None:
    """An explicit, still-matching calendar association is reported confirmed_booked, no review needed."""

    root = _promote(tmp_path, host_club="Kongsberg")
    _patch_refresh_inputs(
        monkeypatch, busy=True, source_name="Kongsberg ishall", club="Kongsberg"
    )
    first = refresh_calendars(season="2026-2027", root=root, input_path="input.xlsx", actor="tester")
    event_fingerprint = first["planned_tournament_reconciliation"]["clubs"]["Kongsberg"]["classified"][0][
        "event_fingerprint"
    ]
    confirm_calendar_booking(
        season="2026-2027",
        root=root,
        event_fingerprint=event_fingerprint,
        tournament_id="u10-a-20260912",
        actor="tester",
        note="Matched to host calendar booking",
    )

    result = refresh_calendars(season="2026-2027", root=root, input_path="input.xlsx", actor="tester")

    reconciliation = result["planned_tournament_reconciliation"]["clubs"]["Kongsberg"]
    assert reconciliation["classified"][0]["status"] == "confirmed_booked"
    assert reconciliation["classified"][0]["manual_conflict"] is False
    assert reconciliation["requires_review_count"] == 0


def test_refresh_flags_review_when_manual_assertion_conflicts_with_valid_association(
    tmp_path: Path, monkeypatch
) -> None:
    """#467 P1: a manually_not_booked assertion must not be hidden by a still-valid association."""

    root = _promote(tmp_path, host_club="Kongsberg")
    _patch_refresh_inputs(
        monkeypatch, busy=True, source_name="Kongsberg ishall", club="Kongsberg"
    )
    first = refresh_calendars(season="2026-2027", root=root, input_path="input.xlsx", actor="tester")
    event_fingerprint = first["planned_tournament_reconciliation"]["clubs"]["Kongsberg"]["classified"][0][
        "event_fingerprint"
    ]
    confirm_calendar_booking(
        season="2026-2027",
        root=root,
        event_fingerprint=event_fingerprint,
        tournament_id="u10-a-20260912",
        actor="tester",
        note="Matched to host calendar booking",
    )
    set_manual_booking_assertion(
        season="2026-2027",
        root=root,
        tournament_id="u10-a-20260912",
        booking_status="not-booked",
        actor="clubrep",
        note="club says the slot was released after all",
        reference="email:2",
    )

    result = refresh_calendars(season="2026-2027", root=root, input_path="input.xlsx", actor="tester")

    reconciliation = result["planned_tournament_reconciliation"]["clubs"]["Kongsberg"]
    row = reconciliation["classified"][0]
    # The calendar-only classification still finds the still-valid association...
    assert row["status"] == "confirmed_booked"
    # ...but the composite reconciliation must not let that hide the conflict.
    assert row["manual_conflict"] is True
    assert reconciliation["requires_review_count"] == 1


def test_refresh_flags_review_when_confirmed_association_survives_degraded_source(
    tmp_path: Path, monkeypatch
) -> None:
    """#467 P1 (round 2): a valid association must not hide a degraded source.

    `_classify_club_calendar_bookings` checks an existing association before the
    club's calendar-status trust gate, so a previously confirmed event stays
    `confirmed_booked` even when the latest scrape for that club has degraded to
    `source_review_required`/untrusted. The booking authority must be
    preserved, but the degraded source must still surface as its own review
    concern instead of a fully green row.
    """

    root = _promote(tmp_path, host_club="Kongsberg")
    _patch_refresh_inputs(
        monkeypatch, busy=True, source_name="Kongsberg ishall", club="Kongsberg"
    )
    first = refresh_calendars(season="2026-2027", root=root, input_path="input.xlsx", actor="tester")
    event_fingerprint = first["planned_tournament_reconciliation"]["clubs"]["Kongsberg"]["classified"][0][
        "event_fingerprint"
    ]
    confirm_calendar_booking(
        season="2026-2027",
        root=root,
        event_fingerprint=event_fingerprint,
        tournament_id="u10-a-20260912",
        actor="tester",
        note="Matched to host calendar booking",
    )

    # The same event survives the next scrape (so the association still
    # resolves), but this refresh's source for the club is now degraded.
    _patch_refresh_inputs(
        monkeypatch,
        busy=True,
        source_name="Kongsberg ishall",
        club="Kongsberg",
        calendar_status="source_review_required",
    )

    result = refresh_calendars(season="2026-2027", root=root, input_path="input.xlsx", actor="tester")

    reconciliation = result["planned_tournament_reconciliation"]["clubs"]["Kongsberg"]
    row = reconciliation["classified"][0]
    # The booking authority is preserved...
    assert row["status"] == "confirmed_booked"
    # ...but the degraded source must still require review.
    assert row["source_integrity_concern"] is True
    assert row["source_status"] == "source_review_required"
    assert reconciliation["requires_review_count"] == 1


def test_refresh_assessment_binds_to_the_actually_committed_revision(
    tmp_path: Path, monkeypatch
) -> None:
    """#467 P2 (round 2): the persisted crosswalk must not claim a stale revision.

    `booking_assessment()` promises its `canonical_state_revision` field is the
    exact revision a caller can reproduce the report against. Embedding the
    assessment inside the committed `calendar_evidence` would be circular (the
    commit recomputes the canonical revision from that very content), so the
    refresh must compute it against the revision that is actually current once
    the call returns: the committed revision for a live refresh, and
    `before_revision` (unchanged, since nothing is written) for a dry run.
    """

    root = _promote(tmp_path, host_club="Kongsberg")
    _patch_refresh_inputs(monkeypatch, busy=False, source_name="Kongsberg ishall", club="Kongsberg")

    live = refresh_calendars(season="2026-2027", root=root, input_path="input.xlsx", actor="tester")
    live_assessment = live["planned_tournament_reconciliation"]["assessment"]
    assert live_assessment["canonical_state_revision"] == live["canonical_state_revision"]

    # The persisted evidence must not embed the (revision-bound, immediately
    # stale) assessment at all -- only the deterministic per-club classification.
    evidence = load_schedule("2026-2027", root=root)["verification_context"]["calendar_evidence"]
    assert "assessment" not in evidence["planned_tournament_reconciliation"]
    assert set(evidence["planned_tournament_reconciliation"].keys()) == {"clubs"}

    preview = refresh_calendars(season="2026-2027", root=root, input_path="input.xlsx", dry_run=True)
    preview_assessment = preview["planned_tournament_reconciliation"]["assessment"]
    current_revision = canonical_state_revision(
        load_schedule("2026-2027", root=root), load_decisions("2026-2027", root=root)
    )
    assert preview_assessment["canonical_state_revision"] == current_revision == preview["canonical_state_revision"]


def test_refresh_surfaces_full_brp_message_in_reconciliation_assessment(
    tmp_path: Path, monkeypatch
) -> None:
    """#704: scoped refresh must expose BRP descriptive identity to the operator."""

    root = _promote(tmp_path, host_club="Skien")
    descriptive = "Skien Ishockeyklubb - U10: Skien, Jar Blå, Frisk Asker Orange 10:00-12:00"
    event = {
        "date": "12.09.2026",
        "name": descriptive,
        "datetime": "2026-09-12T10:00:00",
        "duration_hours": 2.0,
        "duration_minutes": 120,
        "location": "Ishockey - bane 1 + Ishockey - bane 2",
        "resources": [
            {"id": "362", "label": "Ishockey - bane 1"},
            {"id": "363", "label": "Ishockey - bane 2"},
        ],
        "order_id": "1194498",
    }
    _patch_refresh_inputs(
        monkeypatch,
        busy=False,
        source_name="Skien",
        source_type="brp_exigo",
        source_url="https://skien.example.test/ishallen",
        club="Skien",
        events_override=[event],
    )

    result = refresh_calendars(
        season="2026-2027",
        root=root,
        input_path="input.xlsx",
        actor="tester",
        club="Skien",
    )

    assessment = result["planned_tournament_reconciliation"]["assessment"]
    row = next(row for row in assessment["tournaments"] if row["tournament_id"] == "u10-a-20260912")
    assert row["candidates"][0]["title"] == descriptive
    assert "event_title_age_group_matches" in row["candidates"][0]["evidence"]
    persisted = load_schedule("2026-2027", root=root)["verification_context"]["problem"]
    assert persisted["club_busy_intervals"]["Skien"][0]["calendar_event"] == descriptive
    assert persisted["club_busy_intervals"]["Skien"][0]["order_id"] == "1194498"


def test_refresh_reconciles_kongsberg_moved_booking_via_assessment_crosswalk(
    tmp_path: Path, monkeypatch
) -> None:
    """#467 P2: a booking moved to a non-overlapping slot must not read like a plain absence."""

    root = _promote(tmp_path, host_club="Kongsberg")
    moved_event = [
        {
            "date": "12.09.2026",
            "name": "External booking",
            "datetime": "2026-09-12T18:00:00",
            "duration_hours": 2.0,
        }
    ]
    _patch_refresh_inputs(
        monkeypatch,
        busy=False,
        source_name="Kongsberg ishall",
        club="Kongsberg",
        events_override=moved_event,
    )

    result = refresh_calendars(season="2026-2027", root=root, input_path="input.xlsx", actor="tester")

    reconciliation = result["planned_tournament_reconciliation"]["clubs"]["Kongsberg"]
    # The simple overlap classifier alone cannot distinguish this from a real absence.
    assert reconciliation["classified"][0]["reason"] == "no_covering_event_for_current_slot"

    assessment = result["planned_tournament_reconciliation"]["assessment"]
    row = next(row for row in assessment["tournaments"] if row["tournament_id"] == "u10-a-20260912")
    assert row["classification"] == "proposed_changed_slot"
    assert row["candidate_count"] >= 1


def test_refresh_reconciles_kongsberg_planned_tournament_with_untrusted_source(
    tmp_path: Path, monkeypatch
) -> None:
    """An unavailable/partial source must be reported not_checkable, never a negative claim."""

    root = _promote(tmp_path, host_club="Kongsberg")
    _patch_refresh_inputs(
        monkeypatch,
        busy=False,
        source_name="Kongsberg ishall",
        club="Kongsberg",
        calendar_status="source_review_required",
    )

    result = refresh_calendars(season="2026-2027", root=root, input_path="input.xlsx", actor="tester")

    reconciliation = result["planned_tournament_reconciliation"]["clubs"]["Kongsberg"]
    assert reconciliation["classified"][0]["status"] == "not_checkable"
    assert reconciliation["requires_review_count"] == 1


def test_refresh_does_not_reconcile_unrelated_clubs(tmp_path: Path, monkeypatch) -> None:
    """The automatic #467 reconciliation is scoped to Kongsberg/Ringerike, not every club."""

    root = _promote(tmp_path)  # host_club defaults to "A"
    _patch_refresh_inputs(monkeypatch, busy=False)

    result = refresh_calendars(season="2026-2027", root=root, input_path="input.xlsx", actor="tester")

    assert result["planned_tournament_reconciliation"] == {"clubs": {}, "assessment": None}


def test_refresh_archive_survives_interleaved_writer(tmp_path: Path, monkeypatch) -> None:
    """The pre-refresh archive is installed in the same atomic swap as the reference."""

    from tournament_scheduler.application.canonical_season import lifecycle

    root = _promote(tmp_path)
    _patch_refresh_inputs(monkeypatch, busy=True)

    original_commit = lifecycle._commit

    def interfering_commit(service, snapshot, **kwargs):
        # Simulate another canonical writer swapping the season directory after a
        # standalone archive write but before this commit, dropping the file.
        archive_dir = root / "2026-2027" / "evidence" / "calendar"
        if archive_dir.is_dir():
            for archive_file in archive_dir.glob("*.json"):
                archive_file.unlink()
        return original_commit(service, snapshot, **kwargs)

    monkeypatch.setattr(lifecycle, "_commit", interfering_commit)
    result = refresh_calendars(season="2026-2027", root=root, input_path="input.xlsx", actor="tester")

    snapshot = load_calendar_snapshot("2026-2027", result["previous_snapshot"], root=root)
    assert snapshot["calendar_fingerprint"] == result["previous_calendar_fingerprint"]
    assert (root / "2026-2027" / result["previous_snapshot"]["path"]).exists()


def test_refresh_stores_and_archives_no_private_name(tmp_path: Path, monkeypatch) -> None:
    """Also when the evidence it replaces was stored before titles were cleaned."""

    from tournament_scheduler.application.canonical_season.calendars import refresh
    from tournament_scheduler.pipeline import stage3_helpers

    root = _promote(tmp_path)
    event = {"date": "12.09.2026", "datetime": "2026-09-12T10:00:00", "duration_hours": 2.0}
    _patch_refresh_inputs(monkeypatch, busy=True, events_override=[{**event, "name": "Bursdag Testine Eksempelsen"}])
    with monkeypatch.context() as before_cleaning:
        before_cleaning.setattr(stage3_helpers, "public_title", str)
        before_cleaning.setattr(refresh, "with_public_titles", dict)
        refresh_calendars(season="2026-2027", root=root, input_path="input.xlsx", actor="tester")
    assert "Testine" in json.dumps(load_schedule("2026-2027", root=root))

    result = refresh_calendars(season="2026-2027", root=root, input_path="input.xlsx", actor="tester")

    archived = load_calendar_snapshot("2026-2027", result["previous_snapshot"], root=root)
    for stored in (load_schedule("2026-2027", root=root), archived):
        assert "Bursdag [skjult]" in json.dumps(stored)
        assert "Testine" not in json.dumps(stored)
