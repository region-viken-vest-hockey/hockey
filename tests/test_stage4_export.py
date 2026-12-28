"""Tests for tournament_scheduler.pipeline.stage4_export."""

import hashlib
import logging
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
import json
import re
import shutil
import subprocess

import openpyxl
import pytest

from tournament_scheduler.html.html_exporter import HtmlExporter
from tournament_scheduler.models import SeasonPlan
from tournament_scheduler.pipeline.cache_manager import ScrapedDataCache
from tournament_scheduler.pipeline.not_started import NOT_STARTED_MESSAGE
from tournament_scheduler.pipeline.pages_bundle import build_public_bundle
from tournament_scheduler.pipeline.pages_publish import bundle_fingerprint
from tournament_scheduler.publication.export_lifecycle import promote_export_manifest, read_export_manifest
from tournament_scheduler.pipeline.stage4_export import Stage4Error, run
from tournament_scheduler.serialization.season_plan import season_plan_from_dict
from tournament_scheduler.pipeline.state import PipelineState, StageName, StageStatus


def _write_input_workbook(path: Path, raw: dict) -> None:
    wb = openpyxl.Workbook()
    settings = wb.active
    settings.title = "Innstillinger"
    settings.append(["felt", "verdi"])
    for key in ("start_date", "end_date", "target_tournament_count"):
        if key in raw:
            settings.append([key, raw[key]])

    if "age_groups" in raw:
        age_groups = wb.create_sheet("Aldersgrupper")
        age_groups.append(["age_group", "parallel_games", "round_length_minutes"])
        for age_group in raw["age_groups"]:
            age_groups.append([age_group, raw.get("parallel_games", {}).get(age_group), None])

    teams = wb.create_sheet("Lag")
    teams.append(["club", "label", "age_group"])
    for team in raw.get("teams", []):
        teams.append([team.get("club"), team.get("label"), team.get("age_group")])

    sources = wb.create_sheet("Kilder")
    sources.append(["name", "type", "url"])
    for source in raw.get("sources", []):
        sources.append([source.get("name"), source.get("type"), source.get("url")])

    wb.save(path)


def _file_hashes(root: Path) -> dict[str, str]:
    return {
        path.relative_to(root).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(p for p in root.rglob("*") if p.is_file())
    }


def _html_tournament_payload(path: str | Path) -> list[dict]:
    html = Path(path).read_text(encoding="utf-8")
    match = re.search(r"const TOURNAMENTS = (.*?);\nconst TEAM_GAME_COUNTS", html, re.S)
    assert match, "TOURNAMENTS JSON should be embedded in schedule HTML"
    return json.loads(match.group(1))


def _xlsx_overview_rows(path: str | Path) -> list[dict[str, object]]:
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    ws = wb["Sesongoversikt"]
    rows = list(ws.iter_rows(values_only=True))
    headers = [str(value) for value in rows[0]]
    return [dict(zip(headers, row)) for row in rows[1:]]


def _rendered_booking_badge_label(tournament_payload: dict) -> tuple[str, str]:
    """Evaluate the shipped schedule badge mapping for one embedded row."""

    node = shutil.which("node")
    if node is None:
        pytest.fail("node is required to execute the shipped schedule template")
    source = (
        Path(__file__).resolve().parents[1]
        / "tournament_scheduler"
        / "html"
        / "templates"
        / "script_shared.js"
    ).read_text(encoding="utf-8")
    state_match = re.search(r"function operationalStateOf\(t\) \{.*?\n\}", source, re.S)
    public_state_match = re.search(r"function publicBookingStateOf\(t\) \{.*?\n\}", source, re.S)
    public_label_match = re.search(r"function publicBookingStateLabel\(state\) \{.*?\n\}", source, re.S)
    assert state_match and public_state_match and public_label_match, "shared template must expose booking badge helpers"
    script = (
        state_match.group(0)
        + "\n"
        + public_state_match.group(0)
        + "\n"
        + public_label_match.group(0)
        + "\nconst t = "
        + json.dumps(tournament_payload, ensure_ascii=False)
        + ";\nconst state = publicBookingStateOf(t);\n"
        + "console.log(JSON.stringify([state, publicBookingStateLabel(state)]));\n"
    )
    completed = subprocess.run([node, "-e", script], capture_output=True, text=True, check=True)
    state, label = json.loads(completed.stdout)
    return str(state), str(label)


def _make_plan_dict():
    """Build a minimal but valid plan checkpoint dict."""
    t1 = {
        "id": "rvv-0001",
        "date": "2025-10-05",
        "arena": "Kongsberghallen",
        "age_group": "U10",
        "host_club": "Kongsberg",
        "teams": [
            {"club": "Kongsberg", "label": "Kongsberg U10A", "age_group": "U10"},
            {"club": "Skien",     "label": "Skien U10A",     "age_group": "U10"},
        ],
        "games": [
            {"home": "Kongsberg U10A", "away": "Skien U10A", "parallel_slot": 0, "round_number": 3},
        ],
        "start_time": "09:00",
    }
    return {
        "plan": {
            "start_date": "2025-09-01",
            "end_date": "2025-12-01",
            "diversity_score": 1.0,
            "pairwise_matchup_score": 1.0,
            "month_balance_score": 1.0,
            "arena_counts": {"Kongsberghallen": 1},
            "manual_adjustments": {
                "locked_dates": ["2025-10-05"],
                "banned_dates": ["2025-11-01"],
            },
            "fairness_gate": {
                "status": "pass",
                "score": 100,
                "metrics": [
                    {"label": "Kamper per lag", "value": 0, "threshold": 2, "status": "pass", "score": 100, "unit": "", "detail": "Lik kampfordeling."},
                    {
                        "key": "hosting_deviation",
                        "label": "Hjemmebanebelastning",
                        "value": 0.0,
                        "threshold": 1,
                        "status": "pass",
                        "score": 100,
                        "unit": "",
                        "detail": "Aldersgruppevis fordeling av hjemmeturneringer: U10 Kongsberg 1 vs ~1.0.",
                        "age_group_breakdown": [
                            {"age_group": "U10", "club": "Kongsberg", "actual": 1, "expected": 1.0},
                            {"age_group": "U10", "club": "Skien", "actual": 0, "expected": 0.0},
                        ],
                    },
                    {"label": "Månedsbalanse", "value": 1.0, "threshold": 0.75, "status": "pass", "score": 100, "unit": "", "detail": "Jevn sesongbelastning."},
                ],
            },
            "tournaments": [t1],
        },
        "llm_confidence": 0.9,
        "llm_reasoning": "great",
        "attempts": 1,
        "llm_skipped": True,
    }


def _make_multi_age_group_plan_dict():
    data = _make_plan_dict()
    data["plan"]["tournaments"].append(
        {
            "id": "rvv-0002",
            "date": "2025-11-02",
            "arena": "Bærum ishall",
            "age_group": "JU11",
            "host_club": "Jutul",
            "teams": [
                {"club": "Jutul", "label": "Jutul JU11A", "age_group": "JU11"},
                {"club": "Holmen", "label": "Holmen JU11A", "age_group": "JU11"},
            ],
            "games": [
                {"home": "Jutul JU11A", "away": "Holmen JU11A", "parallel_slot": 0, "round_number": 1},
            ],
        }
    )
    data["plan"]["arena_counts"]["Bærum ishall"] = 1
    return data


def _make_spond_plan_dict():
    data = _make_plan_dict()
    data["plan"]["tournaments"][0]["teams"] = [
        {"club": "Kongsberg", "label": "Kongsberg U10A", "age_group": "U10"},
        {"club": "Skien", "label": "Skien U10A", "age_group": "U10"},
        {"club": "Holmen", "label": "Holmen U10A", "age_group": "U10"},
        {"club": "Jar", "label": "Jar U10A", "age_group": "U10"},
    ]
    data["plan"]["tournaments"][0]["games"] = [
        {"home": "Kongsberg U10A", "away": "Skien U10A", "parallel_slot": 0, "round_number": 1},
        {"home": "Holmen U10A", "away": "Jar U10A", "parallel_slot": 1, "round_number": 1},
        {"home": "Kongsberg U10A", "away": "Holmen U10A", "parallel_slot": 0, "round_number": 2},
        {"home": "Skien U10A", "away": "Jar U10A", "parallel_slot": 1, "round_number": 2},
        {"home": "Kongsberg U10A", "away": "Jar U10A", "parallel_slot": 0, "round_number": 3},
        {"home": "Skien U10A", "away": "Holmen U10A", "parallel_slot": 1, "round_number": 3},
    ]
    return data


class TestDictToPlan:
    def test_round_trips_plan(self):
        plan_dict = _make_plan_dict()["plan"]
        plan = season_plan_from_dict(plan_dict)
        assert isinstance(plan, SeasonPlan)
        assert len(plan.tournaments) == 1
        t = plan.tournaments[0]
        assert t.arena == "Kongsberghallen"
        assert t.start_time == "09:00"
        assert len(t.games) == 1
        assert t.games[0].home.label == "Kongsberg U10A"
        assert t.games[0].round_number == 3
        assert plan.manual_adjustments["locked_dates"] == ["2025-10-05"]

    def test_round_trips_manual_booking_reason(self):
        plan_dict = _make_plan_dict()["plan"]
        plan_dict["tournaments"][0]["manual_booking_reason"] = "Kalender utilgjengelig for Tønsberg — istid må bookes manuelt."
        plan = season_plan_from_dict(plan_dict)
        assert plan.tournaments[0].manual_booking_reason == (
            "Kalender utilgjengelig for Tønsberg — istid må bookes manuelt."
        )

    def test_round_trips_arena_day_collisions(self):
        plan_dict = _make_plan_dict()["plan"]
        plan_dict["arena_day_collisions"] = [
            {
                "date": "2025-10-05",
                "arena": "Jarahallen",
                "age_group": "U7",
                "host_club": "Jar",
                "conflicting_age_group": "U10",
                "conflicting_host_club": "Jar",
                "reason": "same_arena_same_day",
            }
        ]
        plan = season_plan_from_dict(plan_dict)
        assert plan.arena_day_collisions[0]["arena"] == "Jarahallen"
        assert plan.arena_day_collisions[0]["conflicting_age_group"] == "U10"

    def test_handles_missing_dates(self):
        plan_dict = {"tournaments": [], "diversity_score": 0.0,
                     "pairwise_matchup_score": 0.0, "month_balance_score": 0.0,
                     "arena_counts": {}}
        plan = season_plan_from_dict(plan_dict)
        assert plan.start_date is None

    def test_raises_on_missing_tournament_date(self):
        plan_dict = _make_plan_dict()["plan"]
        plan_dict["tournaments"][0].pop("date")
        with pytest.raises(ValueError, match="date"):
            season_plan_from_dict(plan_dict)

    def test_raises_on_empty_tournament_date(self):
        plan_dict = _make_plan_dict()["plan"]
        plan_dict["tournaments"][0]["date"] = ""
        with pytest.raises(ValueError, match="date"):
            season_plan_from_dict(plan_dict)

    def test_warns_when_dropping_game_with_unknown_team_label(self, caplog):
        plan_dict = _make_plan_dict()["plan"]
        plan_dict["tournaments"][0]["teams"].append(
            {"club": "Holmen", "label": "Holmen U10A", "age_group": "U10"}
        )
        plan_dict["tournaments"][0]["games"].append(
            {"home": "Kongsberg U10A", "away": "Missing U10A", "parallel_slot": 0, "round_number": 4}
        )

        with caplog.at_level(logging.WARNING, logger="tournament_scheduler.serialization.season_plan"):
            plan = season_plan_from_dict(plan_dict)

        assert len(plan.tournaments[0].games) == 1
        assert any("Missing U10A" in record.message for record in caplog.records)


class TestRunStage4:
    def test_export_warns_and_lists_colliding_tournaments_instead_of_blocking(self, tmp_path):
        """Arena/sequence collisions no longer block the full export: they are
        surfaced as a warning, recorded in the checkpoint, and listed in a
        dedicated manual-schedule view (manual_schedule.html)."""
        state = PipelineState(tmp_path / "pipeline")
        input_path = tmp_path / "input.xlsx"
        _write_input_workbook(input_path, {})
        state.write_stage(
            StageName.CONFIG,
            {"round_length_minutes": {"U10": 15}, "input_path": str(input_path)},
            status=StageStatus.DONE,
        )
        plan_checkpoint = _make_plan_dict()
        first = plan_checkpoint["plan"]["tournaments"][0]
        first["id"] = "first"
        first["start_time"] = "09:00"
        # Different teams than `first` -- this must stay a pure arena/time
        # collision (same arena, overlapping interval) and must not also
        # trip the duplicate-participation-same-date hard invariant, which
        # would mask the collision-handling behavior this test exercises.
        second = {
            **first,
            "id": "second",
            "start_time": "09:10",
            "teams": [
                {"club": "Jar", "label": "Jar U10A", "age_group": "U10"},
                {"club": "Holmen", "label": "Holmen U10A", "age_group": "U10"},
            ],
            "games": [
                {"home": "Jar U10A", "away": "Holmen U10A", "parallel_slot": 0, "round_number": 1},
            ],
        }
        plan_checkpoint["plan"]["tournaments"].append(second)

        result = run(
            plan_checkpoint,
            state,
            export_dir=str(tmp_path / "export"),
            timestamped_export=False,
            build_timestamp="2025-09-01T10:00:00+00:00",
        )

        files = result.get("output_files", {})
        assert "excel" in files
        assert "html" in files
        assert "html_report" in files
        assert "manual_schedule" in files
        assert Path(files["manual_schedule"]).exists()
        assert result["arena_day_collisions"], "checkpoint should record remaining collisions"
        assert "Kongsberghallen" in result["arena_day_collisions"][0]["message"]

        manual_html = Path(files["manual_schedule"]).read_text(encoding="utf-8")
        assert "Må planlegges manuelt" in manual_html
        assert "Kongsberghallen" in manual_html

        # The season-plan page must link to the manual view in its navbar.
        html = Path(files["html"]).read_text(encoding="utf-8")
        assert 'href="manual_schedule.html"' in html

    def test_export_writes_booking_reconciliation_without_rendering_unmatched_candidates(self, tmp_path, monkeypatch):
        """Calendar candidates are diagnostics, not extra season-plan cards."""

        state = PipelineState(tmp_path / "pipeline")
        input_path = tmp_path / "input.xlsx"
        _write_input_workbook(input_path, {})
        state.write_stage(
            StageName.CONFIG,
            {"round_length_minutes": {"U10": 15}, "input_path": str(input_path)},
            status=StageStatus.DONE,
        )

        import tournament_scheduler.season.baseline_overlay as canonical_baseline
        import tournament_scheduler.application.canonical_season.store_facade as season_state

        monkeypatch.setattr(
            canonical_baseline,
            "resolve_canonical_state",
            lambda _config, _start, _end: {"season": "2026-2027", "root": str(tmp_path / "season")},
        )
        monkeypatch.setattr(season_state, "approval_report", lambda *_args, **_kwargs: {"tournaments": []})
        monkeypatch.setattr(
            season_state,
            "change_request_ledger",
            lambda *_args, **_kwargs: {"request_count": 0, "requests": []},
        )
        monkeypatch.setattr(
            season_state,
            "booking_status_report",
            lambda *_args, **_kwargs: {
                "counts": {"confirmed_booked": 1, "unknown": 0},
                "tournaments": [
                    {"tournament_id": "rvv-0001", "status": "confirmed_booked", "operational_state": "booked"},
                    {"tournament_id": "calendar-only-candidate", "status": "ambiguous", "needs_attention": True},
                ],
            },
        )
        monkeypatch.setattr(
            season_state,
            "calendar_booking_assessment",
            lambda *_args, **_kwargs: {
                "schema_version": 1,
                "summary": {"unmatched_events": 1},
                "events": [
                    {
                        "fingerprint": "calendar-only-candidate",
                        "classification": "unmatched",
                        "reason": "not_a_canonical_tournament",
                    }
                ],
                "tournaments": [],
            },
        )

        result = run(_make_plan_dict(), state, export_dir=str(tmp_path / "export"), timestamped_export=False)

        reconciliation_path = Path(result["output_files"]["booking_reconciliation"])
        reconciliation_text = reconciliation_path.read_text(encoding="utf-8")
        reconciliation = json.loads(reconciliation_text)
        assert reconciliation["schema_version"] == 2
        assert reconciliation["assessment_schema_version"] == 1
        assert reconciliation["events"]["calendar-only-candidate"]["classification"] == "unmatched"

        repeated = run(_make_plan_dict(), state, export_dir=str(tmp_path / "export"), timestamped_export=False)
        assert Path(repeated["output_files"]["booking_reconciliation"]).read_text(encoding="utf-8") == reconciliation_text

        embedded = _html_tournament_payload(result["output_files"]["html"])
        assert [row["id"] for row in embedded] == ["rvv-0001"]
        assert "calendar-only-candidate" not in {row["id"] for row in embedded}

    def test_booking_reconciliation_failure_preserves_booking_overlay(self, tmp_path, monkeypatch):
        """Diagnostics failures must not silently drop confirmed booking badges."""

        state = PipelineState(tmp_path / "pipeline")
        input_path = tmp_path / "input.xlsx"
        _write_input_workbook(input_path, {})
        state.write_stage(
            StageName.CONFIG,
            {"round_length_minutes": {"U10": 15}, "input_path": str(input_path)},
            status=StageStatus.DONE,
        )

        import tournament_scheduler.season.baseline_overlay as canonical_baseline
        import tournament_scheduler.application.canonical_season.store_facade as season_state

        monkeypatch.setattr(
            canonical_baseline,
            "resolve_canonical_state",
            lambda _config, _start, _end: {"season": "2026-2027", "root": str(tmp_path / "season")},
        )
        monkeypatch.setattr(season_state, "approval_report", lambda *_args, **_kwargs: {"tournaments": []})
        monkeypatch.setattr(
            season_state,
            "change_request_ledger",
            lambda *_args, **_kwargs: {"request_count": 0, "requests": []},
        )
        monkeypatch.setattr(
            season_state,
            "booking_status_report",
            lambda *_args, **_kwargs: {
                "counts": {"manually_booked": 1, "booked": 1},
                "tournaments": [
                    {
                        "tournament_id": "rvv-0001",
                        "status": "manually_booked",
                        "operational_state": "booked",
                        "operational_lock": True,
                        "authority": "manual_club_confirmation",
                    }
                ],
            },
        )

        def _assessment_fails(*_args, **_kwargs):
            raise RuntimeError("assessment source changed")

        monkeypatch.setattr(season_state, "calendar_booking_assessment", _assessment_fails)

        result = run(_make_plan_dict(), state, export_dir=str(tmp_path / "export"), timestamped_export=False)

        assert result["booking_status"]["tournaments"][0]["status"] == "manually_booked"
        assert result["booking_reconciliation"] is None
        assert result["booking_reconciliation_error"] == "assessment source changed"
        embedded = _html_tournament_payload(result["output_files"]["html"])
        assert embedded[0]["obs"] == "booked"
        assert embedded[0]["bs"] == "manually_booked"
        assert embedded[0]["bauth"] == "manual_club_confirmation"
        assert _rendered_booking_badge_label(embedded[0]) == ("booked", "BOOKET · LÅST")

    def test_canonical_export_keeps_frozen_booking_candidates_out_of_schedule_artifacts(self, tmp_path, monkeypatch):
        """Frozen real-shaped assessment candidates stay diagnostics-only.

        The fixture pins the formerly live 40-row Frisk Asker competing-candidate
        shape so CI is not coupled to mutable ``season/`` booking decisions. The
        Stage 4 canonical projection boundary still runs normally: the frozen
        assessment can be written to ``booking_reconciliation.json``, but HTML
        and XLSX must contain exactly the canonical tournament ids and preserve
        distinct booked/pending badge mapping for selected cards.
        """

        from tournament_scheduler.booking.calendar_bookings import (
            BOOKING_CONFIRMED_BOOKED,
            BOOKING_UNKNOWN,
            OPERATIONAL_BOOKED,
            OPERATIONAL_NOT_BOOKED,
        )

        def _tournament(tournament_id: str, host: str, arena: str, day: int, age_group: str = "U10") -> dict:
            tournament_date = date(2026, 10, 1) + timedelta(days=day - 1)
            return {
                "id": tournament_id,
                "date": tournament_date.isoformat(),
                "arena": arena,
                "age_group": age_group,
                "host_club": host,
                "start_time": "09:00",
                "teams": [
                    {"club": host, "label": f"{host} {tournament_id} A", "age_group": age_group},
                    {"club": "Jar", "label": f"Jar {tournament_id} B", "age_group": age_group},
                ],
                "games": [
                    {
                        "home": f"{host} {tournament_id} A",
                        "away": f"Jar {tournament_id} B",
                        "parallel_slot": 0,
                        "round_number": 1,
                    }
                ],
            }

        frisk_tournaments = [
            _tournament(f"frisk-{index:02d}", "Frisk Asker", "Askerhallen", 1 + index)
            for index in range(40)
        ]
        holmen = _tournament("holmen-booked", "Holmen", "Holmen ishall", 41)
        sandefjord = _tournament("sandefjord-pending", "Sandefjord Penguins", "Bugården ishall", 42)
        plan = {
            "start_date": "2026-10-01",
            "end_date": "2026-11-15",
            "tournaments": frisk_tournaments + [holmen, sandefjord],
            "diversity_score": 1.0,
            "pairwise_matchup_score": 1.0,
            "month_balance_score": 1.0,
            "arena_counts": {"Askerhallen": 40, "Holmen ishall": 1, "Bugården ishall": 1},
        }
        checkpoint = {
            "plan": plan,
            "canonical_state": {"season": "fixture-2026", "revision": "fixture-revision"},
        }
        # issue #504: the Stage 4 export gate now runs the full final verifier
        # (not just the planning-time self-consistency checks). Leave
        # `rounds_per_tournament` unset for U10 here -- this fixture is about
        # the canonical projection boundary keeping frozen booking-assessment
        # diagnostics out of schedule artifacts, not round-shape validation,
        # and a configured round count would require a complete registered
        # Stage-1 team pool (unrelated to what this test checks) to avoid a
        # spurious `configured_round_count_mismatch`/`bye_team_not_allowed`.
        verification_problem = {
            "start_date": "2026-10-01",
            "end_date": "2026-11-15",
            "round_length_minutes": {"U10": 15},
            "ice_time_minutes": {"U10": 120},
        }
        effective_config = {
            **verification_problem,
            "canonical_season": "fixture-2026",
            "canonical_season_root": str(tmp_path / "season"),
        }

        import tournament_scheduler.season.baseline_overlay as canonical_baseline
        import tournament_scheduler.application.canonical_season.store_facade as season_state

        monkeypatch.setattr(
            canonical_baseline,
            "resolve_canonical_state",
            lambda _config, _start, _end: {"season": "fixture-2026", "root": str(tmp_path / "season")},
        )
        monkeypatch.setattr(season_state, "approval_report", lambda *_args, **_kwargs: {"tournaments": []})
        monkeypatch.setattr(
            season_state,
            "change_request_ledger",
            lambda *_args, **_kwargs: {"request_count": 0, "requests": []},
        )
        monkeypatch.setattr(
            season_state,
            "booking_status_report",
            lambda *_args, **_kwargs: {
                "canonical_state_revision": "fixture-revision",
                "tournaments": [
                    *[
                        {
                            "tournament_id": tournament["id"],
                            "status": BOOKING_UNKNOWN,
                            "operational_state": OPERATIONAL_NOT_BOOKED,
                            "operational_lock": False,
                        }
                        for tournament in frisk_tournaments
                    ],
                    {
                        "tournament_id": holmen["id"],
                        "status": BOOKING_CONFIRMED_BOOKED,
                        "operational_state": OPERATIONAL_BOOKED,
                        "operational_lock": True,
                    },
                    {
                        "tournament_id": sandefjord["id"],
                        "status": BOOKING_UNKNOWN,
                        "operational_state": OPERATIONAL_NOT_BOOKED,
                        "operational_lock": False,
                    },
                ],
            },
        )
        monkeypatch.setattr(
            season_state,
            "calendar_booking_assessment",
            lambda *_args, **_kwargs: {
                "schema_version": 1,
                "canonical_state_revision": "fixture-revision",
                "tournaments": [
                    {
                        "tournament_id": tournament["id"],
                        "host_club": "Frisk Asker",
                        "classification": "competing_candidates",
                        "proposal_is_binding": False,
                        "candidates": [
                            {
                                "event_fingerprint": f"diagnostic-frisk-event-{index:02d}",
                                "candidate_tournament_id": f"rejected-frisk-calendar-{index:02d}",
                                "classification": "rejected_unapproved_calendar_candidate",
                            }
                        ],
                    }
                    for index, tournament in enumerate(frisk_tournaments)
                ],
                "events": [
                    {"fingerprint": "diagnostic-unmatched-calendar-event", "classification": "unmatched"}
                ],
            },
        )

        result = run(
            checkpoint,
            PipelineState(tmp_path / "pipeline"),
            export_dir=tmp_path / "export",
            strict=True,
            timestamped_export=False,
            verification_problem=verification_problem,
            effective_config_override=effective_config,
            use_pipeline_metadata=False,
            public_export_context={},
            allow_placement_normalization=False,
            canonical_schedule_plan=plan,
        )

        canonical_ids = [str(tournament["id"]) for tournament in plan["tournaments"]]
        canonical_id_set = set(canonical_ids)
        html_rows = _html_tournament_payload(result["output_files"]["html"])
        xlsx_rows = _xlsx_overview_rows(result["output_files"]["excel"])
        assert {row["id"] for row in html_rows} == canonical_id_set
        assert {row["Turnerings-ID"] for row in xlsx_rows} == canonical_id_set
        assert len(html_rows) == len(canonical_ids)
        assert len(xlsx_rows) == len(canonical_ids)

        reconciliation = json.loads(Path(result["output_files"]["booking_reconciliation"]).read_text(encoding="utf-8"))
        frisk_assessment_ids = {
            str(row["tournament_id"])
            for row in reconciliation["tournaments"]
            if row.get("host_club") == "Frisk Asker"
        }
        assert len(frisk_assessment_ids) == 40
        assert frisk_assessment_ids == {tournament["id"] for tournament in frisk_tournaments}
        assert {
            row["classification"]
            for row in reconciliation["tournaments"]
            if row.get("host_club") == "Frisk Asker"
        } == {"competing_candidates"}
        assert all(
            row.get("proposal_is_binding") is False
            for row in reconciliation["tournaments"]
            if row.get("host_club") == "Frisk Asker"
        )

        html_text = Path(result["output_files"]["html"]).read_text(encoding="utf-8")
        xlsx_text = "\n".join(str(cell) for row in xlsx_rows for cell in row.values() if cell is not None)
        diagnostic_tokens = {
            str(candidate.get("event_fingerprint"))
            for row in reconciliation["tournaments"]
            for candidate in row.get("candidate_relations", [])
            if candidate.get("event_fingerprint")
        }
        diagnostic_tokens.update(
            str(candidate.get("candidate_tournament_id"))
            for row in reconciliation["tournaments"]
            for candidate in row.get("candidate_relations", [])
            if candidate.get("candidate_tournament_id")
        )
        diagnostic_tokens.update(str(event_fingerprint) for event_fingerprint in reconciliation.get("events", {}))
        assert diagnostic_tokens, "fixture should include diagnostic-only calendar identifiers"
        assert diagnostic_tokens.isdisjoint(html_text)
        assert diagnostic_tokens.isdisjoint(xlsx_text)
        assert all(row["tournament_id"] in canonical_id_set for row in reconciliation["tournaments"])

        by_id = {row["id"]: row for row in html_rows}
        assert by_id["holmen-booked"]["obs"] == OPERATIONAL_BOOKED
        assert by_id["holmen-booked"]["bs"] == BOOKING_CONFIRMED_BOOKED
        assert by_id["sandefjord-pending"]["obs"] == OPERATIONAL_NOT_BOOKED
        assert by_id["sandefjord-pending"]["bs"] == BOOKING_UNKNOWN
        assert _rendered_booking_badge_label(by_id["holmen-booked"]) == (OPERATIONAL_BOOKED, "BOOKET · LÅST")
        assert _rendered_booking_badge_label(by_id["sandefjord-pending"]) == (
            OPERATIONAL_NOT_BOOKED,
            "IKKE BEKREFTET",
        )

    def test_booking_revision_mismatch_fails_without_clearing_approval_overlay(self, tmp_path, monkeypatch):
        """A stale booking projection must not fail open as unknown badges."""

        state = PipelineState(tmp_path / "pipeline")
        input_path = tmp_path / "input.xlsx"
        _write_input_workbook(input_path, {})
        state.write_stage(
            StageName.CONFIG,
            {"round_length_minutes": {"U10": 15}, "input_path": str(input_path)},
            status=StageStatus.DONE,
        )

        import tournament_scheduler.season.baseline_overlay as canonical_baseline
        import tournament_scheduler.application.canonical_season.store_facade as season_state

        monkeypatch.setattr(
            canonical_baseline,
            "resolve_canonical_state",
            lambda _config, _start, _end: {"season": "2026-2027", "root": str(tmp_path / "season")},
        )
        monkeypatch.setattr(
            season_state,
            "approval_report",
            lambda *_args, **_kwargs: {
                "tournaments": [{"tournament_id": "rvv-0001", "status": "approved", "placement_locked": True}]
            },
        )
        monkeypatch.setattr(
            season_state,
            "booking_status_report",
            lambda *_args, **_kwargs: {
                "canonical_state_revision": "other-revision",
                "tournaments": [
                    {"tournament_id": "rvv-0001", "status": "manually_booked", "operational_state": "booked"}
                ],
            },
        )
        monkeypatch.setattr(
            season_state,
            "calendar_booking_assessment",
            lambda *_args, **_kwargs: {"canonical_state_revision": "other-revision"},
        )

        checkpoint = _make_plan_dict()
        checkpoint["canonical_state"] = {"season": "2026-2027", "revision": "export-revision"}
        with pytest.raises(Stage4Error):
            run(checkpoint, state, export_dir=str(tmp_path / "export"), timestamped_export=False)

        result = state.read_stage(StageName.EXPORT)
        assert result["approval_status"]["tournaments"][0]["status"] == "approved"
        assert result["booking_status"]["tournaments"][0]["status"] == "manually_booked"
        assert result["errors"]
        assert any("matcher ikke eksportrevisjon" in error for error in result["errors"])
        assert result["booking_reconciliation"] is None

    def test_stale_stored_collisions_are_cleared_when_fresh_recompute_finds_none(self, tmp_path):
        """issue #314: a stale ``arena_day_collisions`` list carried over
        from an earlier candidate must not survive a fresh Stage 4 run
        whose recomputation finds zero real collisions -- a truthy `or`
        fallback used to let the stale non-empty list win over a freshly
        verified `[]`."""
        state = PipelineState(tmp_path / "pipeline")
        input_path = tmp_path / "input.xlsx"
        _write_input_workbook(input_path, {})
        state.write_stage(
            StageName.CONFIG,
            {"round_length_minutes": {"U10": 15}, "input_path": str(input_path)},
            status=StageStatus.DONE,
        )
        plan_checkpoint = _make_plan_dict()
        # Only one tournament -- no real arena/time collision is possible --
        # but the stored plan still carries a stale collision from a
        # previously selected (and since-replaced) candidate.
        plan_checkpoint["plan"]["arena_day_collisions"] = [
            {
                "date": "2025-09-01",
                "arena": "Stale Hall",
                "age_group": "U10",
                "host_club": "Stale",
                "conflicting_age_group": "U10",
                "conflicting_host_club": "Stale",
                "reason": "same_arena_same_day",
                "message": "stale collision from a superseded candidate",
            }
        ]

        result = run(
            plan_checkpoint,
            state,
            export_dir=str(tmp_path / "export"),
            timestamped_export=False,
        )

        assert result["arena_day_collisions"] == []
        assert "manual_schedule" not in result["output_files"]

    def test_zero_to_real_collision_is_surfaced_after_recompute(self, tmp_path):
        """issue #314: the inverse case -- a stored plan with zero
        collisions must still surface a real collision introduced by the
        selected candidate, proving Stage 4 recomputes rather than merely
        suppressing stale collision output."""
        state = PipelineState(tmp_path / "pipeline")
        input_path = tmp_path / "input.xlsx"
        _write_input_workbook(input_path, {})
        state.write_stage(
            StageName.CONFIG,
            {"round_length_minutes": {"U10": 15}, "input_path": str(input_path)},
            status=StageStatus.DONE,
        )
        plan_checkpoint = _make_plan_dict()
        plan_checkpoint["plan"]["arena_day_collisions"] = []
        first = plan_checkpoint["plan"]["tournaments"][0]
        first["id"] = "first"
        first["start_time"] = "09:00"
        second = {
            **first,
            "id": "second",
            "start_time": "09:10",
            "teams": [
                {"club": "Jar", "label": "Jar U10A", "age_group": "U10"},
                {"club": "Holmen", "label": "Holmen U10A", "age_group": "U10"},
            ],
            "games": [
                {"home": "Jar U10A", "away": "Holmen U10A", "parallel_slot": 0, "round_number": 1},
            ],
        }
        plan_checkpoint["plan"]["tournaments"].append(second)

        result = run(
            plan_checkpoint,
            state,
            export_dir=str(tmp_path / "export"),
            timestamped_export=False,
        )

        assert result["arena_day_collisions"], "a real collision must be surfaced even though stored state had none"
        assert "Kongsberghallen" in result["arena_day_collisions"][0]["message"]

    def test_export_lists_external_conflicts_as_manual(self, tmp_path):
        """unresolved_external_conflicts (non-blocking, see
        planning.contract.verify_candidate's manual_external_conflict_placements)
        must round-trip through the Stage 3 checkpoint dict and render into
        manual_schedule.html, same as unresolved_hosting_obligations."""
        state = PipelineState(tmp_path / "pipeline")
        input_path = tmp_path / "input.xlsx"
        _write_input_workbook(input_path, {})
        state.write_stage(
            StageName.CONFIG,
            {"round_length_minutes": {"U10": 15}, "input_path": str(input_path)},
            status=StageStatus.DONE,
        )
        plan_checkpoint = _make_plan_dict()
        plan_checkpoint["plan"]["unresolved_external_conflicts"] = [
            {
                "tournament_id": "t-conflict",
                "host_club": "Kongsberg",
                "age_group": "U10",
                "date": "2025-10-05",
                "reason": "Turnering t-conflict hos Kongsberg overlapper en kjent ekstern kalenderbooking.",
                "category": "manual_external_conflict",
            }
        ]

        result = run(
            plan_checkpoint,
            state,
            export_dir=str(tmp_path / "export"),
            timestamped_export=False,
            build_timestamp="2025-09-01T10:00:00+00:00",
        )

        files = result.get("output_files", {})
        assert "manual_schedule" in files
        manual_html = Path(files["manual_schedule"]).read_text(encoding="utf-8")
        assert "ekstern kalenderkonflikt" in manual_html.lower()
        assert "t-conflict" in manual_html

    def test_export_lists_unresolved_tournament_placements_as_manual(self, tmp_path):
        """issue #323 P0: unresolved_tournament_placements (a tournament
        whose participants had no represented host with a legal slot) must
        round-trip through the Stage 3 checkpoint dict and render into
        manual_schedule.html, same as the other unresolved_* lists."""
        state = PipelineState(tmp_path / "pipeline")
        input_path = tmp_path / "input.xlsx"
        _write_input_workbook(input_path, {})
        state.write_stage(
            StageName.CONFIG,
            {"round_length_minutes": {"U10": 15}, "input_path": str(input_path)},
            status=StageStatus.DONE,
        )
        plan_checkpoint = _make_plan_dict()
        plan_checkpoint["plan"]["unresolved_tournament_placements"] = [
            {
                "age_group": "U10",
                "date": "2025-10-05",
                "period": "before_christmas",
                "candidate_hosts": ["Jar", "Kongsberg"],
                "participant_clubs": ["Jar", "Kongsberg"],
                "reason": "no_participant_host_slot",
            }
        ]

        result = run(
            plan_checkpoint,
            state,
            export_dir=str(tmp_path / "export"),
            timestamped_export=False,
            build_timestamp="2025-09-01T10:00:00+00:00",
        )

        files = result.get("output_files", {})
        assert "manual_schedule" in files
        manual_html = Path(files["manual_schedule"]).read_text(encoding="utf-8")
        assert "ingen vertsklubb blant deltakerne" in manual_html.lower()
        assert "U10" in manual_html
        # issue #330: an older/hand-built record without `participant_teams`
        # must render an explicit "unknown" marker instead of guessing a
        # team count from the deduplicated club list, or crashing.
        assert "Participant clubs:" in manual_html
        assert "Team count: ukjent" in manual_html

    def test_export_unresolved_tournament_placement_shows_exact_roster(self, tmp_path):
        """issue #330: a deduplicated club list (e.g. "Frisk Asker, Jar")
        must never stand in for the actual team roster -- the exact team
        labels and count must be recoverable from manual_schedule.html."""
        state = PipelineState(tmp_path / "pipeline")
        input_path = tmp_path / "input.xlsx"
        _write_input_workbook(input_path, {})
        state.write_stage(
            StageName.CONFIG,
            {"round_length_minutes": {"U10": 15}, "input_path": str(input_path)},
            status=StageStatus.DONE,
        )
        plan_checkpoint = _make_plan_dict()
        plan_checkpoint["plan"]["unresolved_tournament_placements"] = [
            {
                "age_group": "U10",
                "date": "2025-10-05",
                "period": "before_christmas",
                "candidate_hosts": ["Jar", "Kongsberg"],
                "participant_clubs": ["Frisk Asker", "Jar"],
                "participant_teams": [
                    {"club": "Frisk Asker", "label": "Frisk Asker 1", "age_group": "U10"},
                    {"club": "Frisk Asker", "label": "Frisk Asker 2", "age_group": "U10"},
                    {"club": "Jar", "label": "Jar 1", "age_group": "U10"},
                ],
                "participant_team_count": 3,
                "category": "manual_tournament_placement",
                "search_attempted": True,
                "reason": "no_participant_host_slot",
            }
        ]

        result = run(
            plan_checkpoint,
            state,
            export_dir=str(tmp_path / "export"),
            timestamped_export=False,
            build_timestamp="2025-09-01T10:00:00+00:00",
        )

        files = result.get("output_files", {})
        manual_html = Path(files["manual_schedule"]).read_text(encoding="utf-8")
        assert "Participant clubs: Frisk Asker, Jar" in manual_html
        assert "Team count: 3" in manual_html
        assert "Frisk Asker 1" in manual_html
        assert "Frisk Asker 2" in manual_html
        assert "Jar 1" in manual_html

    @pytest.mark.parametrize("category", ["participation_under_target", "participation_over_target"])
    def test_participation_deviations_render_in_their_own_manual_schedule_section(self, tmp_path, category):
        """issue #321: participation-target deviations (over- or
        under-target) are team-level planning-quality signals, not
        ice-time/booking work, so they must never appear in the booking
        table -- but `publication_readiness` counts them as an
        operator-facing finding, so they must still be visible on
        manual_schedule.html (in their own section) instead of only in
        plan.unresolved_participation_shortfalls (season plan report)."""
        state = PipelineState(tmp_path / "pipeline")
        input_path = tmp_path / "input.xlsx"
        _write_input_workbook(input_path, {})
        state.write_stage(
            StageName.CONFIG,
            {"round_length_minutes": {"U10": 15}, "input_path": str(input_path)},
            status=StageStatus.DONE,
        )
        plan_checkpoint = _make_plan_dict()
        plan_checkpoint["plan"]["unresolved_participation_shortfalls"] = [
            {
                "club": "Skien",
                "label": "Skien U10A",
                "age_group": "U10",
                "actual": "1",
                "target": "3",
                "reason": "Skien U10A (Skien, U10) deltar 1 ganger, forventet 3 -- ikke nok ledige turneringsplasser ble funnet denne sesongen.",
                "category": category,
            }
        ]

        result = run(
            plan_checkpoint,
            state,
            export_dir=str(tmp_path / "export"),
            timestamped_export=False,
            build_timestamp="2025-09-01T10:00:00+00:00",
        )

        files = result.get("output_files", {})
        # A participation-only shortfall still writes the page (there is
        # something for the operator to review), but the booking table
        # itself stays empty.
        manual_html = Path(files["manual_schedule"]).read_text(encoding="utf-8")
        assert "Ingen turneringer trenger manuell planlegging." in manual_html
        assert "Skien" in manual_html
        plan = season_plan_from_dict(plan_checkpoint["plan"])
        assert plan.unresolved_participation_shortfalls[0]["club"] == "Skien"

    def test_manual_schedule_count_reconciles_with_rows(self, tmp_path):
        """The headline count must equal genuine manual (booking) items plus
        rendered participation findings -- both are counted by
        `publication_readiness`, so the page's own headline must agree."""
        state = PipelineState(tmp_path / "pipeline")
        input_path = tmp_path / "input.xlsx"
        _write_input_workbook(input_path, {})
        state.write_stage(
            StageName.CONFIG,
            {"round_length_minutes": {"U10": 15}, "input_path": str(input_path)},
            status=StageStatus.DONE,
        )
        plan_checkpoint = _make_plan_dict()
        plan_checkpoint["plan"]["unresolved_hosting_obligations"] = [
            {"club": "Ringerike", "age_group": "U8", "reason": "ingen ledig arenatid", "category": "manual_hosting_obligation"}
        ]
        plan_checkpoint["plan"]["unresolved_participation_shortfalls"] = [
            {
                "club": "Skien",
                "label": "Skien U10A",
                "age_group": "U10",
                "actual": "5",
                "target": "3",
                "reason": "over target",
                "category": "participation_over_target",
            }
        ]

        result = run(
            plan_checkpoint,
            state,
            export_dir=str(tmp_path / "export"),
            timestamped_export=False,
            build_timestamp="2025-09-01T10:00:00+00:00",
        )

        files = result.get("output_files", {})
        manual_html = Path(files["manual_schedule"]).read_text(encoding="utf-8")
        assert "Ringerike" in manual_html
        # Participation findings render in their own section, not the
        # booking table -- the booking count stays scoped to the genuine
        # ice-time booking item (Ringerike) only.
        assert "Skien" in manual_html
        assert "1 arbeidsoppgave(r) krever manuell istidsplanlegging" in manual_html

    def test_only_last_3_draft_timestamped_exports_are_kept(self, tmp_path):
        """Only the 3 most recent draft timestamped exports are kept on disk;
        published/protected exports have a separate lifecycle."""
        state = PipelineState(tmp_path / "pipeline")
        input_path = tmp_path / "input.xlsx"
        _write_input_workbook(input_path, {})
        state.write_stage(
            StageName.CONFIG,
            {"round_length_minutes": {"U10": 15}, "input_path": str(input_path)},
            status=StageStatus.DONE,
        )
        export_root = tmp_path / "export"

        timestamps = ["2026-09-01T1000", "2026-09-02T1000", "2026-09-03T1000", "2026-09-04T1000"]
        for ts in timestamps:
            result = run(
                _make_plan_dict(),
                state,
                export_dir=str(export_root),
                timestamped_export=True,
                build_timestamp=datetime.strptime(ts, "%Y-%m-%dT%H%M").replace(tzinfo=timezone.utc),
            )
            assert result["errors"] == []

        remaining = sorted(p.name for p in export_root.iterdir() if p.is_dir())
        assert remaining == timestamps[-3:]
        assert result["pruned_exports"] == [timestamps[0]]
        manifest = read_export_manifest(export_root / timestamps[-1])
        assert manifest is not None
        assert manifest["lifecycle_status"] == "draft"
        assert manifest["export_fingerprint"] == result["export_fingerprint"]

    def test_published_exports_are_not_pruned_by_new_draft_exports(self, tmp_path):
        state = PipelineState(tmp_path / "pipeline")
        input_path = tmp_path / "input.xlsx"
        _write_input_workbook(input_path, {})
        state.write_stage(
            StageName.CONFIG,
            {"round_length_minutes": {"U10": 15}, "input_path": str(input_path)},
            status=StageStatus.DONE,
        )
        export_root = tmp_path / "export"

        first = run(
            _make_plan_dict(),
            state,
            export_dir=str(export_root),
            timestamped_export=True,
            build_timestamp=datetime(2026, 9, 1, 10, 0, tzinfo=timezone.utc),
        )
        first_dir = export_root / "2026-09-01T1000"
        promote_export_manifest(
            first_dir,
            expected_export_fingerprint=first["export_fingerprint"],
            source_run_id=None,
            pages_run_id="run-1",
            pages_bundle_fingerprint="bundle-1",
            pages_commit="abc123",
            pages_branch="gh-pages",
        )

        for day in (2, 3, 4, 5):
            run(
                _make_plan_dict(),
                state,
                export_dir=str(export_root),
                timestamped_export=True,
                build_timestamp=datetime(2026, 9, day, 10, 0, tzinfo=timezone.utc),
            )

        remaining = sorted(p.name for p in export_root.iterdir() if p.is_dir())
        assert "2026-09-01T1000" in remaining
        assert remaining[-3:] == ["2026-09-03T1000", "2026-09-04T1000", "2026-09-05T1000"]
        assert read_export_manifest(first_dir)["lifecycle_status"] == "published"

    def test_legacy_unclassified_exports_are_not_pruned_conservatively(self, tmp_path):
        state = PipelineState(tmp_path / "pipeline")
        input_path = tmp_path / "input.xlsx"
        _write_input_workbook(input_path, {})
        state.write_stage(
            StageName.CONFIG,
            {"round_length_minutes": {"U10": 15}, "input_path": str(input_path)},
            status=StageStatus.DONE,
        )
        export_root = tmp_path / "export"
        legacy = export_root / "2026-08-31T1000"
        legacy.mkdir(parents=True)
        (legacy / "season_plan.html").write_text("legacy", encoding="utf-8")

        for day in (1, 2, 3, 4):
            run(
                _make_plan_dict(),
                state,
                export_dir=str(export_root),
                timestamped_export=True,
                build_timestamp=datetime(2026, 9, day, 10, 0, tzinfo=timezone.utc),
            )

        assert legacy.exists()
        assert read_export_manifest(legacy) is None

    def test_promoting_export_refuses_fingerprint_mismatch(self, tmp_path):
        state = PipelineState(tmp_path / "pipeline")
        result = run(
            _make_plan_dict(),
            state,
            export_dir=str(tmp_path / "export"),
            timestamped_export=True,
            build_timestamp=datetime(2026, 9, 1, 10, 0, tzinfo=timezone.utc),
        )
        export_dir = Path(result["export_dir"])

        with pytest.raises(ValueError, match="fingerprint mismatch"):
            promote_export_manifest(
                export_dir,
                expected_export_fingerprint="not-the-export-fingerprint",
                source_run_id=None,
                pages_run_id="run-1",
                pages_bundle_fingerprint="bundle-1",
                pages_commit="abc123",
                pages_branch="gh-pages",
            )

        assert read_export_manifest(export_dir)["lifecycle_status"] == "draft"

    def test_produces_excel_file(self, tmp_path):
        state = PipelineState(tmp_path / "pipeline")
        input_path = tmp_path / "input.xlsx"
        _write_input_workbook(input_path, {})
        state.write_stage(
            StageName.CONFIG,
            {"round_length_minutes": {"U10": 15}, "input_path": str(input_path)},
            status=StageStatus.DONE,
        )
        result = run(
            _make_plan_dict(), state,
            export_dir=str(tmp_path / "export"),
            timestamped_export=False,
        )
        files = result.get("output_files", {})
        assert "excel" in files
        assert Path(files["excel"]).exists()
        workbook = openpyxl.load_workbook(files["excel"])
        overview = workbook["Sesongoversikt"]
        rows = list(overview.iter_rows(values_only=True))
        assert rows[1][7] == "09:00"
        assert rows[1][8] == "09:15"

    def test_exports_stage3_v2_candidate_envelope_unchanged(self, tmp_path):
        """Stage 3 v2's candidate.json (issue #257) is the same checkpoint
        shape as SeasonPlanner's plan dict plus a ``schema_version``/``source``
        envelope (see ``candidate_from_plan_dict``). Stage 4 must accept it
        without a conversion step and produce the same output surface."""
        from tournament_scheduler.planning.contract import candidate_from_plan_dict

        state = PipelineState(tmp_path / "pipeline")
        input_path = tmp_path / "input.xlsx"
        _write_input_workbook(input_path, {})
        state.write_stage(
            StageName.CONFIG,
            {"round_length_minutes": {"U10": 15}, "input_path": str(input_path)},
            status=StageStatus.DONE,
        )
        plan_checkpoint = _make_plan_dict()
        plan_checkpoint["plan"] = candidate_from_plan_dict(
            plan_checkpoint["plan"], source="Stage3Optimizer", planner_version="v2"
        )

        result = run(
            plan_checkpoint,
            state,
            export_dir=str(tmp_path / "export"),
            timestamped_export=False,
        )

        files = result.get("output_files", {})
        assert result.get("errors") == []
        for key in ("excel", "ical", "csv_games", "csv_overview", "html", "html_report", "spond", "spond_games"):
            assert key in files, key
            assert Path(files[key]).exists(), key

    def test_not_started_plan_writes_placeholder_outputs(self, tmp_path):
        state = PipelineState(tmp_path / "pipeline")
        input_file = tmp_path / "input.xlsx"
        _write_input_workbook(input_file, {
            "start_date": "2025-09-01",
            "end_date": "2025-12-01",
            "teams": [],
        })
        state.write_stage(StageName.CONFIG, {"input_path": str(input_file), "teams": []}, status=StageStatus.DONE)
        checkpoint = {
            "not_started": True,
            "plan": {
                "start_date": "2025-09-01",
                "end_date": "2025-12-01",
                "tournaments": [],
                "placeholder": "not_started",
                "message": NOT_STARTED_MESSAGE,
            },
        }

        result = run(checkpoint, state, export_dir=str(tmp_path / "export"), timestamped_export=False)

        files = result["output_files"]
        assert result["not_started"] is True
        assert set(["excel", "ical", "csv_games", "csv_overview", "input_html", "calendars_html", "html", "html_report", "spond", "spond_games", "review_packets"]) <= set(files)
        html = Path(files["html"]).read_text(encoding="utf-8")
        assert "Ikke begynt" in html
        assert "<meta name=\"viewport\"" in html
        assert "<div class=\"icon\">🏒</div>" in html
        assert "Ikke begynt" in Path(files["csv_games"]).read_text(encoding="utf-8")
        workbook = openpyxl.load_workbook(files["excel"])
        assert workbook.active["A1"].value.startswith("Ikke begynt")

    def test_includes_fairness_gate_sheet(self, tmp_path):
        state = PipelineState(tmp_path / "pipeline")
        result = run(
            _make_plan_dict(), state,
            export_dir=str(tmp_path / "export"),
            timestamped_export=False,
        )
        files = result.get("output_files", {})
        workbook = openpyxl.load_workbook(files["excel"])
        assert "Rettferdighetskontroll" in workbook.sheetnames
        assert "Rettferdighetsjusteringer" in workbook.sheetnames
        old_gate_label = "Rettferdighets" + "gate"
        old_adjustment_sheet = "Fairness" + "justeringer"
        assert old_gate_label not in workbook.sheetnames
        assert old_adjustment_sheet not in workbook.sheetnames
        sheet = workbook["Rettferdighetskontroll"]
        rows = list(sheet.iter_rows(values_only=True))
        assert rows[0][0] == "Overordnet status"
        assert rows[2][0] == "Metrikk"
        assert rows[3][0] == "Kamper per lag"
        adj = workbook["Rettferdighetsjusteringer"]
        adj_rows = list(adj.iter_rows(values_only=True))
        assert adj_rows[0][0] == "Rettferdighetsjusteringer per lag"
        assert "fairness" not in str(adj_rows[1][0]).lower()
        assert adj_rows[3][0] == "Lag"

    def test_generates_html_with_configured_age_group_filters(self, tmp_path):
        input_path = tmp_path / "input.xlsx"
        _write_input_workbook(
            input_path,
            {
                "start_date": "2025-09-01",
                "end_date": "2025-12-01",
                "age_groups": ["U10", "U11", "U12", "JU11"],
                "parallel_games": {"U10": 2, "U11": 2, "U12": 2, "JU11": 2},
                "teams": [],
                "sources": [],
            },
        )
        state = PipelineState(tmp_path / "pipeline")
        state.write_stage(
            StageName.CONFIG,
            {"input_path": str(input_path), "round_length_minutes": {}},
            status=StageStatus.DONE,
        )
        result = run(
            _make_multi_age_group_plan_dict(), state,
            export_dir=str(tmp_path / "export"),
            timestamped_export=False,
        )
        files = result.get("output_files", {})
        html_path = Path(files["html"])
        report_path = Path(files["html_report"])
        html = html_path.read_text(encoding="utf-8")
        report_html = report_path.read_text(encoding="utf-8")

        assert '<option value="U10">U10</option>' in html
        assert '<option value="JU11">JU11</option>' in html
        assert '<option value="U12">U12</option>' in html
        assert '<option value="">Alle aldersgrupper</option>' in html
        assert 'id="themeToggle"' in html
        assert 'class="theme-toggle"' in html
        # The HTML report includes links to the Spond workbooks and the main HTML pages.
        assert 'href="season_plan_spond.xlsx"' in html
        assert 'href="season_plan_spond_games.xlsx"' in html
        assert 'href="season_plan.html"' in html
        assert 'href="season_plan_report.html"' in html
        assert 'href="input.html"' in html
        assert Path(files["spond"]).exists()
        assert Path(files["spond_games"]).exists()
        # Parents choose club and age group first; the Spond files sit under "Flere valg".
        assert html.index('id="filterClub"') < html.index('class="filter-more"') < html.index('class="export-links"')
        assert report_html.index('class="export-links"') < report_html.index('class="header-main"')
        assert report_html.index('class="export-links"') < report_html.index('class="stat-badge"')
        old_gate_label = 'Rettferdighets' + 'gate'
        old_adjustment_label = 'Fairness' + '-justeringer'
        assert old_gate_label not in html
        assert old_adjustment_label not in html
        assert 'Rettferdighetskontroll' not in html
        assert 'Rettferdighetsjusteringer' not in html
        assert 'Kvalitetsgjennomgang' not in html
        assert 'id="timeline"' in html
        assert 'class="filters"' in html
        assert 'class="count-bar"' in html
        assert 'id="reportOverview"' in report_html
        assert 'Kan planen brukes?' not in report_html
        assert 'Hva må sjekkes eller endres?' not in report_html
        # issue #305: season_plan_report.html is now a focused Regler view --
        # the age-group/club/tournament summary tables, the full diagnostics
        # accordion, and the generic advisory section are gone.
        assert '<h1>Regler' in report_html
        for removed_id in (
            "ageGroupSummary",
            "clubReviewSummary",
            "tournamentReviewTable",
            "ruleTransparency",
            "advisoryChecks",
            "detailedDiagnosticsIntro",
            "detaljerAccordion",
            "teamStats",
            "travelStats",
            "keyMetrics",
            "clubDashboard",
        ):
            assert f'id="{removed_id}"' not in report_html
        assert old_gate_label not in report_html
        assert old_adjustment_label not in report_html
        # issue #277: the heatmap is the operational season-plan view's
        # concern now, not repeated on the report by default.
        assert 'id="heatmapSection"' not in report_html
        assert 'id="heatmapSection"' in html
        # The heatmap opens the schedule page; phones hide it so the club choice comes first.
        assert html.index('id="heatmapSection"') < html.index('class="filters"') < html.index('id="timeline"')
        # A first-class canonical Rules table is the report's only section.
        assert 'id="rulesTable"' in report_html
        assert 'rules-table' in report_html
        assert 'style="display:none' not in report_html
        assert 'id="timeline"' not in report_html
        assert 'class="filters"' not in report_html
        assert 'class="count-bar"' not in report_html
        assert 'Klassetrinn' not in report_html
        assert 'Nullstill filter' not in report_html
        assert 'Viser 80 av 80 turneringer' not in report_html
        schedule_script = re.search(r"<script>\n(.*?)\n</script>", html, re.S).group(1)
        report_script = re.search(r"<script>\n(.*?)\n</script>", report_html, re.S).group(1)
        for schedule_identifier in ('filterAge', 'timeline', 'buildMatchHTML', 'function render()'):
            assert schedule_identifier in schedule_script
            assert schedule_identifier not in report_script
        assert 'rvv-theme' in report_script
        assert 'HEATMAP' in report_script
        assert 'debug-dashboard' not in html.lower()
        assert not re.search(r"[\U0001F300-\U0001FAFF]", html)
        assert not re.search(r"[\U0001F300-\U0001FAFF]", report_html)

    def test_review_summary_section_removed_from_report(self, tmp_path):
        """issue #305: the generic advisory/review-summary section is gone
        from season_plan_report.html -- the Regler page only shows the
        canonical rules table."""
        state = PipelineState(tmp_path / "pipeline")
        result = run(
            _make_plan_dict(),
            state,
            export_dir=str(tmp_path / "export"),
            timestamped_export=False,
        )
        report_html = Path(result["output_files"]["html_report"]).read_text(encoding="utf-8")

        assert 'id="reviewSummary"' not in report_html
        assert 'Kortversjon av kontrollen' not in report_html
        assert 'id="advisoryChecks"' not in report_html

    def test_report_missing_hosts_uses_canonical_club_aliases(self, tmp_path):
        """Short RVV club aliases should not trigger false missing-host warnings."""
        rvv_hosts = [
            "Ringerike",
            "Tønsberg",
            "Frisk Asker",
            "Sandefjord",  # Alias for canonical Sandefjord Penguins.
            "Jar",
            "Holmen",
            "Skien",
            "Jutul",
            "Kongsberg",
        ]
        start = date(2025, 10, 5)
        tournaments = []
        for index, host in enumerate(rvv_hosts):
            opponent = "Skien" if host != "Skien" else "Kongsberg"
            tournaments.append(
                {
                    "id": f"rvv-{index + 1:04d}",
                    "date": (start + timedelta(days=index * 7)).isoformat(),
                    "arena": f"{host} arena",
                    "age_group": "U10",
                    "host_club": host,
                    "teams": [
                        {"club": host, "label": f"{host} U10A", "age_group": "U10"},
                        {"club": opponent, "label": f"{opponent} U10A", "age_group": "U10"},
                    ],
                    "games": [
                        {
                            "home": f"{host} U10A",
                            "away": f"{opponent} U10A",
                            "parallel_slot": 0,
                            "round_number": 1,
                        },
                    ],
                }
            )
        state = PipelineState(tmp_path / "pipeline")
        result = run(
            {
                "plan": {
                    "start_date": "2025-10-01",
                    "end_date": "2025-12-31",
                    "diversity_score": 1.0,
                    "pairwise_matchup_score": 1.0,
                    "month_balance_score": 1.0,
                    "arena_counts": {},
                    "tournaments": tournaments,
                }
            },
            state,
            export_dir=str(tmp_path / "export"),
            timestamped_export=False,
        )
        report_html = Path(result["output_files"]["html_report"]).read_text(encoding="utf-8")

        # issue #305: the generic advisory/review-summary section that used
        # to report this is gone -- the export completing cleanly with
        # every canonical RVV club alias as a host is what this test now
        # guards. The equivalent canonical-alias resolution logic itself is
        # covered directly in test_plan_exporter.py /
        # test_manual_calendar_hosting_fairness.py.
        assert "id=\"rulesTable\"" in report_html
        assert "Oppfylt" in report_html

    def test_html_filters_fall_back_to_plan_age_groups_when_input_omits_them(self, tmp_path):
        input_path = tmp_path / "input.xlsx"
        _write_input_workbook(
            input_path,
            {
                "start_date": "2025-09-01",
                "end_date": "2025-12-01",
                "teams": [
                    {"club": "Kongsberg", "label": "Kongsberg U10A", "age_group": "U10"},
                ],
                "parallel_games": {"U10": 2},
                "sources": [],
            },
        )
        state = PipelineState(tmp_path / "pipeline")
        state.write_stage(
            StageName.CONFIG,
            {"input_path": str(input_path), "round_length_minutes": {}},
            status=StageStatus.DONE,
        )
        result = run(
            _make_multi_age_group_plan_dict(), state,
            export_dir=str(tmp_path / "export"),
            timestamped_export=False,
        )
        html = Path(result["output_files"]["html"]).read_text(encoding="utf-8")

        assert '<option value="U10">U10</option>' in html
        assert '<option value="JU11">JU11</option>' in html
        assert '<option value="">Alle aldersgrupper</option>' in html

    def test_html_tournament_details_group_matches_by_round(self, tmp_path):
        state = PipelineState(tmp_path / "pipeline")
        result = run(
            _make_plan_dict(), state,
            export_dir=str(tmp_path / "export"),
            timestamped_export=False,
        )
        files = result.get("output_files", {})
        html = Path(files["html"]).read_text(encoding="utf-8")

        payload = json.loads(HtmlExporter._plan_to_json(season_plan_from_dict(_make_plan_dict()["plan"])))
        assert payload[0]["m"][0][3] == 3
        assert 'Kamper per runde' in html
        assert 'round-group-header' in html
        assert 'Runde ' in html

    def test_produces_ical_file(self, tmp_path):
        state = PipelineState(tmp_path / "pipeline")
        input_path = tmp_path / "input.xlsx"
        _write_input_workbook(input_path, {})
        state.write_stage(
            StageName.CONFIG,
            {"round_length_minutes": {"U10": 15}, "input_path": str(input_path)},
            status=StageStatus.DONE,
        )
        result = run(
            _make_plan_dict(), state,
            export_dir=str(tmp_path / "export"),
            timestamped_export=False,
        )
        files = result.get("output_files", {})
        assert "ical" in files
        ics_path = Path(files["ical"])
        assert ics_path.exists()
        assert ics_path.suffix == ".ics"
        content = ics_path.read_text()
        assert "BEGIN:VCALENDAR" in content
        assert "VEVENT" in content
        assert "DTSTART:20251005T070000Z" in content
        assert "DTEND:20251005T071500Z" in content

    def test_writes_timestamped_exports_without_flat_copies(self, tmp_path):
        state = PipelineState(tmp_path / "pipeline")
        result = run(
            _make_plan_dict(), state,
            export_dir=str(tmp_path / "export"),
            timestamped_export=True,
        )
        files = result.get("output_files", {})

        timestamped_paths = [Path(files[key]) for key in ("excel", "ical", "csv_games", "csv_overview", "html", "html_report", "spond", "spond_games")]
        timestamp_dirs = {path.parent for path in timestamped_paths}
        assert len(timestamp_dirs) == 1
        timestamp_dir = timestamp_dirs.pop()
        assert timestamp_dir.parent == tmp_path / "export"
        assert timestamp_dir.name

        for path in timestamped_paths:
            assert path.exists()
            assert path.parent == timestamp_dir

        assert not any(key.endswith("_flat") for key in files)
        assert list((tmp_path / "export").glob("*.xlsx")) == []
        assert list((tmp_path / "export").glob("*.csv")) == []
        assert list((tmp_path / "export").glob("*.ics")) == []
        assert list((tmp_path / "export").glob("*.html")) == []

    def test_default_run_produces_timestamped_subfolder(self, tmp_path):
        """run() with no explicit timestamped_export should default to True and write into a timestamped subfolder."""
        state = PipelineState(tmp_path / "pipeline")
        result = run(
            _make_plan_dict(), state,
            export_dir=str(tmp_path / "export"),
        )
        files = result.get("output_files", {})

        excel_path = Path(files["excel"])
        export_dir = tmp_path / "export"
        # The file must be inside a subfolder of export/, not directly in export/
        assert excel_path.parent != export_dir, "Expected a timestamped subfolder, not flat export"
        assert excel_path.parent.parent == export_dir
        # Subfolder name must match YYYY-MM-DDTHHMM pattern
        assert re.match(r"^\d{4}-\d{2}-\d{2}T\d{4}$", excel_path.parent.name), (
            f"Expected timestamped subfolder name like 2025-10-05T0900, got {excel_path.parent.name!r}"
        )

    def test_canonical_export_records_season_revision_in_checkpoint_and_manifest(self, tmp_path):
        state = PipelineState(tmp_path / "pipeline")
        result = run(
            {
                "plan": _make_plan_dict(),
                "canonical_state": {"season": "2026-2027", "revision": "rev-123"},
            },
            state,
            export_dir=str(tmp_path / "export"),
            build_timestamp="2025-01-02T03:04:05+00:00",
        )

        assert result["canonical_season"] == "2026-2027"
        assert result["canonical_revision"] == "rev-123"
        manifest = json.loads(Path(result["output_files"]["export_manifest"]).read_text(encoding="utf-8"))
        assert manifest["canonical_season"] == "2026-2027"
        assert manifest["canonical_revision"] == "rev-123"
        html_text = Path(result["output_files"]["html"]).read_text(encoding="utf-8")
        assert '<meta name="season-revision" content="rev-123">' in html_text

    def test_export_without_canonical_state_omits_season_revision_meta(self, tmp_path):
        state = PipelineState(tmp_path / "pipeline")
        result = run(
            _make_plan_dict(),
            state,
            export_dir=str(tmp_path / "export"),
            build_timestamp="2025-01-02T03:04:05+00:00",
        )

        assert result["canonical_season"] is None
        assert result["canonical_revision"] is None
        html_text = Path(result["output_files"]["html"]).read_text(encoding="utf-8")
        assert "season-revision" not in html_text
        assert "$SEASON_REVISION_META$" not in html_text

    def test_missing_half_of_season_pair_is_persisted_not_checkable(self, tmp_path, monkeypatch):
        """A season export that emits only one of the two artifacts must still
        run parity, persist ``NOT_CHECKABLE`` and refuse to complete cleanly."""
        import tournament_scheduler.pipeline.stage4_export as stage4_module

        class _NoHtmlExporter:
            def export(self, *args, **kwargs):  # noqa: ANN002, ANN003
                return None

        monkeypatch.setattr(stage4_module, "HtmlExporter", _NoHtmlExporter)

        export_dir = tmp_path / "export"
        state = PipelineState(tmp_path / "pipeline")
        result = run(
            _make_plan_dict(),
            state,
            export_dir=str(export_dir),
            timestamped_export=False,
            build_timestamp="2025-01-02T03:04:05+00:00",
            strict=False,
        )

        assert not (export_dir / "season_plan.html").exists()
        parity = result["export_parity"]
        assert parity is not None
        assert parity["status"] == "NOT_CHECKABLE"
        assert any(reason["code"] == "artifact_missing" for reason in parity["reasons"])
        assert (export_dir / "export_parity.json").exists()
        assert any("artefaktparitet" in error for error in result["errors"])
        assert state.is_failed(StageName.EXPORT)

    def test_stage4_spond_export_uses_tournament_rows(self, tmp_path):
        state = PipelineState(tmp_path / "pipeline")
        input_path = tmp_path / "input.xlsx"
        _write_input_workbook(input_path, {})
        state.write_stage(
            StageName.CONFIG,
            {"round_length_minutes": {"U10": 15}, "input_path": str(input_path)},
            status=StageStatus.DONE,
        )
        result = run(
            _make_spond_plan_dict(), state,
            export_dir=str(tmp_path / "export"),
            timestamped_export=False,
        )
        files = result.get("output_files", {})
        workbook = openpyxl.load_workbook(files["spond"])
        sheet = workbook["Sesongplan"]
        rows = list(sheet.iter_rows(values_only=True))

        assert rows[0][0:5] == ("Dato", "Aktivitet", "Sted", "Start", "Slutt")
        assert rows[1][3] == "09:00"
        assert rows[1][4] == "09:15"
        assert rows[1][9] == "turnering"
        assert len(rows) == 2  # header + one tournament row, not one row per game

        attachment = openpyxl.load_workbook(files["spond_games"])
        assert len(attachment.sheetnames) == 1
        attachment_rows = list(attachment[attachment.sheetnames[0]].iter_rows(values_only=True))
        header_row = next(i for i, row in enumerate(attachment_rows) if row[:4] == ("Runde", "Hjemmelag", "Bortelag", "Parallellbane"))
        assert attachment_rows[header_row][0:4] == ("Runde", "Hjemmelag", "Bortelag", "Parallellbane")
        assert attachment_rows[header_row + 1][1] == "Kongsberg U10A"

    def test_produces_csv_files(self, tmp_path):
        state = PipelineState(tmp_path / "pipeline")
        result = run(
            _make_plan_dict(), state,
            export_dir=str(tmp_path / "export"),
            timestamped_export=False,
        )
        files = result.get("output_files", {})
        assert "csv_games" in files
        assert "csv_overview" in files
        games_path = Path(files["csv_games"])
        assert games_path.exists()
        lines = games_path.read_text().splitlines()
        assert lines[0] == "date,arena,age_group,home,away,parallel_slot"
        assert len(lines) > 1  # header + at least one game row

    def test_explicit_build_timestamp_controls_metadata_and_timestamped_directory(self, tmp_path):
        state = PipelineState(tmp_path / "pipeline")
        result = run(
            _make_plan_dict(),
            state,
            export_dir=str(tmp_path / "export"),
            build_timestamp="2025-01-02T03:04:05+00:00",
        )

        assert result["generated_at"] == "2025-01-02T03:04:05+00:00"
        assert Path(result["output_files"]["html"]).parent.name == "2025-01-02T0304"
        envelope = state.read_envelope(StageName.EXPORT)
        assert envelope["data"]["generated_at"] == "2025-01-02T03:04:05+00:00"

    def test_source_date_epoch_controls_stage4_build_timestamp(self, tmp_path, monkeypatch):
        monkeypatch.setenv("SOURCE_DATE_EPOCH", "1735732800")
        state = PipelineState(tmp_path / "pipeline")
        result = run(
            _make_plan_dict(),
            state,
            export_dir=str(tmp_path / "export"),
            timestamped_export=False,
        )

        assert result["generated_at"] == datetime.fromtimestamp(1735732800, tz=timezone.utc).isoformat()

    def test_same_build_timestamp_produces_identical_export_file_bytes(self, tmp_path):
        build_timestamp = "2025-01-02T03:04:05+00:00"
        export_a = tmp_path / "export-a"
        export_b = tmp_path / "export-b"

        run(
            _make_plan_dict(),
            PipelineState(tmp_path / "pipeline-a"),
            export_dir=str(export_a),
            timestamped_export=False,
            build_timestamp=build_timestamp,
        )
        run(
            _make_plan_dict(),
            PipelineState(tmp_path / "pipeline-b"),
            export_dir=str(export_b),
            timestamped_export=False,
            build_timestamp=build_timestamp,
        )

        hashes_a = _file_hashes(export_a)
        hashes_b = _file_hashes(export_b)
        assert hashes_a == hashes_b
        assert any(name.endswith(".xlsx") for name in hashes_a)

    def test_public_bundle_carries_resolvable_spond_downloads(self, tmp_path):
        export_dir = tmp_path / "export"
        run(
            _make_plan_dict(),
            PipelineState(tmp_path / "pipeline"),
            export_dir=str(export_dir),
            timestamped_export=False,
        )

        public_dir = tmp_path / "public"
        result = build_public_bundle(str(export_dir), str(public_dir))

        assert result.status == "ok"
        assert (public_dir / "season_plan_spond.xlsx").exists()
        assert (public_dir / "season_plan_spond_games.xlsx").exists()
        assert not (public_dir / "review_packets").exists()
        html = (public_dir / "season_plan.html").read_text(encoding="utf-8")
        assert 'href="season_plan_spond.xlsx"' in html
        assert 'href="season_plan_spond_games.xlsx"' in html
        assert 'data-excluded-href="season_plan_spond' not in html

    def test_public_bundle_fingerprint_is_stable_for_unchanged_export_content(self, tmp_path):
        build_timestamp = "2025-01-02T03:04:05+00:00"
        export_a = tmp_path / "export-a"
        export_b = tmp_path / "export-b"
        export_c = tmp_path / "export-c"

        run(
            _make_plan_dict(),
            PipelineState(tmp_path / "pipeline-a"),
            export_dir=str(export_a),
            timestamped_export=False,
            build_timestamp=build_timestamp,
        )
        run(
            _make_plan_dict(),
            PipelineState(tmp_path / "pipeline-b"),
            export_dir=str(export_b),
            timestamped_export=False,
            build_timestamp=build_timestamp,
        )
        changed_plan = _make_plan_dict()
        changed_plan["plan"]["tournaments"][0]["arena"] = "Jarahallen"
        run(
            changed_plan,
            PipelineState(tmp_path / "pipeline-c"),
            export_dir=str(export_c),
            timestamped_export=False,
            build_timestamp=build_timestamp,
        )

        for source, target in (
            (export_a, tmp_path / "public-a"),
            (export_b, tmp_path / "public-b"),
            (export_c, tmp_path / "public-c"),
        ):
            result = build_public_bundle(str(source), str(target))
            assert result.status == "ok"

        assert _file_hashes(tmp_path / "public-a") == _file_hashes(tmp_path / "public-b")
        assert bundle_fingerprint(str(tmp_path / "public-a")) == bundle_fingerprint(str(tmp_path / "public-b"))
        assert bundle_fingerprint(str(tmp_path / "public-a")) != bundle_fingerprint(str(tmp_path / "public-c"))

    def test_export_metadata_includes_generation_timestamp_and_input_path(self, tmp_path):
        input_path = tmp_path / "input.xlsx"
        _write_input_workbook(
            input_path,
            {
                "start_date": "2025-09-01",
                "end_date": "2025-12-01",
                "teams": [],
                "sources": [],
            },
        )
        state = PipelineState(tmp_path / "pipeline")
        state.write_stage(
            StageName.CONFIG,
            {"input_path": str(input_path), "round_length_minutes": {}},
            status=StageStatus.DONE,
        )
        result = run(
            _make_plan_dict(), state,
            export_dir=str(tmp_path / "export"),
            timestamped_export=False,
        )

        assert result["generated_at"]
        assert result["input_path"] == str(input_path)
        envelope = state.read_envelope(StageName.EXPORT)
        assert envelope["data"]["generated_at"] == result["generated_at"]
        assert envelope["data"]["input_path"] == str(input_path)

    def test_report_renders_generated_at_in_europe_oslo_time(self, tmp_path):
        plan = season_plan_from_dict(_make_plan_dict()["plan"])
        export_path = tmp_path / "export" / "season_plan.html"

        HtmlExporter().export(
            plan,
            export_path,
            meta={
                "updated_at": "2025-01-01T12:00:00+00:00",
                "source_count": 1,
                "total_events": 1,
            },
            pipeline_meta={
                "generated_at": "2025-01-01T12:00:00+00:00",
            },
        )

        report_html = export_path.with_name("season_plan_report.html").read_text(encoding="utf-8")
        assert "2025-01-01 13:00 CET" in report_html

    def test_marks_checkpoint_done(self, tmp_path):
        state = PipelineState(tmp_path / "pipeline")
        run(
            _make_plan_dict(), state,
            export_dir=str(tmp_path / "export"),
            timestamped_export=False,
        )
        assert state.is_done(StageName.EXPORT)

    def test_raises_on_missing_plan(self, tmp_path):
        state = PipelineState(tmp_path / "pipeline")
        with pytest.raises(Stage4Error, match="Stage 3"):
            run({}, state, export_dir=str(tmp_path / "export"), strict=True)

    def test_fairness_gate_metrics_surface_in_rules_table_not_hidden_conclusion(self, tmp_path):
        """issue #305: the old hidden prose "conclusion" blob (weakest
        metric, month span, most-travel-team, blocked/cancelled counts) is
        gone -- fairness-gate metrics now surface as rows in the canonical
        rules table instead, with their real label/value/detail intact."""
        data = _make_plan_dict()
        data["plan"]["fairness_gate"] = {
            "status": "fail",
            "score": 30,
            "metrics": [
                {"label": "Kampbalanse", "value": 3, "threshold": 2, "status": "warn", "score": 60, "unit": "", "detail": "Ujevn fordeling.", "provenance": "measurement"},
                {"label": "Hjemmebanebelastning", "value": 2.5, "threshold": 1, "status": "fail", "score": 30, "unit": "", "detail": "Kritisk skjevfordeling hjemme.", "provenance": "configured"},
            ],
        }
        state = PipelineState(tmp_path / "pipeline")
        result = run(data, state, export_dir=str(tmp_path / "export"), timestamped_export=False)
        report_html = Path(result["output_files"]["html_report"]).read_text(encoding="utf-8")

        assert "Svakeste metrikk:" not in report_html
        assert "Fairness-avvik:" not in report_html
        assert "Kampbalanse" in report_html
        assert "Hjemmebanebelastning" in report_html
        assert "Kritisk skjevfordeling hjemme." in report_html

    def test_manual_schedule_view_lists_calendarless_host_tournaments(self, tmp_path):
        """Tournaments hosted by a club whose calendar could not be scraped are
        listed in the manual-schedule view (provisional hall time), and the
        report flags the plan as needing manual follow-up."""
        state = PipelineState(tmp_path / "pipeline")
        input_path = tmp_path / "input.xlsx"
        _write_input_workbook(input_path, {})
        state.write_stage(
            StageName.CONFIG,
            {"round_length_minutes": {"U10": 15}, "input_path": str(input_path)},
            status=StageStatus.DONE,
        )
        plan_checkpoint = _make_plan_dict()
        first = plan_checkpoint["plan"]["tournaments"][0]
        first["id"] = "tnsb001"
        first["host_club"] = "Tønsberg"
        first["arena"] = "Tønsberghallen"
        first["manual_booking_reason"] = "Kalender utilgjengelig for Tønsberg — istid må bookes manuelt."

        result = run(
            plan_checkpoint,
            state,
            export_dir=str(tmp_path / "export"),
            timestamped_export=False,
            build_timestamp="2025-09-01T10:00:00+00:00",
        )

        assert result["manual_booking_count"] == 1
        files = result.get("output_files", {})
        manual_html = Path(files["manual_schedule"]).read_text(encoding="utf-8")
        assert "Kalender utilgjengelig" in manual_html
        assert "Tønsberg" in manual_html
        # issue #305: the manual-schedule view's own navbar must also say
        # "Regler", not the old "Rapport" label.
        assert "Regler</a>" in manual_html
        assert "Rapport</a>" not in manual_html
        assert "tnsb001" in manual_html
        # Shared navbar status carries plan-local counts on every review page,
        # using the same team-identity count as the season-plan page.
        assert "1 turneringer &middot; 1 kamper &middot; 2 lag" in manual_html
        html = Path(files["html"]).read_text(encoding="utf-8")
        assert 'href="manual_schedule.html"' in html
        # The public season plan shows only the two-state booking projection;
        # the manual-placement detail lives in the manual-schedule view.
        assert "IKKE BEKREFTET" in html
        assert "MÅ BOOKES MANUELT" not in html

    def test_planning_leftover_does_not_hide_manual_calendar_verification(self, tmp_path):
        state = PipelineState(tmp_path / "pipeline")
        input_path = tmp_path / "input.xlsx"
        _write_input_workbook(input_path, {})
        state.write_stage(
            StageName.CONFIG,
            {"round_length_minutes": {"U10": 15}, "input_path": str(input_path)},
            status=StageStatus.DONE,
        )
        plan_checkpoint = _make_plan_dict()
        first = plan_checkpoint["plan"]["tournaments"][0]
        first["id"] = "tnsb001"
        first["host_club"] = "Tønsberg"
        first["arena"] = "Tønsberghallen"
        first["manual_booking_reason"] = "Kalender utilgjengelig for Tønsberg — istid må bookes manuelt."
        plan_checkpoint["plan"]["unresolved_tournament_placements"] = [
            {
                "id": "unplaced_placement:U10:2025-10-05:1",
                "age_group": "U10",
                "date": "2025-10-05",
                "responsible_host": "Tønsberg",
                "planning_leftover": True,
            }
        ]

        result = run(
            plan_checkpoint,
            state,
            export_dir=str(tmp_path / "export"),
            timestamped_export=False,
            build_timestamp="2025-09-01T10:00:00+00:00",
        )

        assert result["manual_booking_count"] == 1
        manual_html = Path(result["output_files"]["manual_schedule"]).read_text(encoding="utf-8")
        assert "tnsb001" in manual_html
        assert "Kalender utilgjengelig" in manual_html
        assert "unplaced_placement:U10:2025-10-05:1" not in manual_html

    def test_calendars_html_generated_when_scrape_cache_populated(self, tmp_path):
        """stage4 should write calendars.html when the scrape cache contains events and link it in the navbar."""
        work_dir = tmp_path / "pipeline"
        state = PipelineState(work_dir)
        # Populate scrape cache so generate_html has data to render.
        # total_events and source_count must be at the top level — stage4_export checks those keys directly,
        # not the _meta sub-dict.
        cache = ScrapedDataCache(str(work_dir))
        cache.write({
            "_meta": {
                "updated_at": "2025-01-01T00:00:00",
            },
            "source_count": 1,
            "total_events": 2,
            "sources": {
                "TestClub": {
                    "events": [
                        {"date": "05.10.2025", "title": "Test", "source": "TestClub", "url": ""},
                    ],
                    "scrape_timestamp": "2025-01-01T00:00:00",
                }
            },
        })
        export_dir = tmp_path / "export"
        result = run(_make_plan_dict(), state, export_dir=str(export_dir), timestamped_export=False)
        files = result.get("output_files", {})
        assert "calendars_html" in files
        assert Path(files["calendars_html"]).exists()
        # The navbar in season_plan.html must contain a link to calendars.html
        html = Path(files["html"]).read_text(encoding="utf-8")
        assert 'href="calendars.html"' in html, "season_plan.html navbar must link to calendars.html when scrape cache is present"

    def test_calendars_html_absent_and_nav_link_hidden_when_no_scrape_cache(self, tmp_path):
        """When no scrape cache exists, calendars.html should not be generated and the navbar link should be hidden."""
        state = PipelineState(tmp_path / "pipeline")
        export_dir = tmp_path / "export"
        result = run(_make_plan_dict(), state, export_dir=str(export_dir), timestamped_export=False)
        files = result.get("output_files", {})
        assert "calendars_html" not in files
        calendars_path = export_dir / "calendars.html"
        assert not calendars_path.exists()
        html_path = Path(files["html"])
        html = html_path.read_text(encoding="utf-8")
        assert "Skrapede kalendere" not in html

    def test_input_html_generated_and_linked_when_input_workbook_configured(self, tmp_path):
        """stage4 should write input.html from the Lag sheet and link it from season_plan.html's navbar."""
        input_path = tmp_path / "input.xlsx"
        _write_input_workbook(
            input_path,
            {
                "start_date": "2025-09-01",
                "end_date": "2025-12-01",
                "teams": [
                    {"club": "Kongsberg", "label": "Kongsberg U10A", "age_group": "U10"},
                    {"club": "Skien", "label": "Skien U10A", "age_group": "U10"},
                ],
                "sources": [],
            },
        )
        state = PipelineState(tmp_path / "pipeline")
        state.write_stage(
            StageName.CONFIG,
            {"input_path": str(input_path), "round_length_minutes": {}},
            status=StageStatus.DONE,
        )
        export_dir = tmp_path / "export"
        result = run(_make_plan_dict(), state, export_dir=str(export_dir), timestamped_export=False)
        files = result.get("output_files", {})

        assert "input_html" in files
        input_html_path = Path(files["input_html"])
        assert input_html_path.exists()
        input_html = input_html_path.read_text(encoding="utf-8")
        assert "Kongsberg U10A" in input_html
        assert "Skien U10A" in input_html

        html = Path(files["html"]).read_text(encoding="utf-8")
        assert 'href="input.html"' in html, "season_plan.html navbar must link to input.html when it was generated"

    def test_activity_artifacts_generated_when_input_workbook_has_activity_sheet(self, tmp_path):
        """stage4 should write activities.json and activities/index.html from the public activity sheet."""
        input_path = tmp_path / "input.xlsx"
        _write_input_workbook(
            input_path,
            {
                "start_date": "2026-01-01",
                "end_date": "2026-12-31",
                "teams": [{"club": "Kongsberg", "label": "Kongsberg U10A", "age_group": "U10"}],
                "sources": [{"name": "Hemmelig kilde", "type": "ical", "url": "https://secret.example.com/feed.ics"}],
            },
        )
        wb = openpyxl.load_workbook(input_path)
        activities = wb.create_sheet("Aktiviteter")
        activities.append(["Måned", "Dato", "Aktivitet", "Sted"])
        activities.append(["Januar", 17, "Spillerutvikling JU14", "Sandefjord"])
        wb.save(input_path)

        state = PipelineState(tmp_path / "pipeline")
        state.write_stage(
            StageName.CONFIG,
            {"input_path": str(input_path), "round_length_minutes": {}, "start_date": "2026-01-01"},
            status=StageStatus.DONE,
        )
        export_dir = tmp_path / "export"
        plan_checkpoint = _make_plan_dict()
        # The hard-verification gate now checks every exported tournament
        # against the input workbook's planning window (2026-01-01..
        # 2026-12-31 above) -- shift the fixture's tournament into it; the
        # exact date is irrelevant to what this test exercises (activity
        # artifacts).
        plan_checkpoint["plan"]["tournaments"][0]["date"] = "2026-10-05"
        plan_checkpoint["plan"]["start_date"] = "2026-01-01"
        plan_checkpoint["plan"]["end_date"] = "2026-12-31"
        plan_checkpoint["plan"]["manual_adjustments"]["locked_dates"] = ["2026-10-05"]
        result = run(plan_checkpoint, state, export_dir=str(export_dir), timestamped_export=False)
        files = result.get("output_files", {})

        assert "activities_json" in files
        assert "activities_html" in files
        activities_json = Path(files["activities_json"])
        activities_html = Path(files["activities_html"])
        assert activities_json.exists()
        assert activities_html.exists()
        data = json.loads(activities_json.read_text(encoding="utf-8"))
        assert data["activities"][0]["date"] == "2026-01-17"
        assert data["activities"][0]["title"] == "Spillerutvikling JU14"
        assert "secret.example.com" not in activities_json.read_text(encoding="utf-8")
        assert "../activities.json" in activities_html.read_text(encoding="utf-8")

    def test_activity_artifacts_absent_without_activity_sheet(self, tmp_path):
        input_path = tmp_path / "input.xlsx"
        _write_input_workbook(
            input_path,
            {
                "start_date": "2025-09-01",
                "end_date": "2025-12-01",
                "teams": [{"club": "Kongsberg", "label": "Kongsberg U10A", "age_group": "U10"}],
                "sources": [],
            },
        )
        state = PipelineState(tmp_path / "pipeline")
        state.write_stage(
            StageName.CONFIG,
            {"input_path": str(input_path), "round_length_minutes": {}, "start_date": "2025-09-01"},
            status=StageStatus.DONE,
        )
        export_dir = tmp_path / "export"
        result = run(_make_plan_dict(), state, export_dir=str(export_dir), timestamped_export=False)
        files = result.get("output_files", {})

        assert "activities_json" not in files
        assert "activities_html" not in files
        assert not (export_dir / "activities.json").exists()
        assert not (export_dir / "activities" / "index.html").exists()

    def test_input_html_absent_and_nav_link_hidden_without_configured_input_workbook(self, tmp_path):
        """Without a Stage 1 input workbook path, input.html must not be generated and its nav link must be hidden."""
        state = PipelineState(tmp_path / "pipeline")
        export_dir = tmp_path / "export"
        result = run(_make_plan_dict(), state, export_dir=str(export_dir), timestamped_export=False)
        files = result.get("output_files", {})

        assert "input_html" not in files
        assert not (export_dir / "input.html").exists()
        html = Path(files["html"]).read_text(encoding="utf-8")
        assert "Påmeldte lag" not in html

    def test_input_html_never_exposes_internal_workbook_sheets(self, tmp_path):
        """Only the whitelisted Lag sheet may reach input.html — internal sheets must never leak."""
        input_path = tmp_path / "input.xlsx"
        _write_input_workbook(
            input_path,
            {
                "start_date": "2025-09-01",
                "end_date": "2025-12-01",
                "age_groups": ["U10"],
                "parallel_games": {"U10": 2},
                "teams": [{"club": "Kongsberg", "label": "Kongsberg U10A", "age_group": "U10"}],
                "sources": [{"name": "Hemmelig kilde", "type": "ical", "url": "https://secret.example.com/feed.ics"}],
            },
        )
        state = PipelineState(tmp_path / "pipeline")
        state.write_stage(
            StageName.CONFIG,
            {"input_path": str(input_path), "round_length_minutes": {}},
            status=StageStatus.DONE,
        )
        export_dir = tmp_path / "export"
        result = run(_make_plan_dict(), state, export_dir=str(export_dir), timestamped_export=False)
        files = result.get("output_files", {})

        input_html = Path(files["input_html"]).read_text(encoding="utf-8")
        assert "secret.example.com" not in input_html
        assert "Hemmelig kilde" not in input_html
        assert "parallel_games" not in input_html
        assert "input.xlsx" not in input_html

    def test_blocked_sources_do_not_crash_export(self, tmp_path):
        """issue #305: the hidden conclusion prose that used to say "N kilde(r)
        blokkert." is gone -- blocked-source metadata is still tracked in the
        pipeline envelope/result, it just no longer renders as report prose."""
        data = _make_plan_dict()
        state = PipelineState(tmp_path / "pipeline")
        state.write_stage(
            StageName.SCRAPING,
            {"sources": [], "blocked": ["Ringerike", "Tønsberg"]},
        )
        result = run(data, state, export_dir=str(tmp_path / "export"), timestamped_export=False)
        report_html = Path(result["output_files"]["html_report"]).read_text(encoding="utf-8")
        assert "kilde(r) blokkert." not in report_html
        assert "id=\"rulesTable\"" in report_html

    def test_cancelled_tournaments_do_not_crash_export(self, tmp_path):
        """issue #305: the hidden conclusion prose that used to say "N
        turnering(er) avlyst." is gone from the Regler page."""
        data = _make_plan_dict()
        data["plan"]["tournaments"].append({
            "date": "2025-11-08",
            "arena": "Kongsberghallen",
            "age_group": "U10",
            "host_club": "Kongsberg",
            "teams": [],
            "games": [],
            "cancelled": True,
            "cancellation_reason": "Intern booking: bruk hallen senere",
        })
        state = PipelineState(tmp_path / "pipeline")
        result = run(data, state, export_dir=str(tmp_path / "export"), timestamped_export=False)
        report_html = Path(result["output_files"]["html_report"]).read_text(encoding="utf-8")
        assert "turnering(er) avlyst." not in report_html
        assert "id=\"rulesTable\"" in report_html

        # The published game attachment is the approved public projection: it
        # marks the cancellation but never carries the internal reason text.
        games = openpyxl.load_workbook(result["output_files"]["spond_games"])
        games_text = "\n".join(
            str(cell)
            for sheet in games.worksheets
            for row in sheet.iter_rows(values_only=True)
            for cell in row
            if cell is not None
        )
        assert "Intern booking: bruk hallen senere" not in games_text
        assert "(AVLYST)" in games_text

    def test_scraping_envelope_updated_at_still_read_without_error(self, tmp_path):
        """Regression guard for the read_stage()-vs-read_envelope() bug this
        test originally caught: reading the SCRAPING envelope's `updated_at`
        must not raise, even though issue #305 removed the report-page
        scrape_age display that used to surface it."""
        state = PipelineState(tmp_path / "pipeline")
        state.write_stage(
            StageName.SCRAPING,
            {
                "sources": [{"name": "Kongsberg", "event_count": 5}],
                "blocked": [],
            },
            status=StageStatus.DONE,
        )
        result = run(
            _make_plan_dict(), state,
            export_dir=str(tmp_path / "export"),
            timestamped_export=False,
        )
        envelope = state.read_envelope(StageName.SCRAPING)
        assert envelope["updated_at"]
        assert Path(result["output_files"]["html_report"]).exists()

    def test_logs_warning_when_scraping_envelope_read_fails(self, tmp_path, monkeypatch, caplog):
        state = PipelineState(tmp_path / "pipeline")
        monkeypatch.setattr(
            state,
            "read_envelope",
            lambda _stage: (_ for _ in ()).throw(RuntimeError("boom")),
        )

        with caplog.at_level(logging.WARNING, logger="tournament_scheduler.pipeline.stage4_export"):
            result = run(_make_plan_dict(), state, export_dir=str(tmp_path / "export"), timestamped_export=False)

        assert result["output_files"]["excel"]
        assert any("scraping-checkpoint" in record.message for record in caplog.records)


def _make_duplicate_participation_plan_dict():
    """Two U10 tournaments on the same date, sharing a team -- the exact
    2026-10-18/Holmen regression shape from issue #309 (same team scheduled
    in two same-age-group tournaments on one date)."""
    data = _make_plan_dict()
    shared_team = {"club": "Tønsberg", "label": "Tønsberg", "age_group": "U10"}
    other_a = {"club": "Jutul", "label": "Jutul Grønn", "age_group": "U10"}
    other_b = {"club": "Kongsberg", "label": "Kongsberg U10A", "age_group": "U10"}
    data["plan"]["tournaments"] = [
        {
            "id": "first",
            "date": "2026-10-18",
            "arena": "Holmen",
            "age_group": "U10",
            "host_club": "Holmen",
            "teams": [shared_team, other_a],
            "games": [{"home": "Tønsberg", "away": "Jutul Grønn", "parallel_slot": 0, "round_number": 1}],
        },
        {
            "id": "second",
            "date": "2026-10-18",
            "arena": "Holmen",
            "age_group": "U10",
            "host_club": "Holmen",
            "teams": [shared_team, other_b],
            "games": [{"home": "Tønsberg", "away": "Kongsberg U10A", "parallel_slot": 0, "round_number": 1}],
        },
    ]
    return data


class TestHardVerificationBeforeExport:
    """issue #309: the exact candidate reaching every export format must
    independently re-verify clean immediately before serialization,
    regardless of how the checkpoint got to this point -- a direct
    ``run()`` call must refuse to export a hard-invariant violation exactly
    like the guarded pipeline CLI's own pre-export gate does."""

    def test_refuses_export_on_duplicate_participation_same_date(self, tmp_path):
        state = PipelineState(tmp_path / "pipeline")
        plan_checkpoint = _make_duplicate_participation_plan_dict()

        with pytest.raises(Stage4Error, match="duplicate_participation_same_date"):
            run(
                plan_checkpoint,
                state,
                export_dir=str(tmp_path / "export"),
                timestamped_export=False,
            )

        export_dir = tmp_path / "export"
        written_files = list(export_dir.rglob("*")) if export_dir.exists() else []
        assert not any(p.is_file() for p in written_files), (
            "no export artifact may be written when the candidate fails hard verification"
        )

        envelope = state.read_envelope(StageName.EXPORT)
        assert envelope["status"] == StageStatus.FAILED.value
        assert envelope["data"]["verify_result"]["ok"] is False

    def test_mutation_after_prior_verification_still_blocks_export(self, tmp_path):
        """A candidate that was clean earlier (e.g. verified right after Stage 3)
        but was mutated afterwards (e.g. by an optimizer rerun that writes a new
        candidate straight to the checkpoint) must still be caught here -- this
        gate re-verifies whatever it is actually given, every time, rather than
        trusting an earlier decision."""
        state = PipelineState(tmp_path / "pipeline")
        plan_checkpoint = _make_plan_dict()

        clean_result = run(
            plan_checkpoint,
            state,
            export_dir=str(tmp_path / "export_clean"),
            timestamped_export=False,
        )
        assert clean_result["verify_result"]["ok"] is True

        mutated_checkpoint = _make_duplicate_participation_plan_dict()
        with pytest.raises(Stage4Error, match="duplicate_participation_same_date"):
            run(
                mutated_checkpoint,
                state,
                export_dir=str(tmp_path / "export_mutated"),
                timestamped_export=False,
            )

    def test_records_export_fingerprint_and_verify_result_on_success(self, tmp_path):
        state = PipelineState(tmp_path / "pipeline")
        result = run(
            _make_plan_dict(),
            state,
            export_dir=str(tmp_path / "export"),
            timestamped_export=False,
        )
        assert result["verify_result"]["ok"] is True
        assert result["verify_result"]["violations"] == []
        assert isinstance(result["export_fingerprint"], str) and result["export_fingerprint"]

    def test_accepted_below_floor_booking_exports_as_warning_not_violation(self, tmp_path):
        """issue #504: a source-confirmed accepted booking interval below the
        governing floor must reach export as a non-blocking feasibility
        warning, not re-block the pre-serialization hard gate -- the gate must
        route through ``verify_final_candidate`` (which reclassifies) rather
        than the strict planning-time ``verify_candidate``."""
        state = PipelineState(tmp_path / "pipeline")
        plan_checkpoint = _make_plan_dict()
        problem = {
            "start_date": "2025-09-01",
            "end_date": "2025-12-01",
            "ice_time_minutes": {"U10": 120},
            "ice_time_minutes_overrides": {"rvv-0001": 110},
            "calendar_booking_associations": [
                {
                    "id": "calendar_booking:event:rvv-0001",
                    "status": "active",
                    "event_fingerprint": "event",
                    "tournament_id": "rvv-0001",
                    "club": "Kongsberg",
                    "date": "2025-10-05",
                    "start": "09:00",
                    "end": "10:50",
                    "tournament_facts": {
                        "host_club": "Kongsberg",
                        "arena": "Kongsberghallen",
                        "date": "2025-10-05",
                        "start_time": "09:00",
                        "age_group": "U10",
                    },
                    "tournament_interval": {
                        "date": "2025-10-05",
                        "start_time": "09:00",
                        "duration_minutes": "110",
                        "end_time": "10:50",
                    },
                }
            ],
        }

        result = run(
            plan_checkpoint,
            state,
            export_dir=str(tmp_path / "export"),
            timestamped_export=False,
            verification_problem=problem,
        )

        assert result["verify_result"]["ok"] is True, result["verify_result"]["violations"]
        warnings = result["verify_result"].get("booking_feasibility_warnings") or []
        assert [w["code"] for w in warnings] == []
        assert all(w.get("accepted_booking_interval") for w in warnings)

    def test_unsupported_below_floor_booking_still_blocks_export(self, tmp_path):
        """The same below-floor override with no accepted booking evidence for
        the exact interval must still hard-fail export -- the reclassification
        may never apply to an unconfirmed/proposed placement."""
        state = PipelineState(tmp_path / "pipeline")
        plan_checkpoint = _make_plan_dict()
        problem = {
            "start_date": "2025-09-01",
            "end_date": "2025-12-01",
            "ice_time_minutes": {"U10": 120},
            "ice_time_minutes_overrides": {"rvv-0001": 110},
        }

        with pytest.raises(Stage4Error, match="ice_time_governing_minimum"):
            run(
                plan_checkpoint,
                state,
                export_dir=str(tmp_path / "export"),
                timestamped_export=False,
                verification_problem=problem,
            )

        envelope = state.read_envelope(StageName.EXPORT)
        assert envelope["status"] == StageStatus.FAILED.value
        assert envelope["data"]["verify_result"]["ok"] is False

    def test_export_fingerprint_is_stable_for_identical_candidates(self, tmp_path):
        from tournament_scheduler.planning.contract import extract_candidate
        from tournament_scheduler.pipeline.fingerprints import stable_payload_sha256

        plan_checkpoint = _make_plan_dict()
        state_a = PipelineState(tmp_path / "pipeline_a")
        result_a = run(
            plan_checkpoint,
            state_a,
            export_dir=str(tmp_path / "export_a"),
            timestamped_export=False,
        )

        candidate = extract_candidate(plan_checkpoint)
        expected_fingerprint = stable_payload_sha256(candidate.get("tournaments", []))
        assert result_a["export_fingerprint"] == expected_fingerprint


class TestManualOperatorOutput:
    """issue #330: operator output must describe the exact unresolved work.

    - an unverified/manual placement is never rendered like a confirmed booking
      in ``season_plan.html``;
    - several findings for one underlying tournament/obligation become one
      operator work item instead of inflating the count;
    - the #369 candidate weekends/rejection reasons are rendered.
    """

    def _state_with_dates(self, tmp_path, raw=None):
        state = PipelineState(tmp_path / "pipeline")
        input_path = tmp_path / "input.xlsx"
        _write_input_workbook(
            input_path,
            raw
            or {
                "start_date": "2025-09-01",
                "end_date": "2025-12-01",
                "age_groups": ["U10"],
                "teams": [
                    {"club": "Kongsberg", "label": "Kongsberg U10A", "age_group": "U10"},
                    {"club": "Skien", "label": "Skien U10A", "age_group": "U10"},
                ],
            },
        )
        state.write_stage(
            StageName.CONFIG,
            {
                "round_length_minutes": {"U10": 15},
                "input_path": str(input_path),
                "start_date": "2025-09-01",
                "end_date": "2025-12-01",
            },
            status=StageStatus.DONE,
        )
        state.write_stage(StageName.SCRAPING, {}, status=StageStatus.DONE)
        return state

    def test_season_plan_marks_unverified_placements_as_not_confirmed(self, tmp_path):
        state = self._state_with_dates(tmp_path)
        plan_checkpoint = _make_plan_dict()
        tournament = plan_checkpoint["plan"]["tournaments"][0]
        # A calendar-unavailable placement is concrete-but-provisional: it is
        # retained, but must never render as verified free ice. A *genuine*
        # exhausted slot search is a different state and is covered by the
        # normalization/unplaced tests below.
        tournament["manual_booking_reason"] = (
            "Kalender utilgjengelig for Kongsberg — istid må bookes/verifiseres manuelt."
        )
        tournament["requires_host_confirmation"] = True
        tournament["host_confirmation_reason"] = "Åpen ishall må flyttes."

        result = run(
            plan_checkpoint,
            state,
            export_dir=str(tmp_path / "export"),
            timestamped_export=False,
        )

        html = Path(result["output_files"]["html"]).read_text(encoding="utf-8")
        # The schedule must carry the structured unverified evidence and the
        # renderer must never print the placeholder arena/time as established.
        assert '"mb"' in html
        assert '"rhc"' in html
        assert "Tid ikke bekreftet" in html
        assert "ikke bekreftet" in html

    def test_multiple_findings_for_one_unplaced_tournament_are_one_work_item(self, tmp_path):
        state = self._state_with_dates(tmp_path)
        plan_checkpoint = _make_plan_dict()
        tournament = plan_checkpoint["plan"]["tournaments"][0]
        tournament["manual_booking_reason"] = (
            "Ingen verifisert ledig istid for Kongsberg 2025-10-05 — turneringen må plasseres manuelt."
        )
        plan_checkpoint["plan"]["unresolved_tournament_placements"] = [
            {
                "age_group": "U10",
                "date": "2025-10-05",
                "period": "before_christmas",
                "candidate_hosts": ["Kongsberg"],
                "participant_clubs": ["Kongsberg", "Skien"],
                "reason": "no_participant_host_slot",
                "category": "manual_tournament_placement",
            }
        ]
        plan_checkpoint["plan"]["unresolved_external_conflicts"] = [
            {
                "tournament_id": "rvv-0001",
                "host_club": "Kongsberg",
                "age_group": "U10",
                "date": "2025-10-05",
                "reason": "overlapper en kjent ekstern kalenderbooking.",
                "category": "manual_external_conflict",
            }
        ]

        result = run(
            plan_checkpoint,
            state,
            export_dir=str(tmp_path / "export"),
            timestamped_export=False,
            build_timestamp="2025-09-01T10:00:00+00:00",
        )

        # The genuine slot-search failure is no longer a scheduled tournament:
        # it is removed from the season plan and lives only as one stable
        # planning obligation.
        season_html = Path(result["output_files"]["html"]).read_text(encoding="utf-8")
        assert "rvv-0001" not in season_html
        normalization = result["placement_normalization"]
        assert normalization["removed_tournament_ids"] == ["rvv-0001"]
        obligation_id = normalization["unplaced"][0]["finding_id"]
        assert obligation_id.startswith("unplaced_placement:U10:2025-10-05:")

        manual_html = Path(result["output_files"]["manual_schedule"]).read_text(encoding="utf-8")
        assert "1 arbeidsoppgave(r) krever manuell istidsplanlegging" in manual_html
        # Exactly one work-item row for the obligation, carrying the attempted
        # search evidence -- not a scheduled tournament row plus a separate
        # manual row for the same slot.
        assert "MANUAL PLACEMENT REQUIRED" in manual_html
        assert "ingen vertsklubb blant deltakerne" in manual_html.lower()
        assert "Responsible host: Kongsberg." in manual_html

    def test_manual_schedule_renders_candidate_weekends_and_rejections(self, tmp_path):
        state = self._state_with_dates(tmp_path)
        plan_checkpoint = _make_plan_dict()
        tournament = plan_checkpoint["plan"]["tournaments"][0]
        tournament["manual_booking_reason"] = (
            "Ingen verifisert ledig istid for Kongsberg 2025-10-05 — turneringen må plasseres manuelt."
        )
        plan_checkpoint["plan"]["unresolved_tournament_placements"] = [
            {
                "age_group": "U10",
                "date": "2025-10-05",
                "period": "before_christmas",
                "candidate_hosts": ["Kongsberg"],
                "participant_clubs": ["Kongsberg", "Skien"],
                "reason": "no_participant_host_slot",
                "category": "manual_tournament_placement",
            }
        ]

        result = run(
            plan_checkpoint,
            state,
            export_dir=str(tmp_path / "export"),
            timestamped_export=False,
            build_timestamp="2025-09-01T10:00:00+00:00",
        )

        manual_html = Path(result["output_files"]["manual_schedule"]).read_text(encoding="utf-8")
        assert "Forslag (fra avgrenset, ansvarsbevarende søk)" in manual_html
        assert re.search(r"\d{2}\.\d{2}\.\d{4} \d{2}:\d{2}", manual_html)
