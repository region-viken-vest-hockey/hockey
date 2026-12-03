"""Regressions for evidence diagnostics, identity, report time and inspection."""

from copy import deepcopy
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import Mock
import time

import pytest

from tournament_scheduler.application.canonical_season.calendars.status import booking_status_report
from tournament_scheduler.booking.calendar_evidence import club_calendar_fingerprint, event_fingerprint
from tournament_scheduler.booking.calendar_observations import calendar_evidence_change_diagnostic
from tournament_scheduler.booking.evidence_freshness import evidence_freshness
from tournament_scheduler.cli.season_reporting_command import _cmd_season_inspect_tournament
from tournament_scheduler.pipeline.cache_manager import ScrapedDataCache
from tournament_scheduler.pipeline.source_health import compute_source_health
from tournament_scheduler.pipeline.state import PipelineState, StageName, StageStatus
from tests.test_booking_assessment import _event, _plan, _problem, _tournament


def test_evidence_change_diagnostic_reports_only_supported_facts():
    event = _event("2026-09-12", "10:00", "12:00")
    problem = _problem([event], status="known", complete=True)
    record = {"calendar_fingerprint": "older-source", "event_fingerprint": event_fingerprint(event)}
    assert calendar_evidence_change_diagnostic(record, problem=problem, club="A") is None
    assert "identity is unavailable" in calendar_evidence_change_diagnostic(
        {"calendar_fingerprint": "older-source"}, problem=problem, club="A")
    assert "evidence is unavailable" in calendar_evidence_change_diagnostic(record, problem=None, club="A")
    # An empty readable snapshot and a changed event both lose the fingerprint;
    # neither establishes real-world removal or a new match for the old identity.
    empty = _problem([], status="known", complete=True)
    changed = deepcopy(problem)
    changed["club_busy_intervals"]["A"][0]["end"] = "13:00"
    for current in (empty, changed):
        diagnostic = calendar_evidence_change_diagnostic(record, problem=current, club="A")
        assert "not found in current evidence" in diagnostic
        assert "change or removal is not established" in diagnostic
    record["calendar_fingerprint"] = club_calendar_fingerprint(empty, "A")
    assert calendar_evidence_change_diagnostic(record, problem=empty, club="A") is None
    assert "cause is unavailable" in calendar_evidence_change_diagnostic({}, problem=problem, club="A")


def _health(tmp_path, configured, observed, *, cache=None, history=None):
    state = PipelineState(tmp_path)
    state.write_stage(StageName.CONFIG, {"sources": configured}, status=StageStatus.DONE)
    state.write_stage(StageName.SCRAPING, {"sources": observed}, status=StageStatus.DONE)
    ScrapedDataCache(str(tmp_path)).write({"sources": cache or {}, "previous_sources": history or {}})
    return compute_source_health(str(tmp_path))


def _poisoned_entry(source):
    return {**source, "scrape_timestamp": "2020-01-01T00:00:00Z", "event_count": 50,
            "events": [{"date": "05.09.2026", "datetime": "2026-09-05T00:00:00",
                        "name": "Other feed", "duration_hours": 1.0,
                        "arena": "Varner Arena"} for _ in range(30)]}


def _diagnostic_spies(monkeypatch):
    from tournament_scheduler.pipeline import source_health

    spies = {}
    for name in ("duplicate_ratio", "hardcoded_value_signal", "non_schedulable_arena_signal", "evaluate_source_integrity"):
        spies[name] = Mock(wraps=getattr(source_health, name))
        monkeypatch.setattr(source_health, name, spies[name])
    return spies


def _assert_no_foreign_diagnostic_inputs(spies, source, result):
    assert not any(item.startswith("previous_event_count=") for item in result.evidence)
    assert spies["duplicate_ratio"].call_args.args[0] == []
    assert spies["hardcoded_value_signal"].call_args.args[0] == []
    assert spies["non_schedulable_arena_signal"].call_args.args[1] == []
    integrity_call = spies["evaluate_source_integrity"].call_args
    assert integrity_call.args[0] == source
    assert integrity_call.kwargs["previous_event_count"] is None
    assert result.status == "ok"
    assert result.problems == []


def test_same_name_feeds_do_not_share_cache_age(tmp_path, monkeypatch):
    spies = _diagnostic_spies(monkeypatch)
    first = {"name": "Frisk Asker", "type": "ical", "url": "one"}
    second = {**first, "url": "two"}
    poison = {first["name"]: _poisoned_entry(first)}
    results = _health(tmp_path, [first, second], [first, second], cache=poison, history=poison)
    assert "last_scraped_at=2020-01-01T00:00:00Z" in results[0].evidence
    assert results[0].problems  # Foreign events really do trigger diagnostics for their own feed.
    assert "last_scraped_at=None" in results[1].evidence
    assert "freshness_reason=scrape_time_missing" in results[1].evidence
    _assert_no_foreign_diagnostic_inputs(spies, second, results[1])


def test_changed_url_and_legacy_cache_cannot_establish_age(tmp_path, monkeypatch):
    spies = _diagnostic_spies(monkeypatch)
    source = {"name": "Frisk Asker", "type": "ical", "url": "new"}
    for entry in ({**source, "url": "old"}, {"name": source["name"]}):
        poison = {source["name"]: _poisoned_entry(entry)}
        results = _health(tmp_path, [source], [], history=poison)
        assert "last_scraped_at=None" in results[0].evidence
        assert "not evaluated" in results[0].summary
        # Also exercise evaluated rows: no historical count, fallback events or
        # legacy integrity input may come from the old URL/identity-less cache.
        evaluated, = _health(tmp_path, [source], [source], cache=poison, history=poison)
        _assert_no_foreign_diagnostic_inputs(spies, source, evaluated)


def test_existing_cache_config_hash_establishes_source_identity(tmp_path):
    source = {"name": "shared", "type": "ical", "url": "feed"}
    cache = ScrapedDataCache(str(tmp_path))
    cache.build_from_checkpoint({"sources": [source]}, {"sources": [{**source, "events": []}]})
    entry = cache.read()["sources"]["shared"]
    assert "type" not in entry  # Existing generations bind type via config hash.
    result, = _health(tmp_path, [source], [source], cache={"shared": entry})
    assert f"last_scraped_at={entry['scrape_timestamp']}" in result.evidence


@pytest.mark.skipif(not hasattr(time, "tzset"), reason="runtime does not support process timezone changes")
def test_legacy_naive_timestamp_uses_process_local_timezone(monkeypatch):
    monkeypatch.setenv("TZ", "Etc/GMT-2")  # POSIX spelling means UTC+02:00.
    try:
        time.tzset()
        now = datetime(2026, 9, 3, tzinfo=timezone.utc)
        assert evidence_freshness("2026-09-02T23:00:00", now=now)["age_hours"] == 3
        assert evidence_freshness("2026-09-02T23:00:00Z", now=now)["age_hours"] == 1
    finally:
        monkeypatch.undo()
        time.tzset()


def test_report_uses_one_reference_time_for_identical_source_evidence(monkeypatch):
    now = datetime(2026, 9, 3, tzinfo=timezone.utc)
    clock = Mock()
    clock.now.side_effect = [now, now + timedelta(hours=1)]
    monkeypatch.setattr("tournament_scheduler.application.canonical_season.calendars.status.datetime", clock)
    problem = _problem([], status="known", complete=True)
    monkeypatch.setattr("tournament_scheduler.application.canonical_season.calendars.status._resolve_plan_problem", lambda *_: problem)
    source = {"name": "A", "type": "ical", "url": "feed", "fetched_at": "2026-09-02T00:00:00Z"}
    snapshot = SimpleNamespace(schedule={"plan": _plan([_tournament("one"), _tournament("two")]),
        "verification_context": {"calendar_evidence": {"sources": [source]}}}, decisions={})
    report = booking_status_report(SimpleNamespace(load=lambda _: snapshot), season="test")
    left, right = report["tournaments"]
    assert left["calendar_sources"] == right["calendar_sources"]
    assert left["calendar_sources"][0]["age_hours"] == 24
    clock.now.assert_called_once_with(timezone.utc)


def test_pipeline_report_uses_one_clock_for_identical_threshold_timestamps(tmp_path, monkeypatch):
    now = datetime(2026, 9, 3, tzinfo=timezone.utc)
    clock = Mock()
    clock.now.side_effect = [now, now + timedelta(hours=1)]
    monkeypatch.setattr("tournament_scheduler.pipeline.source_health.datetime", clock)
    monkeypatch.setenv("RVV_CALENDAR_STALE_HOURS", "24")
    sources = [{"name": name, "type": "ical", "url": name} for name in ("A", "B")]
    cache = {source["name"]: {**source, "scrape_timestamp": "2026-09-02T00:00:00Z"} for source in sources}
    results = _health(tmp_path, sources, sources, cache=cache)
    for result in results:
        assert "freshness_reason=fresh" in result.evidence
        assert "cache_age=1d" in result.evidence
    clock.now.assert_called_once_with(timezone.utc)


@pytest.mark.parametrize("timestamp,reason", [(None, "scrape_time_missing"),
    ("bad", "scrape_time_invalid"), ("2027-01-01T00:00:00Z", "scrape_time_in_future")])
def test_unknown_pipeline_timestamp_displays_unknown_age(tmp_path, monkeypatch, timestamp, reason):
    clock = Mock()
    clock.now.return_value = datetime(2026, 9, 3, tzinfo=timezone.utc)
    monkeypatch.setattr("tournament_scheduler.pipeline.source_health.datetime", clock)
    source = {"name": "A", "type": "ical", "url": "feed"}
    result, = _health(tmp_path, [source], [source], cache={"A": {**source, "scrape_timestamp": timestamp}})
    assert f"freshness_reason={reason}" in result.evidence
    assert "cache_age=ukjent" in result.evidence
    assert "cache_age=0s" not in result.evidence


def test_human_inspection_keeps_full_authority_and_evidence_provenance(monkeypatch, capsys):
    booking = {"tournament_id": "one", "operational_state": "booked", "status": "manually_booked",
        "authority": "manual_club_confirmation", "evidence": {"checked_by": "operator", "reference": "email-123"},
        "source_assertion_id": "assertion-456", "calendar_evidence": {"event_fingerprint": "fp-789"},
        "calendar_attention": ["Readable advisory detail"]}
    monkeypatch.setattr("tournament_scheduler.application.canonical_season.store_facade.tournament_inspection", lambda **_: {"booking": booking})
    args = SimpleNamespace(season="test", tournament_id="one", root="unused", json=False)
    assert _cmd_season_inspect_tournament(args) == 0
    text = capsys.readouterr().out
    for value in ("email-123", "operator", "assertion-456", "fp-789", "Readable advisory detail"):
        assert value in text
