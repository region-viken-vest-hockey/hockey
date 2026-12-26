"""Ice times entered by hand feed planning and verification like any calendar."""

from __future__ import annotations

import csv
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest

from tournament_scheduler.application.canonical_season.move_summary import summarize_move_dry_run
from tournament_scheduler.application.canonical_season_service import CanonicalSeasonService
from tournament_scheduler.application.ice_time_sources.daily_ice_time import venue_ice_time
from tournament_scheduler.application.ports.common import SourceKind, SourceRef
from tournament_scheduler.application.ports.ice_time import (
    AllocationWindow, Completeness, ObservedCalendarEvent, SourceScope, WindowKind,
)
from tournament_scheduler.application.ports.store_config import LocalStoreConfig
from tournament_scheduler.cli.rvv_cli import main
from tournament_scheduler.infrastructure.ice_time.snapshot import IceTimeSnapshot, SnapshotSource
from tournament_scheduler.infrastructure.local_canonical_season_store import LocalCanonicalSeasonStore
from tournament_scheduler.input_adapters import LocalBundleAdapter, to_legacy_config
from tournament_scheduler.pipeline.manual_ice_time_entry import IceTimeEntry, save_entry
from tournament_scheduler.pipeline.manual_ice_time_source import run_manual_ice_time_source
from tournament_scheduler.pipeline.source_capability import resolve_source_capability
from tournament_scheduler.pipeline.stage2_scraping import Stage2Error, run as run_stage2
from tournament_scheduler.pipeline.stage3_helpers import _build_club_busy_intervals
from tournament_scheduler.pipeline.stage3_planning import run as run_stage3
from tournament_scheduler.pipeline.state import PipelineState
from tournament_scheduler.planning.contract import build_planning_problem, external_calendar_conflict
from tournament_scheduler.testing.reviewed_export import write_reviewed_stage4_export

NOW = datetime(2026, 8, 1, 12, tzinfo=timezone.utc)
FAR = date(2199, 1, 1)
START, END = date(2026, 10, 1), date(2026, 10, 31)
SATURDAY = date(2026, 10, 10)


def _file(root: Path, rows: list[tuple[str, ...]], header=("date", "start", "end"), name="ice.csv") -> Path:
    path = root / name
    with path.open("w", newline="") as handle:
        csv.writer(handle).writerows([header, *rows])
    return path


def _entry(root: Path, rows, club="Skien", **kwargs) -> IceTimeEntry:
    fields = {"first_day": START, "last_day": END, "complete_until": FAR, **kwargs}
    return IceTimeEntry(club=club, file=_file(root, rows), entered_by="operator", captured_at=NOW, **fields)


def _stage2(root: Path, sources, start=START, end=END, **kwargs):
    config = {"sources": sources, "ice_time_dir": str(root / "ice_time"), "teams": [{"club": "Skien"}],
              "start_date": start.isoformat(), "end_date": end.isoformat()}
    return run_stage2(config, PipelineState(root / ".pipeline"), datetime.combine(start, datetime.min.time()),
                      datetime.combine(end, datetime.min.time()), **kwargs)


def _manual(club="Skien"):
    return {"name": club, "type": "manual_ice_time"}


def _read(root: Path, now=NOW):
    return run_manual_ice_time_source(
        {**_manual(), "ice_time_dir": root / "ice_time"}, resolve_source_capability("Skien"),
        datetime(2026, 10, 1), datetime(2026, 10, 31), now=now)


def test_only_the_offered_time_is_free(tmp_path):
    save_entry(_entry(tmp_path, [("2026-10-10", "10:00", "14:00")]), tmp_path / "ice_time", dry_run=False)
    result = _stage2(tmp_path, [_manual()])
    assert result["club_calendar_status"] == {"Skien": "known"}
    assert result["club_coverage_proven"] == {"Skien": True}
    busy = _build_club_busy_intervals(result)
    assert external_calendar_conflict(busy, "Skien", SATURDAY, "10:00", 240) is False
    assert external_calendar_conflict(busy, "Skien", SATURDAY, "12:00", 180)
    assert external_calendar_conflict(busy, "Skien", SATURDAY + timedelta(days=1), "10:00", 60)


def test_missing_ice_times_block_the_source_and_never_read_as_free(tmp_path):
    with pytest.raises(Stage2Error):
        _stage2(tmp_path, [_manual()])
    result = _stage2(tmp_path, [_manual()], strict=False, allow_missing_sources=True)
    assert result["club_calendar_status"] == {"Skien": "unknown"}
    assert "set-ice-time" in result["warning"]


def test_an_unconfirmed_list_needs_review_but_its_blocked_time_counts(tmp_path):
    entry = _entry(tmp_path, [], complete_until=None)
    save_entry(entry, tmp_path / "ice_time", dry_run=False)
    assert _read(tmp_path)["blocked"] is True

    _file(tmp_path, [("2026-10-10", "10:00", "14:00", "blocked")], ("date", "start", "end", "kind"))
    save_entry(entry, tmp_path / "ice_time", dry_run=False)
    result = _stage2(tmp_path, [_manual()])
    assert result["club_calendar_status"] == {"Skien": "source_review_required"}
    assert external_calendar_conflict(_build_club_busy_intervals(result), "Skien", SATURDAY, "11:00", 60)


def test_a_confirmed_empty_list_means_no_ice(tmp_path):
    save_entry(_entry(tmp_path, []), tmp_path / "ice_time", dry_run=False)
    result = _stage2(tmp_path, [_manual()])
    assert result["club_calendar_status"] == {"Skien": "known"}
    assert external_calendar_conflict(_build_club_busy_intervals(result), "Skien", SATURDAY, "11:00", 60)


def test_expired_and_short_lists_need_review(tmp_path):
    rows = [("2026-10-10", "10:00", "14:00")]
    save_entry(_entry(tmp_path, rows, complete_until=date(2026, 9, 1)), tmp_path / "ice_time", dry_run=False)
    assert _read(tmp_path)["coverage"]["status"] == "complete"
    expired = _read(tmp_path, now=datetime(2026, 9, 3, tzinfo=timezone.utc))
    assert expired["blocked"] is True and "utløpt" in expired["block_reason"]

    save_entry(_entry(tmp_path, rows, last_day=date(2026, 10, 20)), tmp_path / "ice_time", dry_run=False)
    short = _read(tmp_path)["coverage"]
    assert short["status"] == "partial" and "11 dag(er)" in short["exceptions"][0]


def test_an_edited_list_is_read_again_and_changes_the_evidence(tmp_path):
    save_entry(_entry(tmp_path, [("2026-10-10", "10:00", "14:00")]), tmp_path / "ice_time", dry_run=False)
    first = _stage2(tmp_path, [_manual()])
    snapshot, diff = save_entry(_entry(tmp_path, [("2026-10-10", "10:00", "12:00")]), tmp_path / "ice_time", dry_run=False)
    second = _stage2(tmp_path, [_manual()])
    assert diff.invalidates_previews
    assert second["cached"] == []
    assert second["sources"][0]["manual_ice_time"][0]["revision"] == snapshot.revision
    assert external_calendar_conflict(_build_club_busy_intervals(first), "Skien", SATURDAY, "12:00", 60) is False
    assert external_calendar_conflict(_build_club_busy_intervals(second), "Skien", SATURDAY, "12:00", 60)


def test_an_unreadable_file_blocks_the_source(tmp_path):
    save_entry(_entry(tmp_path, [("2026-10-10", "10:00", "14:00")]), tmp_path / "ice_time", dry_run=False)
    (tmp_path / "ice_time" / "other.json").write_text("{broken")
    assert _read(tmp_path)["blocked"] is True


# --- the same facts from different kinds of source ---------------------------------------


def _source(source_id, kind, spans, *, blocked=(), events=(), completeness=Completeness.COMPLETE) -> SnapshotSource:
    from tournament_scheduler.application.ice_time_sources.authority import Authority

    scope = SourceScope("rink", datetime(2026, 10, 1, tzinfo=timezone.utc) - timedelta(days=2),
                        datetime(2026, 11, 3, tzinfo=timezone.utc))
    ref = SourceRef(source_id, kind, NOW, "Europe/Oslo", actor="operator" if kind is SourceKind.MANUAL else None,
                    fingerprint="f")
    until = NOW + timedelta(days=100)
    complete = completeness is Completeness.COMPLETE
    authority = Authority("operator", "all", NOW, until, "rink", scope.from_date, scope.to_date) if complete else None
    windows = tuple(AllocationWindow(ref, "rink", a, b, k) for k, group in (
        (WindowKind.AVAILABLE, spans), (WindowKind.BLOCKED, blocked)) for a, b in group)
    seen = tuple(ObservedCalendarEvent(ref, f"e{i}", "rink", a, b) for i, (a, b) in enumerate(events))
    return SnapshotSource(IceTimeSnapshot(ref, scope, completeness, windows, seen, until if complete else None, authority),
                          frozenset({"allocations"}), source_id)


def _utc(day, start, end):
    return (datetime(2026, 10, day, start, tzinfo=timezone.utc), datetime(2026, 10, day, end, tzinfo=timezone.utc))


def _ice(*sources, first=START, last=END):
    return venue_ice_time(sources, venue_id="rink", timezone="Europe/Oslo", first_day=first, last_day=last, now=NOW)


def test_manual_and_live_facts_give_the_same_busy_time():
    spans = [_utc(10, 8, 12)]
    assert _ice(_source("m", SourceKind.MANUAL, spans)) == _ice(_source("l", SourceKind.LIVE, spans))


def test_agreeing_sources_are_known_and_disagreeing_ones_are_not_ranked():
    a = _source("a", SourceKind.MANUAL, [_utc(10, 8, 12)])
    assert _ice(a, _source("b", SourceKind.MANUAL, [_utc(10, 8, 12)])).complete
    assert _ice(a, _source("b", SourceKind.MANUAL, [_utc(10, 8, 10)])).contradictory_days == (SATURDAY,)
    taken = _source("c", SourceKind.LIVE, [], events=[_utc(10, 9, 10)], completeness=Completeness.PARTIAL)
    assert _ice(a, taken).contradictory_days == (SATURDAY,)


def test_wall_clock_is_kept_across_the_end_of_summer_time():
    # 25 October 2026: clocks go back. 08:00-10:00 UTC is 10-12 the day before and 09-11 on the day.
    ice = _ice(_source("m", SourceKind.MANUAL, [_utc(24, 8, 10), _utc(25, 8, 10)]),
               first=date(2026, 10, 24), last=date(2026, 10, 25))
    assert [(s.day.day, s.start, s.end) for s in ice.busy] == [
        (24, 0, 600), (24, 720, 1440), (25, 0, 540), (25, 660, 1440)]


def test_an_offer_past_midnight_is_split_between_the_days():
    late = (datetime(2026, 10, 10, 20, tzinfo=timezone.utc), datetime(2026, 10, 10, 23, tzinfo=timezone.utc))
    ice = _ice(_source("m", SourceKind.MANUAL, [late]), first=SATURDAY, last=SATURDAY + timedelta(days=1))
    assert [(s.day.day, s.start, s.end) for s in ice.busy] == [(10, 0, 1320), (11, 60, 1440)]


# --- entering the times ------------------------------------------------------------------


def _cli(root: Path, *extra: str) -> int:
    return main(["sources", "set-ice-time", "--club", "Tønsberg", "--file", str(root / "ice.csv"), "--from",
                 "2026-10-01", "--to", "2026-10-31", "--entered-by", "operator", "--ice-time-dir",
                 str(root / "ice_time"), *extra])


def test_cli_saves_a_confirmed_list_that_replaces_an_untrusted_calendar(tmp_path, capsys):
    _file(tmp_path, [("2026-10-10", "10:00", "14:00")])
    confirmed = ("--complete", "--valid-until", FAR.isoformat())
    assert _cli(tmp_path, *confirmed, "--dry-run") == 0
    assert not (tmp_path / "ice_time").exists()
    assert _cli(tmp_path, *confirmed) == 0
    assert "Saved 1 ice times" in capsys.readouterr().out
    assert (tmp_path / "ice_time" / "tonsberg.json").exists()
    assert _stage2(tmp_path, [_manual("Tønsberg")])["club_calendar_status"] == {"Tønsberg": "known"}


@pytest.mark.parametrize(("header", "row", "reason"), [
    (("date", "start", "end", "venue_id"), ("2026-10-10", "10:00", "14:00", "Skien ishall"), "wrong rink"),
    (("date", "start", "end"), ("2026-11-10", "10:00", "14:00"), "outside declared period"),
    (("date", "start", "end"), ("2026-10-25", "02:30", "04:00"), "ambiguous"),
    (("date", "start"), ("2026-10-10", "10:00"), "missing columns"),
])
def test_cli_rejects_the_whole_file_on_a_bad_row(tmp_path, capsys, header, row, reason):
    _file(tmp_path, [row], header)
    assert _cli(tmp_path) == 1
    assert reason in capsys.readouterr().out
    assert not (tmp_path / "ice_time").exists()


def test_cli_needs_an_end_date_for_a_confirmation(tmp_path):
    _file(tmp_path, [])
    assert _cli(tmp_path, "--complete") == 2


# --- a whole season without a calendar, network or Git -----------------------------------

CLUBS = ["Kongsberg", "Skien", "Ringerike", "Tønsberg", "Frisk Asker", "Jar"]


def test_a_season_is_planned_from_entered_ice_times_only(tmp_path, monkeypatch):
    import socket

    def refuse(*_args, **_kwargs):
        raise AssertionError("no network in manual planning")

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("PATH", "")
    monkeypatch.setattr(socket.socket, "connect", refuse)
    first, last = date(2026, 9, 1), date(2027, 3, 31)
    days = [first + timedelta(days=n) for n in range((last - first).days + 1)]
    weekends = [(d.isoformat(), "11:00", "14:30") for d in days if d.weekday() >= 5]
    for club in CLUBS:
        # Jar has confirmed that it has no ice to offer.
        rows = [] if club == "Jar" else weekends
        save_entry(_entry(tmp_path, rows, club=club, first_day=first, last_day=last), tmp_path / "ice_time", dry_run=False)
    bundle = tmp_path / "bundle"
    bundle.mkdir()
    (bundle / "settings.csv").write_text(
        "felt,verdi\nstart_date,2026-09-01\nend_date,2027-03-31\nmax_hosting_days_per_month,4\n")
    (bundle / "age_groups.csv").write_text(
        "age_group,parallel_games,ice_time_minutes,deltakelser_per_lag_før_jul\nU10,2,120,2\n")
    (bundle / "teams.csv").write_text("club,label,age_group\n" + "".join(f"{c},{c} U10A,U10\n" for c in CLUBS))
    (bundle / "sources.csv").write_text("name,type,url\n" + "".join(f"{c},manual_ice_time,\n" for c in CLUBS))
    config = to_legacy_config(LocalBundleAdapter(bundle, clock=lambda: NOW).read())
    state = PipelineState(tmp_path / ".pipeline")
    scraping = run_stage2(config, state, datetime(2026, 9, 1), datetime(2027, 3, 31))
    assert set(scraping["club_calendar_status"].values()) == {"known"}
    plan = run_stage3(config, scraping, state, datetime(2026, 9, 1), datetime(2027, 3, 31), today=date(2026, 8, 1))

    tournaments = plan["plan"]["tournaments"]
    assert tournaments
    busy = _build_club_busy_intervals(scraping)
    for t in tournaments:
        assert t["host_club"] != "Jar"
        assert external_calendar_conflict(
            busy, t["host_club"], date.fromisoformat(str(t["date"])[:10]), t["start_time"], 120) is False

    # The canonical season keeps the entered times: a move outside them is refused.
    write_reviewed_stage4_export(state, problem=build_planning_problem(config, scraping, first, last))
    store = LocalCanonicalSeasonStore(LocalStoreConfig(data_root=tmp_path / "store"))
    service = CanonicalSeasonService(store, write_gate=lambda: None)
    schedule, _decisions = service.promote(work_dir=tmp_path / ".pipeline", actor="planner")
    season, target = schedule["season"], schedule["plan"]["tournaments"][0]
    problem = schedule["verification_context"]["problem"]
    outcomes = {}
    for start_time in (target["start_time"], "17:00"):
        preview = summarize_move_dry_run(
            service, season=season, tournament_id=target["id"], date="2026-10-24", start_time=start_time,
            problem=problem, actor="planner", expected_revision=store.revision(season))
        outcomes[start_time] = preview["verdict"]
    assert outcomes[target["start_time"]]["applicable"] is True
    assert outcomes["17:00"]["applicable"] is False
    assert outcomes["17:00"]["blockers"]
