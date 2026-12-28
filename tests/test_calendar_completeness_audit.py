"""Every calendar tournament event is accounted for by the plan, or reported."""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from tournament_scheduler.application.canonical_season.calendars.completeness import calendar_completeness_audit
from tournament_scheduler.application.canonical_season.store_facade import (
    confirm_calendar_booking,
    load_schedule,
    promote_from_stage3,
    refresh_calendars,
)
from tournament_scheduler.booking.calendar_bookings import new_association_record
from tournament_scheduler.booking.interval_facts import event_fingerprint
from tournament_scheduler.booking.tournament_event_signals import event_relevance
from tournament_scheduler.cli.rvv_cli import main
from tournament_scheduler.pipeline import stage1_config, stage2_scraping
from tournament_scheduler.pipeline.state import PipelineState, StageName, StageStatus
from tournament_scheduler.testing.reviewed_export import build_problem_from_candidate, write_reviewed_stage4_export

CLUB = "Ringerike"
SEASON = "2026-2027"
SATURDAY = "2026-09-12"
AS_OF = date(2026, 9, 1)
ICE = {"U10": 120, "U12": 100}
WINDOW = ("2026-09-01", "2027-04-30")


def _tournament(t_id, *, age="U10", day=SATURDAY, start="10:00", cancelled=False, club=CLUB):
    row = {"id": t_id, "date": day, "arena": "Hall", "age_group": age, "host_club": club,
           "teams": [], "games": [], "start_time": start}
    return {**row, "cancelled": True} if cancelled else row


def _event(title, *, day=SATURDAY, start="10:00", end="12:00"):
    return {"date": day, "start": start, "end": end, "calendar_event": title, "availability": "fixed_busy"}


def _fingerprint(event, club=CLUB):
    return event_fingerprint({**event, "club": club})


def _audit(tournaments, events, *, status="known", integrity="complete", proven=True, decisions=None,
           fetched_at=None, configured=(CLUB,), club=CLUB, as_of=AS_OF, observed=WINDOW):
    problem = {
        "start_date": WINDOW[0], "end_date": WINDOW[1], "ice_time_minutes": dict(ICE),
        "club_calendar_status": {club: status}, "club_busy_intervals": {club: events},
        "club_source_integrity": {club: integrity}, "club_coverage_proven": {club: proven},
        "club_source_integrity_details": {
            club: {"observed_start": observed[0], "observed_end": observed[1], "reasons": []}
        },
    }
    fetched_at = fetched_at or datetime.now(timezone.utc).isoformat()
    sources = [{"name": name, "club": name, "type": "ical", "url": "u", "fetched_at": fetched_at} for name in (club,)]
    policy = {"sources": [{"name": name, "club": name, "type": "ical", "url": "u"} for name in configured]}
    schedule = {
        "plan": {"start_date": WINDOW[0], "end_date": WINDOW[1], "tournaments": tournaments},
        "verification_context": {
            "problem": problem, "calendar_evidence": {"sources": sources, "source_policy": policy},
        },
    }
    service = SimpleNamespace(load=lambda season: SimpleNamespace(schedule=schedule, decisions=decisions or {}))
    return calendar_completeness_audit(service, season=SEASON, as_of=as_of)


def _row(report, title):
    (row,) = [row for row in report["events"] if row["title"] == title]
    return row


def _association(event, tournament):
    return new_association_record(
        event={**event, "club": CLUB}, tournament=tournament, actor="t", note="", source_revision="r",
        problem={"ice_time_minutes": ICE},
    )


def test_matched_event_names_the_tournament_and_makes_the_season_complete():
    report = _audit([_tournament("t1")], [_event("U10 Turnering"), _event("U18 - Comet", start="15:00", end="17:00")])

    row = _row(report, "U10 Turnering")
    assert (row["disposition"], row["reason"], row["tournament_ids"]) == ("matched_to_plan", "same_slot_identity", ["t1"])
    assert row["event_fingerprint"] == _fingerprint(_event("U10 Turnering"))
    assert _row(report, "U18 - Comet")["disposition"] == "not_rvv_tournament"
    assert (report["status"], report["exit_code"], report["complete"]) == ("COMPLETE", 0, True)


def test_shifted_event_on_the_same_day_still_matches():
    report = _audit([_tournament("t1")], [_event("Serieturnering U10", start="11:00", end="13:00")])
    assert _row(report, "Serieturnering U10")["tournament_ids"] == ["t1"]


def test_accepted_association_is_the_match_basis():
    event, tournament = _event("Lokal cup"), _tournament("t1")
    report = _audit([tournament], [event], decisions={"calendar_booking_associations": [_association(event, tournament)]})
    assert _row(report, "Lokal cup")["reason"] == "accepted_calendar_association"


def test_accepted_event_whose_tournament_left_the_plan_is_unmatched():
    event = _event("Lokal cup")
    report = _audit([], [event], decisions={"calendar_booking_associations": [_association(event, _tournament("gone"))]})
    row = _row(report, "Lokal cup")
    assert (row["disposition"], row["reason"]) == ("unmatched_calendar_event", "accepted_tournament_missing_from_plan")


def test_unmatched_tournament_event_fails_the_audit():
    report = _audit([_tournament("t1")], [_event("U10 Turnering"), _event("U12 Turnering", start="13:00", end="14:40")])

    row = _row(report, "U12 Turnering")
    assert (row["disposition"], row["reason"]) == ("unmatched_calendar_event", "no_plan_tournament_accounts_for_event")
    assert (report["status"], report["exit_code"]) == ("INCOMPLETE", 1)


def test_moved_tournament_candidate_is_ambiguous_not_guessed():
    report = _audit([_tournament("t1")], [_event("U10 Turnering", day="2026-09-13")])
    row = _row(report, "U10 Turnering")
    assert (row["disposition"], row["reason"], row["tournament_ids"]) == (
        "ambiguous", "possible_changed_slot_of_plan_tournament", ["t1"],
    )
    assert report["exit_code"] == 1


def test_an_accounted_for_tournament_is_not_offered_to_another_days_event():
    report = _audit([_tournament("t1")], [_event("U10 Turnering"), _event("Serierunde U10", day="2026-09-13")])
    assert _row(report, "Serierunde U10")["disposition"] == "unmatched_calendar_event"


def test_two_events_for_one_tournament_are_both_ambiguous():
    report = _audit(
        [_tournament("t1")], [_event("U10 Turnering"), _event("Serierunde U10", start="11:00", end="13:00")]
    )
    assert {row["reason"] for row in report["events"]} == {"multiple_events_claim_the_same_tournament"}
    assert report["counts"]["ambiguous"] == 2


def test_second_event_cannot_take_a_tournament_with_an_accepted_owner():
    event, tournament = _event("U10 Turnering"), _tournament("t1")
    report = _audit(
        [tournament], [event, _event("Serierunde U10", start="11:00", end="13:00")],
        decisions={"calendar_booking_associations": [_association(event, tournament)]},
    )
    assert _row(report, "U10 Turnering")["disposition"] == "matched_to_plan"
    assert _row(report, "Serierunde U10")["reason"] == "tournament_already_owned_by_another_event"


def test_event_accepted_for_two_tournaments_is_ambiguous():
    event = _event("U10 Turnering", end="16:00")
    tournaments = [_tournament("t1"), _tournament("t2", start="13:00")]
    records = [_association(event, tournament) for tournament in tournaments]
    row = _row(_audit(tournaments, [event], decisions={"calendar_booking_associations": records}), "U10 Turnering")
    assert (row["reason"], row["tournament_ids"]) == ("event_has_multiple_accepted_owners", ["t1", "t2"])


@pytest.mark.parametrize(
    ("title", "disposition"),
    [("Turnering U10 og U12", "matched_to_plan"), ("Miniputt", "ambiguous")],
)
def test_group_booking_matches_only_when_the_title_names_every_tournament(title, disposition):
    tournaments = [_tournament("t1"), _tournament("t2", age="U12", start="12:00")]
    row = _row(_audit(tournaments, [_event(title, end="14:00")]), title)
    assert (row["disposition"], row["tournament_ids"]) == (disposition, ["t1", "t2"])


def test_event_whose_only_counterpart_is_cancelled_is_not_a_match():
    report = _audit([_tournament("t1", cancelled=True)], [_event("U10 Turnering")])
    row = _row(report, "U10 Turnering")
    assert (row["disposition"], row["reason"]) == (
        "unmatched_calendar_event", "corresponds_only_to_cancelled_tournament",
    )
    assert row["tournament_ids"] == []
    assert row["cancelled_tournament_ids"] == ["t1"]


def test_association_left_on_a_cancelled_tournament_is_surfaced():
    event, tournament = _event("Istid"), _tournament("t1")
    report = _audit(
        [{**tournament, "cancelled": True}], [event],
        decisions={"calendar_booking_associations": [_association(event, tournament)]},
    )
    assert _row(report, "Istid")["cancelled_tournament_ids"] == ["t1"]
    assert report["exit_code"] == 1


def test_unlabelled_sibling_booking_follows_its_tournament():
    events = [_event("U10 Turnering"), _event("Jar")]
    assert _row(_audit([_tournament("t1")], events), "Jar")["reason"] == "co_booked_with_matched_tournament"
    alone = _row(_audit([_tournament("t1")], events[1:]), "Jar")
    assert (alone["disposition"], alone["reason"]) == ("ambiguous", "fills_plan_slot_without_tournament_identity")


@pytest.mark.parametrize(
    ("overrides", "blocker"),
    [
        ({"status": "source_review_required", "proven": False}, "source_coverage_not_proven"),
        ({"integrity": "partial"}, "source_integrity_not_complete"),
        ({"observed": ("2026-09-01", "2026-09-05")}, "tournament_window_not_covered"),
        ({"fetched_at": "2026-01-01T00:00:00+00:00"}, "evidence_not_fresh"),
    ],
)
def test_incomplete_source_blocks_the_verdict_but_observed_events_keep_dispositions(overrides, blocker):
    report = _audit([_tournament("t1")], [_event("U10 Turnering")], **overrides)
    assert blocker in report["sources"][0]["blockers"]
    assert (report["status"], report["exit_code"]) == ("NOT_CHECKABLE", 2)
    assert _row(report, "U10 Turnering")["disposition"] == "matched_to_plan"


def test_untrusted_source_events_are_not_checkable():
    report = _audit([_tournament("t1")], [_event("Booket")], status="untrusted")
    assert _row(report, "Booket")["disposition"] == "not_checkable"
    assert report["exit_code"] == 2


def test_configured_club_without_evidence_is_not_checkable():
    report = _audit([_tournament("t1")], [_event("U10 Turnering")], configured=(CLUB, "Jutul"))
    assert report["not_checkable_clubs"] == ["Jutul"]
    assert report["exit_code"] == 2


def test_past_events_are_reported_without_affecting_the_verdict():
    report = _audit(
        [_tournament("t1", day="2026-10-10")],
        [_event("U10 Turnering", day="2026-10-10"), _event("U12 Turnering")], as_of=date(2026, 10, 1),
    )
    assert _row(report, "U12 Turnering")["completed"] is True
    assert report["completed_counts"]["unmatched_calendar_event"] == 1
    assert report["exit_code"] == 0


@pytest.mark.parametrize(
    ("title", "times", "verdict", "reason"),
    [
        ("Seerieturnering U12", ("12:00", "13:40"), "plausible", "title_names_a_tournament"),
        ("U10 (2017)", ("13:30", "15:50"), "plausible", "miniputt_age_group_with_tournament_length_weekend_block"),
        ("U10 (2017)", ("13:30", "14:50"), "unrelated", "no_tournament_indication"),
        ("U10: Skien, Jar, Jutul", ("12:00", "13:00"), "plausible", "title_lists_participating_teams"),
        ("Turnering U14", ("12:00", "14:00"), "unrelated", "title_names_only_other_age_groups"),
        ("U15A - Jar", ("12:00", "14:00"), "unrelated", "title_names_only_other_age_groups"),
        ("Nasjonalt kunstløpstevne", ("12:00", "14:00"), "unrelated", "title_names_another_activity"),
        ("Region stevne", ("12:00", "14:00"), "plausible", "title_names_an_unspecified_competition"),
        ("Supercup", ("07:00", "20:00"), "unrelated", "unspecified_competition_outside_miniputt_tournament_length"),
        ("Booking", ("12:00", "14:00"), "unidentified", "unlabelled_tournament_length_weekend_booking"),
    ],
)
def test_event_relevance_states_a_reason(title, times, verdict, reason):
    result = event_relevance({**_event(title, start=times[0], end=times[1]), "club": CLUB}, ice_time_minutes=ICE)
    assert (result.verdict, result.reason) == (verdict, reason)


def test_configured_club_rule_rules_an_event_out():
    result = event_relevance({**_event("Åpen ishall"), "club": "Kongsberg"}, ice_time_minutes=ICE)
    assert (result.verdict, result.reason) == ("unrelated", "configured_club_event_rule")


def test_repeated_unlabelled_weekly_slot_is_standing_use():
    first = date.fromisoformat(SATURDAY)
    events = [_event("Booking", start="18:00", end="20:00", day=str(first + timedelta(weeks=n))) for n in range(4)]
    assert _audit([], events)["counts"]["not_rvv_tournament"] == 4
    assert _audit([], events[:3])["counts"]["not_checkable"] == 3


# --- canonical store, scrape and CLI -------------------------------------------------


def _promoted_season(tmp_path: Path) -> Path:
    labels = ["A1", "B1", "C1", "D1"]
    pairs = [("A1", "B1"), ("C1", "D1"), ("A1", "C1"), ("B1", "D1"), ("A1", "D1"), ("B1", "C1")]
    tournament = {
        **_tournament("t1"),
        "teams": [{"club": CLUB if label == "A1" else label[0], "label": label, "age_group": "U10"} for label in labels],
        "games": [
            {"home": home, "away": away, "parallel_slot": n % 2, "round_number": n // 2 + 1}
            for n, (home, away) in enumerate(pairs)
        ],
    }
    candidate = {"schema_version": 1, "start_date": WINDOW[0], "end_date": WINDOW[1], "tournaments": [tournament]}
    state = PipelineState(tmp_path / ".pipeline")
    state.write_stage(StageName.PLANNING, {"plan": candidate}, status=StageStatus.DONE)
    problem = build_problem_from_candidate(candidate)
    problem.update(ice_time_minutes=dict(ICE), round_length_minutes={"U10": 30}, parallel_games={"U10": 2},
                   rounds_per_tournament={"U10": 3})
    write_reviewed_stage4_export(state, problem=problem)
    promote_from_stage3(work_dir=tmp_path / ".pipeline", root=tmp_path / "season", actor="tester")
    return tmp_path / "season"


def _stub_scrape(monkeypatch, titles_and_starts):
    source = {"name": CLUB, "type": "ical", "url": "https://example.test/feed.ics"}
    events = [
        {"date": "12.09.2026", "name": title, "datetime": f"{SATURDAY}T{start}:00", "duration_hours": 2.0}
        for title, start in titles_and_starts
    ]

    def fake_scrape(config, state, start_date, end_date, **kwargs):
        assert kwargs["force_refresh"] is True
        integrity = {"status": "complete", "coverage_proven": True, "observed_start": WINDOW[0],
                     "observed_end": WINDOW[1], "event_count": len(events)}
        return {
            "sources": [{**source, "events": events, "event_count": len(events), "blocked": False,
                         "block_reason": "", "integrity": integrity}],
            "events_by_club": {CLUB: events}, "club_calendar_status": {CLUB: "known"},
            "club_source_integrity": {CLUB: "complete"}, "club_coverage_proven": {CLUB: True},
            "blocked": [], "empty_sources": [], "cached": [], "start_date": WINDOW[0], "end_date": WINDOW[1],
        }

    monkeypatch.setattr(stage1_config, "run", lambda *args, **kwargs: {})
    monkeypatch.setattr(stage1_config, "load_effective_config", lambda *args, **kwargs: {"sources": [dict(source)]})
    monkeypatch.setattr(stage2_scraping, "run", fake_scrape)


def _files(root: Path) -> dict[str, bytes]:
    return {str(path.relative_to(root)): path.read_bytes() for path in root.rglob("*") if path.is_file()}


def _cli(root: Path, capsys, *extra: str) -> tuple[int, dict]:
    capsys.readouterr()
    code = main(["season", "audit-calendar-completeness", "--season", SEASON, "--root", str(root),
                 "--as-of", AS_OF.isoformat(), "--json", *extra])
    return code, json.loads(capsys.readouterr().out)


def test_omitted_calendar_tournament_fails_although_every_plan_tournament_reconciles(tmp_path, monkeypatch, capsys):
    root = _promoted_season(tmp_path)
    _stub_scrape(monkeypatch, [("U10 Turnering", "10:00")])
    refresh_calendars(season=SEASON, root=root, actor="tester")
    problem = load_schedule(SEASON, root=root)["verification_context"]["problem"]
    (event,) = problem["club_busy_intervals"][CLUB]
    confirm_calendar_booking(
        season=SEASON, root=root, event_fingerprint=_fingerprint(event), tournament_id="t1", actor="tester"
    )
    code, report = _cli(root, capsys)
    assert (code, report["status"]) == (0, "COMPLETE")

    _stub_scrape(monkeypatch, [("U10 Turnering", "10:00"), ("Serieturnering U12", "14:00")])
    refresh_calendars(season=SEASON, root=root, actor="tester")
    before = _files(root)
    code, report = _cli(root, capsys)

    assert (code, report["status"], report["exit_code"]) == (1, "INCOMPLETE", 1)
    assert _row(report, "U10 Turnering")["reason"] == "accepted_calendar_association"
    assert _row(report, "Serieturnering U12")["disposition"] == "unmatched_calendar_event"
    assert _files(root) == before


def test_refresh_audits_a_forced_scrape_without_changing_canonical_files(tmp_path, monkeypatch, capsys):
    root = _promoted_season(tmp_path)
    before = _files(root)
    _stub_scrape(monkeypatch, [("U10 Turnering", "10:00"), ("Serieturnering U12", "14:00")])

    code, report = _cli(root, capsys, "--refresh")

    assert (code, report["evidence_origin"]) == (1, "fresh_uncommitted_scrape")
    assert _row(report, "Serieturnering U12")["disposition"] == "unmatched_calendar_event"
    assert _files(root) == before


def test_refresh_does_not_trust_a_scrape_that_lost_most_of_its_events(tmp_path, monkeypatch, capsys):
    root = _promoted_season(tmp_path)
    _stub_scrape(monkeypatch, [(f"Trening {n}", f"{8 + n % 12:02d}:{n % 4}5") for n in range(40)])
    refresh_calendars(season=SEASON, root=root, actor="tester")
    _stub_scrape(monkeypatch, [("U10 Turnering", "10:00")])

    code, report = _cli(root, capsys, "--refresh")

    assert (code, report["sources"][0]["source_integrity"]) == (2, "suspicious")


def test_json_contract_and_human_verdict(tmp_path, monkeypatch, capsys):
    root = _promoted_season(tmp_path)
    _stub_scrape(monkeypatch, [("Serieturnering U12", "14:00")])
    refresh_calendars(season=SEASON, root=root, actor="tester")
    _, report = _cli(root, capsys)

    assert report["schema_version"] == 1
    assert set(report) == {
        "schema_version", "season", "canonical_state_revision", "as_of", "evidence_origin", "status", "complete",
        "exit_code", "counts", "completed_counts", "matched_tournament_count", "not_checkable_clubs", "sources",
        "events", "limitations",
    }
    assert set(report["counts"]) == {
        "matched_to_plan", "ambiguous", "unmatched_calendar_event", "not_rvv_tournament", "not_checkable",
    }
    assert {"event_fingerprint", "club", "date", "start", "end", "title", "disposition", "reason", "signal",
            "tournament_ids", "cancelled_tournament_ids", "tournaments", "occurrences", "completed", "review"} == set(
        report["events"][0]
    )
    assert main(["season", "audit-calendar-completeness", "--season", SEASON, "--root", str(root),
                 "--as-of", AS_OF.isoformat()]) == 1
    text = capsys.readouterr().out
    assert "Verdict: INCOMPLETE" in text
    assert "UNMATCHED CALENDAR EVENTS" in text
    assert "Serieturnering U12" in text


def test_missing_season_is_not_checkable_and_machine_readable(tmp_path, capsys):
    code, report = _cli(tmp_path / "missing", capsys)
    assert (code, report["status"], report["complete"]) == (2, "NOT_CHECKABLE", False)
    assert "not found" in report["error"]


# --- reviewed events -----------------------------------------------------------------


def _review(event, reason="Privat cup"):
    return {"event_fingerprint": _fingerprint(event), "reason": reason, "actor": "t"}


def test_reviewed_event_no_longer_fails_the_audit_until_it_changes():
    event = _event("U12 Turnering", start="13:00", end="14:40")
    decisions = {"reviewed_calendar_events": [_review(event)]}

    report = _audit([_tournament("t1")], [_event("U10 Turnering"), event], decisions=decisions)
    row = _row(report, "U12 Turnering")
    assert (row["disposition"], row["reason"], row["review"]["reason"]) == (
        "not_rvv_tournament", "reviewed_as_unrelated", "Privat cup",
    )
    assert report["status"] == "COMPLETE"

    moved = {**event, "start": "13:30"}
    report = _audit([_tournament("t1")], [_event("U10 Turnering"), moved], decisions=decisions)
    assert _row(report, "U12 Turnering")["disposition"] == "unmatched_calendar_event"


def test_ruling_out_one_of_two_claimants_matches_the_other():
    other = _event("Serierunde U10", start="11:00", end="13:00")
    report = _audit([_tournament("t1")], [_event("U10 Turnering"), other],
                    decisions={"reviewed_calendar_events": [_review(other)]})
    assert _row(report, "U10 Turnering")["disposition"] == "matched_to_plan"
    assert report["status"] == "COMPLETE"


def test_review_never_hides_a_matched_event():
    event = _event("U10 Turnering")
    report = _audit([_tournament("t1")], [event], decisions={"reviewed_calendar_events": [_review(event)]})
    row = _row(report, "U10 Turnering")
    assert (row["disposition"], row["review"]) == ("matched_to_plan", None)


def _review_cli(root: Path, capsys, event: str, *extra: str) -> tuple[int, str]:
    capsys.readouterr()
    code = main(["season", "review-calendar-event", "--season", SEASON, "--root", str(root), "--event", event,
                 "--reason", "Klubbens egen cup", "--actor", "tester", *extra])
    captured = capsys.readouterr()
    return code, captured.out + captured.err


def test_review_command_records_repeats_and_withdraws(tmp_path, monkeypatch, capsys):
    root = _promoted_season(tmp_path)
    _stub_scrape(monkeypatch, [("U10 Turnering", "10:00"), ("Serieturnering U12", "14:00")])
    refresh_calendars(season=SEASON, root=root, actor="tester")
    plan = load_schedule(SEASON, root=root)["plan"]
    _, report = _cli(root, capsys)
    unmatched = _row(report, "Serieturnering U12")["event_fingerprint"][:12]

    before = _files(root)
    assert _review_cli(root, capsys, unmatched, "--dry-run")[0] == 0
    assert _files(root) == before

    assert _review_cli(root, capsys, unmatched)[0] == 0
    assert _cli(root, capsys)[0] == 0
    assert load_schedule(SEASON, root=root)["plan"] == plan
    assert main(["season", "audit-calendar-completeness", "--season", SEASON, "--root", str(root),
                 "--as-of", AS_OF.isoformat()]) == 0
    assert "Klubbens egen cup (tester)" in capsys.readouterr().out

    code, output = _review_cli(root, capsys, unmatched)
    assert code == 0 and json.loads(output)["changed"] is False

    assert _review_cli(root, capsys, unmatched, "--withdraw")[0] == 0
    assert _cli(root, capsys)[0] == 1


def test_review_command_refuses_matched_unknown_and_vague_events(tmp_path, monkeypatch, capsys):
    root = _promoted_season(tmp_path)
    _stub_scrape(monkeypatch, [("U10 Turnering", "10:00")])
    refresh_calendars(season=SEASON, root=root, actor="tester")
    _, report = _cli(root, capsys)
    matched = _row(report, "U10 Turnering")["event_fingerprint"]
    before = _files(root)

    for event, message in ((matched, "matched to t1"), ("0" * 12, "refresh-calendars"), ("abc", "at least 12")):
        code, output = _review_cli(root, capsys, event)
        assert code != 0 and message in output
    assert _files(root) == before
