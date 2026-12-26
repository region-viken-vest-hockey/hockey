"""Plan and export one season for the clubs in ``RVV_CLUBS_FILE``; run in its own process."""

from __future__ import annotations

import csv
import json
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from tournament_scheduler.application.canonical_season import played_lock
from tournament_scheduler.application.canonical_season.move_summary import summarize_move_dry_run
from tournament_scheduler.application.canonical_season_service import CanonicalSeasonService
from tournament_scheduler.application.ports.store_config import LocalStoreConfig
from tournament_scheduler.cli.rvv_cli import main
from tournament_scheduler.clubs.registry import CLUB_REGISTRY, club_for_arena
from tournament_scheduler.infrastructure.local_canonical_season_store import LocalCanonicalSeasonStore
from tournament_scheduler.input_adapters import LocalBundleAdapter, to_legacy_config
from tournament_scheduler.pipeline.manual_ice_time_entry import IceTimeEntry, save_entry
from tournament_scheduler.pipeline.stage2_scraping import run as run_stage2
from tournament_scheduler.pipeline.stage3_planning import run as run_stage3
from tournament_scheduler.pipeline.state import PipelineState
from tournament_scheduler.planning.contract import build_planning_problem
from tournament_scheduler.testing.reviewed_export import write_reviewed_stage4_export

NOW = datetime(2026, 8, 1, 12, tzinfo=timezone.utc)
FIRST, LAST = date(2026, 9, 1), date(2027, 3, 31)
#: Names that only the built-in region has.
BUILT_IN = ("Skien", "Kongsberg", "Tønsberg", "Ringerike", "Frisk Asker", "Sandefjord", "Holmen", "Jutul", "Schjongshallen")


def _bundle(work: Path) -> Path:
    bundle = work / "bundle"
    bundle.mkdir()
    (bundle / "settings.csv").write_text(
        "felt,verdi\nstart_date,2026-09-01\nend_date,2027-03-31\nmax_hosting_days_per_month,4\n")
    (bundle / "age_groups.csv").write_text(
        "age_group,parallel_games,ice_time_minutes,deltakelser_per_lag_før_jul\nU10,2,120,2\n")
    (bundle / "teams.csv").write_text(
        "club,label,age_group\n" + "".join(f"{club},{club} U10A,U10\n" for club in CLUB_REGISTRY))
    (bundle / "sources.csv").write_text(
        "name,type,url\n" + "".join(f"{club},manual_ice_time,\n" for club in CLUB_REGISTRY))
    return bundle


def _enter_ice_times(work: Path) -> None:
    path = work / "ice.csv"
    days = [FIRST + timedelta(days=n) for n in range((LAST - FIRST).days + 1)]
    with path.open("w", newline="") as handle:
        csv.writer(handle).writerows(
            [("date", "start", "end"), *((d.isoformat(), "11:00", "14:30") for d in days if d.weekday() >= 5)])
    for club in CLUB_REGISTRY:
        save_entry(IceTimeEntry(club=club, file=path, entered_by="operator", captured_at=NOW, first_day=FIRST,
                                last_day=LAST, complete_until=date(2199, 1, 1)), work / "ice_time", dry_run=False)


def _leaks(export: Path) -> list[str]:
    found = []
    for path in sorted(p for p in export.rglob("*") if p.is_file()):
        # An example in the rules table, and the name of the program that wrote the calendar.
        content = path.read_bytes().replace("Kongsberg/Tønsberg".encode(), b"").replace(b"//Kongsberg Hockey Scheduler//", b"")
        found.extend(f"{path.name}: {name}" for name in BUILT_IN if name.encode() in content)
    return found


def run() -> None:
    played_lock.current_day = lambda: NOW.date()
    work = Path.cwd()
    _enter_ice_times(work)
    config = to_legacy_config(LocalBundleAdapter(_bundle(work), clock=lambda: NOW).read())
    start, end = datetime.combine(FIRST, datetime.min.time()), datetime.combine(LAST, datetime.min.time())
    state = PipelineState(work / ".pipeline")
    scraping = run_stage2(config, state, start, end)
    run_stage3(config, scraping, state, start, end, today=date(2026, 8, 1))
    write_reviewed_stage4_export(state, problem=build_planning_problem(config, scraping, FIRST, LAST))
    store = LocalCanonicalSeasonStore(LocalStoreConfig(data_root=work / "store"))
    service = CanonicalSeasonService(store, write_gate=lambda: None)
    schedule, _decisions = service.promote(work_dir=work / ".pipeline", actor="planner")
    season, tournaments = schedule["season"], schedule["plan"]["tournaments"]

    def applicable(start_time: str) -> bool:
        summary = summarize_move_dry_run(
            service, season=season, tournament_id=tournaments[0]["id"], date="2026-10-24", start_time=start_time,
            problem=schedule["verification_context"]["problem"], actor="planner",
            expected_revision=store.revision(season))
        return bool(summary["verdict"]["applicable"])

    inside, outside = applicable(tournaments[0]["start_time"]), applicable("17:00")
    code = main(["season", "export", "--season", season, "--root", str(work / "store"), "--json",
                 "--work-dir", str(work / "work"), "--export-dir", str(work / "export")])
    assert code == 0, "the export failed"
    print(json.dumps({
        "calendar_status": scraping["club_calendar_status"], "tournaments": len(tournaments),
        "arenas": sorted({t["arena"] for t in tournaments}),
        "hosts_match_arenas": all(club_for_arena(t["arena"]) == t["host_club"] for t in tournaments),
        "inside_ice_time": inside, "outside_ice_time": outside, "leaked": _leaks(work / "export"),
    }, ensure_ascii=False))
