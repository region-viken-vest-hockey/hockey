"""The live view shows each calendar source as it finishes, retries or stalls."""

from __future__ import annotations

import io
import json
import time
from datetime import UTC, datetime, timedelta

import pytest

from tournament_scheduler.cli import calendar_management_command
from tournament_scheduler.cli.rvv_cli import main
from tournament_scheduler.cli.stage2_progress_view import ProgressLines, show_stage2_progress
from tournament_scheduler.pipeline.stage2_progress import (
    Stage2ProgressTracker,
    read_stage2_progress,
    retry_with_progress,
)


def _collect(work_dir) -> None:
    tracker = Stage2ProgressTracker(work_dir, ["Jar", "Skien"])
    tracker.mark_active("Jar")
    tracker.mark_active("Skien")
    tracker.mark_result("Jar", {"event_count": 412})
    tracker.mark_result("Skien", {"blocked": True, "block_reason": "login\nrequired"})
    tracker.finish()


def test_sources_are_reported_once_as_they_finish(tmp_path) -> None:
    lines = ProgressLines(None, status_every_s=15)
    tracker = Stage2ProgressTracker(tmp_path, ["Jar", "Skien", "Holmen"])
    tracker.mark_cached("Holmen", event_count=7)
    tracker.mark_active("Jar")
    tracker.mark_active("Skien")

    def update(seconds: int) -> list[str]:
        return lines.update(read_stage2_progress(tmp_path), now=datetime.now(tz=UTC) + timedelta(seconds=seconds))

    assert update(0) == ["Calendars 1/3: fetching", "Calendars 1/3: Holmen from cache, 7 events"]
    assert update(5) == []
    tracker.mark_result("Jar", {"event_count": 412})
    assert update(6) == ["Calendars 2/3: Jar done, 412 events, 0 s"]
    assert update(20) == []
    assert update(22) == ["Calendars 2/3 after 22 s: still fetching Skien (22 s)"]
    assert update(30) == []
    tracker.mark_failed("Skien", "timeout\n" + "x" * 500)
    (line,) = update(31)
    assert line.startswith("Calendars 3/3: Skien FAILED, timeout xxx")
    assert "\n" not in line and len(line) < 220


def test_retry_shows_its_attempt_and_leaves_other_sources_alone(tmp_path) -> None:
    _collect(tmp_path)
    stream = io.StringIO()

    with show_stage2_progress(tmp_path, stream=stream):
        retry_with_progress(tmp_path, "Skien", lambda: {"event_count": 30})
    with pytest.raises(RuntimeError):
        retry_with_progress(tmp_path, "Skien", lambda: (_ for _ in ()).throw(RuntimeError("boom")))

    assert "Calendars 2/2: Skien, attempt 2 done, 30 events, 0 s" in stream.getvalue()
    assert "Jar" not in stream.getvalue()
    sources = {source["name"]: source for source in read_stage2_progress(tmp_path)["sources"]}
    assert (sources["Skien"]["state"], sources["Skien"]["attempt"]) == ("failed", 3)
    assert (sources["Jar"]["state"], sources["Jar"]["event_count"]) == ("completed", 412)


def test_an_earlier_run_is_not_shown_and_the_last_state_always_is(tmp_path) -> None:
    _collect(tmp_path)
    stream = io.StringIO()

    with show_stage2_progress(tmp_path, stream=stream, poll_s=60):
        pass
    assert stream.getvalue() == ""

    with pytest.raises(RuntimeError), show_stage2_progress(tmp_path, stream=stream, poll_s=60):
        _collect(tmp_path)
        raise RuntimeError("blocked source")
    assert stream.getvalue().splitlines()[-1] == "Calendars 2/2: Skien BLOCKED, login required, 0 s"


def test_progress_appears_while_sources_are_still_being_fetched(tmp_path) -> None:
    stream = io.StringIO()
    with show_stage2_progress(tmp_path, stream=stream, poll_s=0.01):
        tracker = Stage2ProgressTracker(tmp_path, ["Jar", "Skien"])
        tracker.mark_active("Jar")
        tracker.mark_result("Jar", {"event_count": 1})
        deadline = time.monotonic() + 5
        while "Jar done" not in stream.getvalue() and time.monotonic() < deadline:
            time.sleep(0.01)
        assert "Calendars 1/2: Jar done, 1 events" in stream.getvalue()


def test_a_closed_stream_does_not_fail_the_scrape(tmp_path) -> None:
    stream = io.StringIO()
    stream.close()
    with show_stage2_progress(tmp_path, stream=stream):
        _collect(tmp_path)


def test_refresh_reports_progress_beside_clean_json(tmp_path, monkeypatch, capsys) -> None:
    def refresh(**kwargs):
        _collect(kwargs["work_dir"])
        return {"season": "2026-2027", "dry_run": True}

    monkeypatch.setattr("tournament_scheduler.application.canonical_season.store_facade.refresh_calendars", refresh)
    monkeypatch.setattr(calendar_management_command, "_follow_refreshed_calendar", lambda _args: {})

    command = ["season", "refresh-calendars", "--season", "2026-2027", "--dry-run", "--json"]
    assert main([*command, "--work-dir", str(tmp_path)]) == 0

    captured = capsys.readouterr()
    assert json.loads(captured.out)["season"] == "2026-2027"
    assert "Calendars 2/2: Jar done, 412 events, 0 s" in captured.err
