"""Publication records are stored once as content-addressed chunks.

The logical decisions still hold every complete record, and an existing season is only
converted by the explicit re-encoding command.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from tests.test_canonical_season_layout import SEASON, _write_monolithic
from tournament_scheduler.infrastructure.canonical_calendar_migration import reencode_season_calendar_evidence
from tournament_scheduler.infrastructure.canonical_season_layout import (
    LAYOUT_PARTITIONED,
    SeasonStateError,
    encode_layout,
)
from tournament_scheduler.infrastructure.canonical_season_migration import migrate_season_to_partitioned
from tournament_scheduler.infrastructure.canonical_season_store import (
    CanonicalSeasonSnapshot,
    CanonicalSeasonStore,
)


def _with_publications(decisions: dict, count: int) -> dict:
    records = [
        {
            "publication_id": f"p{index}",
            "tournaments": [{"id": f"T{row}", "arena": "Nadderud", "note": "å" * 40} for row in range(180)],
            "publication_evidence": {
                "decision_snapshot": {
                    "approvals": {f"T{row}": {"status": "approved" if row < index else "pending"} for row in range(180)}
                }
            },
        }
        for index in range(count)
    ]
    lifecycle = {"state": "published_sealed", "publication_history": records, "published_baseline": records[-1]}
    return {**decisions, "season_lifecycle": lifecycle}


def _migrated_season(tmp_path: Path, publications: int) -> tuple[CanonicalSeasonStore, CanonicalSeasonSnapshot, Path]:
    root = tmp_path / "season"
    _write_monolithic(root)
    migrate_season_to_partitioned(SEASON, root=root)
    store = CanonicalSeasonStore(root)
    snapshot = store.load(SEASON)
    snapshot = snapshot.with_decisions(_with_publications(snapshot.decisions, publications))
    store.write(snapshot)
    return store, snapshot, root / SEASON / "decisions/operations.json"


def test_publication_records_are_stored_once_and_read_back_complete(tmp_path: Path) -> None:
    store, snapshot, operations = _migrated_season(tmp_path, 3)
    assert store.load(SEASON).decisions == snapshot.decisions
    assert operations.stat().st_size < 10_000
    chunks = operations.parents[1] / "evidence/lifecycle/chunks"
    before = {path.name for path in chunks.iterdir()}

    more = snapshot.with_decisions(_with_publications(snapshot.decisions, 4))
    store.write(more)
    assert store.load(SEASON).decisions == more.decisions
    assert operations.stat().st_size < 10_000
    added = [path for path in chunks.iterdir() if path.name not in before]
    # The unchanged tournament list is reused, so one publication adds far less than one record.
    assert sum(path.stat().st_size for path in added) < len(json.dumps(more.decisions["season_lifecycle"]["published_baseline"])) / 2


def test_a_missing_publication_record_chunk_fails_closed(tmp_path: Path) -> None:
    store, _snapshot, operations = _migrated_season(tmp_path, 2)
    next((operations.parents[1] / "evidence/lifecycle/chunks").iterdir()).unlink()
    with pytest.raises(SeasonStateError, match="publication records are unreadable"):
        store.load(SEASON)


def test_inline_publication_records_stay_inline_until_the_explicit_reencoding(tmp_path: Path) -> None:
    store, snapshot, operations = _migrated_season(tmp_path, 3)
    inline = encode_layout(
        SEASON, snapshot.schedule, snapshot.decisions, LAYOUT_PARTITIONED, inline_publication_records=True
    )
    for name, data in inline.items():
        (operations.parents[1] / name).write_bytes(data)
    assert store.load(SEASON).decisions == snapshot.decisions

    store.write(snapshot)
    assert operations.read_bytes() == inline["decisions/operations.json"]

    report = reencode_season_calendar_evidence(SEASON, root=store.root)
    before, after = report["canonical_file_bytes"]["decisions/operations.json"]
    assert after < before / 10
    assert store.load(SEASON).decisions == snapshot.decisions
