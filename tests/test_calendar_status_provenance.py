"""Canonical provenance must not be replaced by a fresh, partial pipeline cache."""

from copy import deepcopy
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from tournament_scheduler.application.canonical_season.calendars.status import _attention, _source_rows, booking_status_report
from tournament_scheduler.booking.evidence_freshness import evidence_freshness
from tournament_scheduler.cli.booking_status_text import format_host_club_booking_status
from tournament_scheduler.pipeline.cache_manager import ScrapedDataCache
from tournament_scheduler.pipeline.source_health import compute_source_health
from tournament_scheduler.pipeline.state import PipelineState, StageName, StageStatus
from tests.test_booking_assessment import _event, _plan, _problem, _tournament


def test_freshness_threshold_and_unknown_times(monkeypatch):
    monkeypatch.setenv("RVV_CALENDAR_STALE_HOURS", "48")
    now = datetime(2026, 9, 3, tzinfo=timezone.utc)
    assert evidence_freshness("2026-09-01T00:00:00+00:00", now=now)["stale"] is False
    assert evidence_freshness("2026-08-31T23:59:00Z", now=now)["stale"] is True
    assert evidence_freshness(None, now=now)["age_hours"] is None
    assert evidence_freshness("bad", now=now)["freshness_reason"] == "scrape_time_invalid"
    assert evidence_freshness("2027-01-01", now=now)["freshness_reason"] == "scrape_time_in_future"
    monkeypatch.setenv("RVV_CALENDAR_STALE_HOURS", "nan")
    with pytest.raises(ValueError, match="finite non-negative"):
        evidence_freshness(None)


def test_sources_status_includes_configured_sources_outside_partial_snapshot(tmp_path):
    state = PipelineState(tmp_path)
    state.write_stage(StageName.CONFIG, {"sources": [
        {"name": "A", "type": "ical", "url": "a"},
        {"name": "B", "type": "ical", "url": "b"},
    ]}, status=StageStatus.DONE)
    state.write_stage(StageName.SCRAPING, {"sources": [
        {"name": "A", "type": "ical", "url": "a", "event_count": 2},
    ]}, status=StageStatus.DONE)
    ScrapedDataCache(str(tmp_path)).write({"previous_sources": {
        "B": {"name": "B", "type": "ical", "url": "b", "scrape_timestamp": "2020-01-01T00:00:00Z"},
    }})
    results = compute_source_health(str(tmp_path))
    assert [item.capability for item in results] == ["source_health:A", "source_health:B"]
    assert "not evaluated" in results[1].summary
    assert "freshness_reason=stale_calendar_evidence" in results[1].evidence
    assert "last_scraped_at=2020-01-01T00:00:00Z" in results[1].evidence


def test_configured_sources_visible_before_first_scrape(tmp_path):
    PipelineState(tmp_path).write_stage(StageName.CONFIG, {"sources": [{"name": "B"}]}, status=StageStatus.DONE)
    result, = compute_source_health(str(tmp_path))
    assert result.status == "warning"
    assert "freshness_reason=scrape_time_missing" in result.evidence


def test_canonical_report_names_age_and_partial_cause_without_changing_booking(monkeypatch, tmp_path):
    problem = _problem([_event("2026-09-12", "10:00", "12:00")], status="untrusted", complete=False)
    problem["club_source_integrity_details"] = {"A": {"reasons": ["Only September was observed"]}}
    source = {"name": "A", "type": "ical", "url": "a", "fetched_at": "2020-01-01T00:00:00Z"}
    schedule = {"plan": _plan([_tournament("t1")]), "verification_context": {
        "calendar_evidence": {"sources": [source]},
    }}
    original = deepcopy(schedule)
    monkeypatch.setattr("tournament_scheduler.application.canonical_season.calendars.status._resolve_plan_problem", lambda *_: problem)
    snapshot = SimpleNamespace(schedule=schedule, decisions={})
    service = SimpleNamespace(load=lambda _: snapshot)
    monkeypatch.chdir(tmp_path)  # No pipeline cache or live season dependency.
    report = booking_status_report(service, season="2026-2027", host_club="A")
    row, = report["tournaments"]
    assert row["calendar_sources"][0]["stale"] is True
    assert row["calendar_sources"][0]["last_scraped_at"] == source["fetched_at"]
    assert "Only September was observed" in row["calendar_attention"]
    assert any("untrusted" in cause for cause in row["calendar_attention"])
    text = format_host_club_booking_status(report)
    assert "last scrape 2020-01-01" in text
    assert "stale_calendar_evidence" in text
    assert "Only September was observed" in text
    assert schedule == original


def test_changed_evidence_cause_and_source_alias_identity():
    reasons = _attention({"stale_reasons": ["calendar_evidence_changed"],
                          "evidence": {"event_fingerprint": "missing"}}, {}, "A")
    assert any("cause is unavailable" in reason for reason in reasons)
    assert not any("no longer present" in reason for reason in reasons)
    source = {"name": "feed", "club": "A", "type": "ical", "url": "a"}
    context = {"calendar_evidence": {"source_policy": {"sources": [source]},
               "sources": [{"name": "feed", "type": "ical", "url": "b",
                            "fetched_at": "2020-01-01"}]}}
    row, = _source_rows(context, "A", now=datetime.now(timezone.utc))
    assert row["last_scraped_at"] is None  # Different same-name URL is not this source.
    assert row["in_canonical_evidence"] is False


def test_inspection_cli_exposes_shared_canonical_provenance(tmp_path, capsys):
    from tests.test_season_inspection import _promote
    from tournament_scheduler.cli.args import build_parser
    from tournament_scheduler.cli.season_command import _cmd_season

    root = _promote(tmp_path)
    args = build_parser().parse_args([
        "season", "inspect", "tournament", "--season", "2026-2027",
        "--tournament-id", "t1", "--root", str(root),
    ])
    assert _cmd_season(args) == 0
    text = capsys.readouterr().out
    assert "scrape provenance is unavailable" in text
    assert "age unknown" in " ".join(text.split())
