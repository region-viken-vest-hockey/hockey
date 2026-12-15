"""``schedule.json`` references calendar chunks instead of embedding the problem.

The canonical store owns the physical encoding: the logical schedule, its
fingerprints and the canonical revision are identical to the inline form, and an
old inline ``schedule.json`` still reads (dual read).
"""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from tournament_scheduler.infrastructure.canonical_season_layout import (
    LAYOUT_MONOLITHIC,
    LAYOUT_PARTITIONED,
    SeasonStateError,
)
from tournament_scheduler.infrastructure.canonical_season_store import (
    CanonicalSeasonSnapshot,
    CanonicalSeasonStore,
)
from tournament_scheduler.season.state import canonical_state_revision

SEASON = "2026-2027"


def _snapshot(extra_events: int = 0) -> CanonicalSeasonSnapshot:
    events = [
        {"date": f"2026-10-{i % 28 + 1:02d}", "event": f"Øvelse {i}", "start": "15:00"}
        for i in range(300 + extra_events)
    ]
    problem = {
        "club_busy_intervals": {"A": events, "B": events[:50]},
        "club_busy_dates": {"A": ["2026-10-01"]},
        "unclassified_calendar_events": events[:20],
        "clubs": ["A", "B"],
    }
    schedule = {
        "schema_version": 1,
        "season": SEASON,
        "fingerprint": "fp",
        "revision": "rev-1",
        "plan": {"tournaments": []},
        "verification_context": {"problem": problem, "problem_fingerprint": "pf"},
    }
    decisions = {
        "schema_version": 1,
        "season": SEASON,
        "canonical_state_revision": "rev-1",
        "decisions": {},
        "history": [],
    }
    return CanonicalSeasonSnapshot(season=SEASON, schedule=schedule, decisions=decisions, export_context=None)


@pytest.mark.parametrize("layout", [LAYOUT_MONOLITHIC, LAYOUT_PARTITIONED])
def test_schedule_file_references_calendar_chunks_and_reads_back_identically(tmp_path: Path, layout: str) -> None:
    store = CanonicalSeasonStore(tmp_path)
    snapshot = _snapshot()
    store.write(snapshot, require_absent=True, layout=layout)

    on_disk = json.loads((tmp_path / SEASON / "schedule.json").read_text(encoding="utf-8"))
    stored_problem = on_disk["verification_context"]["problem"]
    assert stored_problem["club_busy_intervals"] == {}
    assert stored_problem["clubs"] == ["A", "B"]
    assert (tmp_path / SEASON / "evidence/calendar/chunks").is_dir()

    loaded = store.load(SEASON)
    assert loaded.schedule == snapshot.schedule
    assert canonical_state_revision(loaded.schedule, loaded.decisions) == "rev-1"


def test_small_change_rewrites_only_changed_chunks(tmp_path: Path) -> None:
    store = CanonicalSeasonStore(tmp_path)
    first = _snapshot()
    store.write(first, require_absent=True, layout=LAYOUT_PARTITIONED)
    chunks = tmp_path / SEASON / "evidence/calendar/chunks"
    before = {path.name for path in chunks.iterdir()}
    changed = copy.deepcopy(first.schedule)
    changed["verification_context"]["problem"]["club_busy_intervals"]["A"].insert(100, {"date": "2026-11-01"})
    store.write(first.with_schedule(changed), expected_revision="rev-1")
    added = {path.name for path in chunks.iterdir()} - before
    assert 0 < len(added) <= 6
    assert store.load(SEASON).schedule == changed


def test_inline_legacy_schedule_remains_readable_and_a_schedule_change_converges(tmp_path: Path) -> None:
    store = CanonicalSeasonStore(tmp_path)
    snapshot = _snapshot()
    store.write(snapshot, require_absent=True, layout=LAYOUT_MONOLITHIC)
    (tmp_path / SEASON / "schedule.json").write_text(json.dumps(snapshot.schedule), encoding="utf-8")
    assert store.load(SEASON).schedule == snapshot.schedule
    changed = copy.deepcopy(snapshot.schedule)
    changed["verification_context"]["problem"]["clubs"].append("C")
    store.write(snapshot.with_schedule(changed), expected_revision="rev-1")
    stored = json.loads((tmp_path / SEASON / "schedule.json").read_text())["verification_context"]["problem"]
    assert stored["club_busy_intervals"] == {}
    assert store.load(SEASON).schedule == changed


def test_missing_or_replaced_calendar_chunk_fails_closed(tmp_path: Path) -> None:
    store = CanonicalSeasonStore(tmp_path)
    store.write(_snapshot(), require_absent=True, layout=LAYOUT_PARTITIONED)
    chunk = max((tmp_path / SEASON / "evidence/calendar/chunks").iterdir(), key=lambda path: path.stat().st_size)
    chunk.write_bytes(b"[]")
    with pytest.raises(SeasonStateError, match="calendar evidence"):
        store.load(SEASON)
    chunk.unlink()
    with pytest.raises(SeasonStateError, match="calendar evidence"):
        store.load(SEASON)


def test_commit_that_does_not_change_the_schedule_keeps_its_bytes(tmp_path: Path) -> None:
    store = CanonicalSeasonStore(tmp_path)
    snapshot = _snapshot()
    store.write(snapshot, require_absent=True, layout=LAYOUT_MONOLITHIC)
    path = tmp_path / SEASON / "schedule.json"
    path.write_text(json.dumps(snapshot.schedule), encoding="utf-8")  # legacy inline form
    legacy = path.read_bytes()
    store.write(snapshot, expected_revision="rev-1")
    assert path.read_bytes() == legacy
