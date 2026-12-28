"""Cleaning what was stored before private names and addresses were kept out.

Every person and address in this file is made up.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from tests.test_refresh_calendar_evidence import _patch_refresh_inputs, _promote
from tournament_scheduler.application.canonical_season.private_details import EVENT, remove_private_details
from tournament_scheduler.application.canonical_season.shared import _resolve_plan_problem
from tournament_scheduler.application.canonical_season.store_facade import refresh_calendars
from tournament_scheduler.application.canonical_season_service import CanonicalSeasonService
from tournament_scheduler.booking.public_titles import HIDDEN
from tournament_scheduler.infrastructure.canonical_calendar_snapshot_archive import load_calendar_snapshot
from tournament_scheduler.infrastructure.canonical_compaction_backup import (
    create_compaction_backup,
    list_compaction_backups,
    load_compaction_backup,
)
from tournament_scheduler.pipeline.calendar_viewer import generate_html
from tournament_scheduler.pipeline.fingerprints import stable_payload_sha256
from tournament_scheduler.pipeline.private_details_files import (
    public_calendar_page,
    remove_private_details_from_files,
)
from tournament_scheduler.publication.decision_only_events import DECISION_ONLY_EVENTS
from tournament_scheduler.publication.export_lifecycle import export_content_sha256, read_export_manifest
from tournament_scheduler.season.operator_identity import without_addresses
from tournament_scheduler.season.state import schedule_fingerprint

SEASON = "2026-2027"
ADDRESS = "testine.eksempelsen@example.com"
PRIVATE = re.compile(r"Testine|Eksempelsen|testine\.|@example")
TITLE = "Bursdag Testine Eksempelsen"


def _stored_text(root: Path) -> str:
    return "\n".join(path.read_text(encoding="utf-8") for path in sorted((root / SEASON).rglob("*.json")))


def _files(directory: Path) -> dict[str, bytes]:
    return {path.relative_to(directory).as_posix(): path.read_bytes() for path in directory.rglob("*") if path.is_file()}


@pytest.fixture
def stored_before_cleaning(tmp_path: Path, monkeypatch) -> Path:
    """A season with a private title in current and archived evidence and an address in its records."""

    from tournament_scheduler.application.canonical_season.calendars import refresh
    from tournament_scheduler.pipeline import stage3_helpers

    root = _promote(tmp_path)
    event = {"date": "12.09.2026", "datetime": "2026-09-12T10:00:00", "duration_hours": 2.0}
    with monkeypatch.context() as before_cleaning:
        before_cleaning.setattr(stage3_helpers, "public_title", str)
        before_cleaning.setattr(refresh, "with_public_titles", dict)
        for title in (TITLE, f"{TITLE} 2", f"{TITLE} 3"):
            _patch_refresh_inputs(before_cleaning, busy=True, events_override=[{**event, "name": title}])
            refresh_calendars(season=SEASON, root=root, input_path="input.xlsx", actor="tester")

    service = CanonicalSeasonService(root=root)
    snapshot = service.load(SEASON)
    snapshot.schedule["plan"]["tournaments"][0]["guest_slots"] = [
        {"id": "guest:1", "status": "released", "reserved_by": ADDRESS}
    ]
    fingerprint = schedule_fingerprint(snapshot.plan)
    snapshot.schedule.update(revision=fingerprint, fingerprint=fingerprint)
    snapshot.decisions["schedule_fingerprint"] = fingerprint
    snapshot.decisions["history"][0]["actor"] = ADDRESS
    service._commit(snapshot)
    create_compaction_backup(
        season=SEASON, decisions_bytes=json.dumps(snapshot.decisions).encode(), source_canonical_revision="r",
        schedule_fingerprint="s", original_path="decisions.json", actor=ADDRESS, created_at="2026-10-01",
        history_event_count=1, compacted_event_indices=[], archived_evidence_hashes=[], root=root,
    )
    assert PRIVATE.search(_stored_text(root))
    return root


def test_stored_season_keeps_its_meaning_without_the_names(stored_before_cleaning: Path) -> None:
    root = stored_before_cleaning
    service = CanonicalSeasonService(root=root)
    before = service.load(SEASON)

    result = remove_private_details(service, season=SEASON, actor="tester")

    assert result["changed"] and result["canonical_state_revision"] != result["previous_canonical_state_revision"]
    assert result["snapshots_replaced"] == 2 and result["backups_replaced"] == 1
    assert not PRIVATE.search(_stored_text(root))
    after = service.load(SEASON)
    problem = after.schedule["verification_context"]["problem"]
    assert HIDDEN in json.dumps(problem, ensure_ascii=False)
    # Everything that decides about a tournament reads the same facts as before.
    assert _resolve_plan_problem(after.schedule, None, after.decisions) == _resolve_plan_problem(
        before.schedule, None, before.decisions
    )
    assert after.plan["tournaments"][0]["guest_slots"][0]["reserved_by"] == "operator"
    assert after.schedule["fingerprint"] == after.decisions["schedule_fingerprint"] == schedule_fingerprint(after.plan)
    assert after.schedule["verification_context"]["problem_fingerprint"] == stable_payload_sha256(problem)
    assert after.decisions["export_state"]["requires_fresh_export"]
    assert after.decisions["history"][-1]["event"] == EVENT and EVENT in DECISION_ONLY_EVENTS


def test_every_reference_to_cleaned_evidence_still_resolves(stored_before_cleaning: Path) -> None:
    root = stored_before_cleaning
    remove_private_details(CanonicalSeasonService(root=root), season=SEASON)

    refs = [
        event["details"]["previous_snapshot"]
        for event in CanonicalSeasonService(root=root).load(SEASON).decisions["history"]
        if event["event"] == "refresh_calendar_evidence"
    ]
    assert len(refs) == 3
    snapshots = [load_calendar_snapshot(SEASON, ref, root=root) for ref in refs]
    # Each archived snapshot also names the one before it.
    assert snapshots[2]["prior_calendar_evidence"]["previous_snapshot"]["sha256"] == refs[1]["sha256"]
    (backup,) = list_compaction_backups(SEASON, root=root)
    assert load_compaction_backup(SEASON, backup["backup_id"], root=root)


def test_cleaning_again_changes_nothing_and_finishes_an_interrupted_removal(stored_before_cleaning: Path) -> None:
    root = stored_before_cleaning
    service = CanonicalSeasonService(root=root)
    remove_private_details(service, season=SEASON)
    clean = _files(root)
    leftover = root / SEASON / "evidence/calendar/chunks" / f"{'0' * 64}.json"
    leftover.write_text(json.dumps([{"calendar_event": TITLE}]), encoding="utf-8")

    result = remove_private_details(service, season=SEASON)

    assert not result["changed"] and result["evidence_files_removed"] == 1
    assert _files(root) == clean


def test_dry_run_reports_and_writes_nothing(stored_before_cleaning: Path) -> None:
    root = stored_before_cleaning
    before = _files(root / SEASON)

    result = remove_private_details(CanonicalSeasonService(root=root), season=SEASON, dry_run=True)

    assert result["changed"] and result["evidence_files_removed"]
    assert _files(root / SEASON) == before


def test_addresses_are_removed_but_links_are_kept() -> None:
    assert without_addresses(f"Inform {ADDRESS} that it is released") == "Inform operator that it is released"
    link = "https://calendar.example.com/ical/club@group.example.com/basic.ics"
    assert without_addresses(link) == link


def _page(directory: Path, monkeypatch, *, cleaned: bool) -> str:
    from tournament_scheduler.pipeline import calendar_viewer

    events = [
        {"date": "12.09.2026", "datetime": "2026-09-12T10:00:00", "duration_hours": 2, "name": name, "location": place}
        for name, place in ((f"{TITLE} & co", "Hall 1"), ("Fast istid", f"Hall {TITLE}"), ("U11 \"A\"", ""))
    ]
    with monkeypatch.context() as patch:
        if not cleaned:
            patch.setattr(calendar_viewer, "public_title", str)
        path = generate_html(export_dir=str(directory), data={"sources": {"Klubb": {"events": events}}})
    return Path(path).read_text(encoding="utf-8")


def test_written_calendar_page_becomes_the_page_written_today(tmp_path: Path, monkeypatch) -> None:
    old = _page(tmp_path / "old", monkeypatch, cleaned=False)
    assert PRIVATE.search(old)
    assert public_calendar_page(old) == _page(tmp_path / "new", monkeypatch, cleaned=True)


def test_calendar_page_in_an_unknown_form_is_refused() -> None:
    with pytest.raises(ValueError, match="unknown form"):
        public_calendar_page(f'<div class="event" title="{TITLE}">{TITLE}</div>')


def test_export_files_are_cleaned_and_their_content_hash_follows(tmp_path: Path, monkeypatch) -> None:
    export = tmp_path / "2026-10-01T1200"
    _page(export, monkeypatch, cleaned=False)
    booking = {"events": {"e1": {"title": TITLE, "start": "10:00"}}, "tournaments": [{"candidates": [{"title": TITLE}]}]}
    (export / "booking_reconciliation.json").write_text(json.dumps(booking, indent=2) + "\n", encoding="utf-8")
    (export / "audit_context.json").write_text(json.dumps({"reserved_by": ADDRESS}, indent=2), encoding="utf-8")
    (export / "season_plan.csv").write_text("urørt", encoding="utf-8")
    manifest = {"export_id": "x", "export_content_sha256": export_content_sha256(export), "pages_bundle_fingerprint": "p"}
    (export / "export_manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    before = _files(tmp_path)

    names = ["audit_context.json", "booking_reconciliation.json", "calendars.html"]
    assert remove_private_details_from_files(tmp_path, dry_run=True) == [f"{export.name}/{name}" for name in names]
    assert _files(tmp_path) == before

    assert remove_private_details_from_files(tmp_path) == [f"{export.name}/{name}" for name in names]
    after = _files(tmp_path)
    assert not any(PRIVATE.search(data.decode("utf-8")) for data in after.values())
    assert after[f"{export.name}/season_plan.csv"] == before[f"{export.name}/season_plan.csv"]
    assert read_export_manifest(export) == {**manifest, "export_content_sha256": export_content_sha256(export)}
    assert remove_private_details_from_files(tmp_path) == []
