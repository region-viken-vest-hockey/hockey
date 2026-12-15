import copy
import json
from pathlib import Path

import pytest

from tournament_scheduler.infrastructure.canonical_calendar_snapshot_archive import (
    CalendarSnapshotArchiveError,
    calendar_snapshot_content,
    load_calendar_snapshot,
)
from tournament_scheduler.pipeline.fingerprints import stable_payload_sha256

SEASON = "2026-2027"


def _snapshot():
    events = [{"title": f"Øvelse {i}", "time": "15:00", "description": "x" * 200} for i in range(1024)]
    return {
        "calendar_fingerprint": "original",
        "calendar_payload": {
            "club_busy_intervals": {"Club": [*events, events[0], events[0]]},
            "unclassified_calendar_events": [],
        },
        "prior_calendar_evidence": None,
    }


def _install(root: Path, files: dict[str, bytes]):
    for relative, data in files.items():
        path = root / SEASON / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)


def test_archive_reuses_chunks_without_losing_event_order_or_duplicates(tmp_path):
    before = _snapshot()
    after = copy.deepcopy(before)
    after["captured_at"] = "2026-12-14T12:00:00Z"
    after["calendar_payload"]["club_busy_intervals"]["Club"].insert(7, {"title": "New event"})
    before_ref, before_files = calendar_snapshot_content(before)
    after_ref, after_files = calendar_snapshot_content(after)
    assert before_ref["sha256"] == stable_payload_sha256(before)
    assert after_ref["sha256"] == stable_payload_sha256(after)
    assert sum(len(data) for path, data in after_files.items() if path not in before_files) < 32_000
    _install(tmp_path, before_files | after_files)
    assert load_calendar_snapshot(SEASON, before_ref, root=tmp_path) == before
    assert load_calendar_snapshot(SEASON, after_ref, root=tmp_path) == after


@pytest.mark.parametrize("damage", ["missing", "changed"])
def test_archive_rejects_missing_or_replaced_chunk(tmp_path, damage):
    ref, files = calendar_snapshot_content(_snapshot())
    _install(tmp_path, files)
    chunk = tmp_path / SEASON / max((path for path in files if path != ref["path"]), key=lambda path: len(files[path]))
    if damage == "missing":
        chunk.unlink()
    else:
        chunk.write_bytes(b"[]")
    with pytest.raises(CalendarSnapshotArchiveError, match="chunk"):
        load_calendar_snapshot(SEASON, ref, root=tmp_path)


def test_legacy_inline_archive_remains_readable_at_original_address(tmp_path):
    snapshot = _snapshot()
    digest = stable_payload_sha256(snapshot)
    path = f"evidence/calendar/{digest}.json"
    legacy = json.dumps({"schema_version": 1, "snapshot_hash": digest, "snapshot": snapshot}).encode()
    _install(tmp_path, {path: legacy})
    ref, files = calendar_snapshot_content(snapshot)
    _install(tmp_path, files)
    assert (tmp_path / SEASON / path).read_bytes() == legacy
    assert load_calendar_snapshot(SEASON, {"path": path, "sha256": digest}, root=tmp_path) == snapshot
    assert load_calendar_snapshot(SEASON, ref, root=tmp_path) == snapshot


def test_reencoding_migration_preserves_snapshots_and_reference_resolution(tmp_path):
    from tournament_scheduler.infrastructure.canonical_calendar_migration import reencode_calendar_snapshots

    snapshot = _snapshot()
    digest = stable_payload_sha256(snapshot)
    path = f"evidence/calendar/{digest}.json"
    legacy = json.dumps({"schema_version": 1, "snapshot_hash": digest, "snapshot": snapshot}, indent=2).encode()
    _install(tmp_path, {path: legacy})
    ref = {"path": path, "sha256": digest}

    preview = reencode_calendar_snapshots(SEASON, root=tmp_path, dry_run=True)
    assert preview["snapshots"] == 1 and (tmp_path / SEASON / path).exists()

    report = reencode_calendar_snapshots(SEASON, root=tmp_path)
    assert report["snapshots"] == 1 and report["bytes_added"] < report["bytes_before"]
    assert not (tmp_path / SEASON / path).exists()
    assert load_calendar_snapshot(SEASON, ref, root=tmp_path) == snapshot
    assert reencode_calendar_snapshots(SEASON, root=tmp_path)["snapshots"] == 0


def test_season_reencoding_rewrites_inline_schedule_without_changing_facts(tmp_path):
    from tournament_scheduler.infrastructure.canonical_calendar_migration import reencode_season_calendar_evidence
    from tournament_scheduler.infrastructure.canonical_season_layout import LAYOUT_MONOLITHIC
    from tournament_scheduler.infrastructure.canonical_season_store import CanonicalSeasonSnapshot, CanonicalSeasonStore

    problem = _snapshot()["calendar_payload"]
    schedule = {
        "schema_version": 1,
        "season": SEASON,
        "fingerprint": "f",
        "revision": "r",
        "plan": {},
        "verification_context": {"problem": problem},
    }
    decisions = {"schema_version": 1, "season": SEASON, "canonical_state_revision": "r", "decisions": {}}
    store = CanonicalSeasonStore(tmp_path)
    store.write(
        CanonicalSeasonSnapshot(SEASON, schedule, decisions, None), require_absent=True, layout=LAYOUT_MONOLITHIC
    )
    path = tmp_path / SEASON / "schedule.json"
    path.write_text(json.dumps(schedule), encoding="utf-8")  # legacy inline form
    inline_size = path.stat().st_size

    report = reencode_season_calendar_evidence(SEASON, root=tmp_path)

    assert report["canonical_state_revision"] == "r"
    assert path.stat().st_size < inline_size / 5
    assert store.load(SEASON).schedule == schedule
