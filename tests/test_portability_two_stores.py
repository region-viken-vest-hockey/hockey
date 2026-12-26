"""One season, two stores: the local store and a repository-style season root agree.

A real plan is promoted without Git, copied, edited the same way in both places and
exported by the production command. Facts, verdicts and exported content must be equal.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

import openpyxl
import pytest

from tests.test_portability_real_flow import _planned_store, isolated  # noqa: F401 - shared fixture
from tournament_scheduler.application.canonical_season.season_copy import copy_season
from tournament_scheduler.application.canonical_season_service import CanonicalSeasonService
from tournament_scheduler.application.ports.store_config import LocalStoreConfig
from tournament_scheduler.cli.rvv_cli import main
from tournament_scheduler.infrastructure.canonical_season_directory import list_season_ids
from tournament_scheduler.infrastructure.canonical_season_store import CanonicalSeasonStore, SeasonStateError
from tournament_scheduler.infrastructure.local_canonical_season_store import LocalCanonicalSeasonStore
from tournament_scheduler.season.state import canonical_state_revision


def _revision(root: Path, season: str) -> str:
    snapshot = CanonicalSeasonStore(root).load(season)
    return canonical_state_revision(snapshot.schedule, snapshot.decisions)


@pytest.fixture
def two_stores(isolated):  # noqa: F811
    _store, service, season, schedule, _decisions = _planned_store(isolated)
    tournaments = [tournament["id"] for tournament in schedule["plan"]["tournaments"]]
    service.approve_tournament(season=season, tournament_id=tournaments[0], actor="planner", placement_locked=False)
    original, copy = isolated / "store", isolated / "kopi øæå"
    copy_season(season, source_root=original, destination_root=copy)
    return season, original, copy, tournaments


# The report states it as a label, the page header as a plain time with minutes.
_GENERATED = re.compile(rb"Generert: [0-9T:.+-]+|&middot; [0-9-]+ [0-9:]+ CES?T(?=</span>)")


def _content(path: Path):
    """What a reader sees: cell values for a workbook, the bytes for anything else, without the generation time."""

    if path.suffix != ".xlsx":
        return _GENERATED.sub(b"Generert", path.read_bytes())
    workbook = openpyxl.load_workbook(path, data_only=True)
    try:
        # The workbook also states when it was generated.
        return {sheet.title: [row for row in sheet.values if row[0] != "Generert"] for sheet in workbook}
    finally:
        workbook.close()


# These describe the export run itself: when it ran, where it was written and file digests.
_RUN_RECORDS = {"evidence_bundle.json", "export_manifest.json", "export_parity.json"}


def _export(root: Path, season: str, name: str, capsys) -> tuple[int, dict[str, object]]:
    target = root.parent / f"Eksport {name}"
    code = main(
        ["season", "export", "--season", season, "--root", str(root), "--json",
         "--work-dir", str(root.parent / f"work-{name}"), "--export-dir", str(target)]
    )  # fmt: skip
    capsys.readouterr()
    files = {}
    for run in target.iterdir():
        files |= {
            path.relative_to(run).as_posix(): _content(path)
            for path in run.rglob("*")
            if path.is_file() and path.name not in _RUN_RECORDS
        }
    return code, files


def test_the_same_edit_gives_the_same_season_in_both_stores(two_stores):
    season, original, copy, tournaments = two_stores
    assert _revision(original, season) == _revision(copy, season)
    services = [CanonicalSeasonService(root=root) for root in (original, copy)]
    for service in services:
        service.approve_tournament(season=season, tournament_id=tournaments[1], actor="planner", placement_locked=True)
        service.set_manual_booking_assertion(
            season=season, tournament_id=tournaments[1], booking_status="booked", actor="planner", note="bekreftet"
        )
    # The revision also covers when each edit was made, so the facts are compared instead.
    snapshots = [CanonicalSeasonStore(root).load(season) for root in (original, copy)]
    assert snapshots[0].schedule["plan"] == snapshots[1].schedule["plan"]
    statuses = [
        {row["tournament_id"]: row["status"] for row in service.booking_status_report(season=season)["tournaments"]}
        for service in services
    ]
    assert statuses[0] == statuses[1]
    assert statuses[0][tournaments[1]] == "manually_booked"
    approvals = [
        [{key: value for key, value in row.items() if key != "approved_at"} for row in service.approval_report(season)["tournaments"]]
        for service in services
    ]
    assert approvals[0] == approvals[1]


def test_production_export_is_equal_from_both_stores_without_git(two_stores, capsys):
    season, original, copy, _tournaments = two_stores
    first_code, first = _export(original, season, "original", capsys)
    second_code, second = _export(copy, season, "kopi", capsys)
    assert first_code == second_code == 0
    assert {"season_plan.xlsx", "season_plan.csv", "season_plan.ics", "season_plan_spond.xlsx", "season_plan.html"} <= set(first)
    assert first.keys() == second.keys()
    assert [name for name in first if first[name] != second[name]] == []
    # Exporting recorded its own bookkeeping but published nothing and changed no fact.
    assert _revision(original, season) == _revision(copy, season)


def test_offline_bundle_is_equal_from_both_stores(two_stores, capsys):
    season, original, copy, _tournaments = two_stores
    bundles = []
    for name, root in (("original", original), ("kopi", copy)):
        target = root.parent / f"Delt {name}"
        code = main(["season", "export", "--season", season, "--root", str(root), "--bundle-dir", str(target)])
        report = capsys.readouterr().out
        assert code == 0, report
        bundles.append(
            {
                path.relative_to(target).as_posix(): _content(path)
                for path in target.rglob("*")
                if path.is_file() and path.name != "bundle_manifest.json"  # digests and generation time
            }
        )
    assert "sesongplan.html" in bundles[0] and bundles[0].keys() == bundles[1].keys()
    assert [name for name in bundles[0] if bundles[0][name] != bundles[1][name]] == []


@pytest.mark.parametrize("completed_renames", [0, 1])
def test_a_process_killed_during_a_commit_leaves_the_previous_season(two_stores, completed_renames):
    """Kill the writer before or between the two directory renames of one commit."""

    season, original, _copy, tournaments = two_stores
    before = CanonicalSeasonStore(original).load(season)
    code = f"""
import os
from tournament_scheduler.application.canonical_season_service import CanonicalSeasonService
from tournament_scheduler.application.ports.store_config import LocalStoreConfig
from tournament_scheduler.infrastructure import canonical_season_store as native
from tournament_scheduler.infrastructure.local_canonical_season_store import LocalCanonicalSeasonStore

rename, done = os.replace, []
def killed(source, target, **options):
    if str(target).endswith({season!r}) or str(source).endswith({season!r}):
        if len(done) == {completed_renames}:
            os._exit(9)
        done.append(target)
    return rename(source, target, **options)
native.os.replace = killed
service = CanonicalSeasonService(LocalCanonicalSeasonStore(LocalStoreConfig(data_root={str(original)!r})), write_gate=lambda: None)
service.approve_tournament(season={season!r}, tournament_id={tournaments[1]!r}, actor="killed", placement_locked=False)
"""
    env = {"PATH": "", "PYTHONPATH": str(Path(__file__).resolve().parents[1])}
    result = subprocess.run([sys.executable, "-c", code], env=env, cwd=original.parent, capture_output=True, text=True, timeout=60)
    assert result.returncode == 9, result.stderr

    store = LocalCanonicalSeasonStore(LocalStoreConfig(data_root=original))
    assert store.has_state(season) and list_season_ids(original) == [season]
    assert store.layout(season) == "partitioned"
    assert store.load(season) == before
    service = CanonicalSeasonService(store, write_gate=lambda: None)
    service.approve_tournament(season=season, tournament_id=tournaments[1], actor="planner", placement_locked=False)
    assert store.load(season).decisions["decisions"][tournaments[1]]["status"] == "approved"


def test_copy_keeps_history_and_evidence_and_leaves_the_source_alone(isolated):  # noqa: F811
    _store, service, season, schedule, _decisions = _planned_store(isolated)
    service.approve_tournament(
        season=season, tournament_id=schedule["plan"]["tournaments"][0]["id"], actor="planner", placement_locked=False
    )
    source = isolated / "store" / season
    evidence = source / "evidence/moves/ø.json"
    evidence.parent.mkdir(parents=True, exist_ok=True)
    evidence.write_text('{"kept": true}', encoding="utf-8")
    before = {path: path.read_bytes() for path in source.rglob("*") if path.is_file()}

    preview = copy_season(season, source_root=isolated / "store", destination_root=isolated / "copy", dry_run=True)
    assert preview["copied"] is False and not (isolated / "copy").exists()

    report = copy_season(season, source_root=isolated / "store", destination_root=isolated / "copy")
    assert report["copied"] is True and report["history_events"] > 0
    assert (isolated / "copy" / season / "evidence/moves/ø.json").read_text(encoding="utf-8") == '{"kept": true}'
    copied, original = (CanonicalSeasonStore(isolated / name).load(season) for name in ("copy", "store"))
    assert copied == original
    assert {path: path.read_bytes() for path in source.rglob("*") if path.is_file()} == before


def test_copy_refuses_an_existing_season_the_same_root_and_a_missing_season(two_stores):
    season, original, copy, _tournaments = two_stores
    before = _revision(copy, season)
    with pytest.raises(SeasonStateError, match="already exists"):
        copy_season(season, source_root=original, destination_root=copy)
    assert _revision(copy, season) == before
    with pytest.raises(SeasonStateError, match="same season root"):
        copy_season(season, source_root=original, destination_root=original)
    with pytest.raises(SeasonStateError, match="does not exist"):
        copy_season("2030-2031", source_root=original, destination_root=copy)


def test_copy_names_the_fact_that_differs(two_stores, monkeypatch):
    season, original, copy, _tournaments = two_stores
    load = LocalCanonicalSeasonStore.load

    def altered(self, requested):
        snapshot = load(self, requested)
        return snapshot.with_decisions({**snapshot.decisions, "history": []})

    monkeypatch.setattr(LocalCanonicalSeasonStore, "load", altered)
    with pytest.raises(SeasonStateError, match="decisions.history"):
        copy_season(season, source_root=original, destination_root=copy.parent / "third")


def test_copy_command_reports_the_proof(two_stores, capsys):
    season, original, copy, _tournaments = two_stores
    target = copy.parent / "cli"
    arguments = ["season", "copy-to-store", "--season", season, "--root", str(original), "--to", str(target), "--json"]
    assert main([*arguments, "--dry-run"]) == 0
    assert json.loads(capsys.readouterr().out)["copied"] is False
    assert main(arguments) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["copied"] is True and report["canonical_revision"] == _revision(target, season)
