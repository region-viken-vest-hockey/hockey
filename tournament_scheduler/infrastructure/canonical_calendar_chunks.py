"""Physical encoding shared by current and archived canonical calendar facts.

Other large canonical records reuse the same chunk format in their own archive.

Ordered sequences use content-defined boundaries, so insertion/deletion can
reuse the following unchanged chunks without storing per-event pointers or a
chain of deltas. Chunks are plain JSON (one row per line) for Git review.
"""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any, Callable, Mapping

CALENDAR_ARCHIVE = "evidence/calendar"
_DIGEST = re.compile(r"[0-9a-f]{64}")
_CLUB_LIST_KEYS = ("club_busy_dates", "club_busy_intervals")
_EVENT_LIST_KEY = "unclassified_calendar_events"
# Smaller chunks bound the bytes a scattered change rewrites; measured on the
# real 2026-2027 history this keeps a ~3% churn refresh under 1 MB.
_BOUNDARY_MASK = 7
_MAX_ROWS = 16


def is_digest(value: Any) -> bool:
    return isinstance(value, str) and _DIGEST.fullmatch(value) is not None


def _chunk_path(digest: str, archive: str = CALENDAR_ARCHIVE) -> str:
    return f"{archive}/chunks/{digest}.json"


def _ordered_chunks(rows: list[Any], files: dict[str, bytes], archive: str = CALENDAR_ARCHIVE) -> list[str]:
    items: list[bytes] = []
    digests: list[str] = []

    def flush() -> None:
        data = b"[\n" + b",\n".join(items) + b"\n]\n"
        digest = hashlib.sha256(data).hexdigest()
        files[_chunk_path(digest, archive)] = data
        digests.append(digest)
        items.clear()

    for row in rows:
        data = json.dumps(row, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
        items.append(data)
        # Mean natural boundary: 8 rows. Cap large chunks; the next natural
        # boundary still resynchronizes an insertion/deletion with old chunks.
        if hashlib.sha256(data).digest()[0] & _BOUNDARY_MASK == 0 or len(items) == _MAX_ROWS:
            flush()
    if items:
        flush()
    return digests


def _index_chunk(digests: list[str], files: dict[str, bytes], archive: str = CALENDAR_ARCHIVE) -> str:
    """Store a sequence's ordered chunk list as its own chunk, so a manifest only
    carries one digest per sequence and unchanged sequences cost nothing."""

    data = json.dumps(digests, separators=(",", ":")).encode()
    digest = hashlib.sha256(data).hexdigest()
    files[_chunk_path(digest, archive)] = data
    return digest


def split_records(records: list[Any]) -> tuple[str, dict[str, bytes]]:
    """Store each (large) record as its own chunk; return the digest of their ordered index.

    Appending a record therefore only adds that record and a new short index.
    """

    files: dict[str, bytes] = {}
    digests = [digest for record in records for digest in _ordered_chunks([record], files)]
    return _index_chunk(digests, files), files


def split_rows(rows: list[Any], archive: str) -> tuple[str, dict[str, bytes]]:
    """Store rows in content-defined chunks; return the digest of their ordered index."""

    files: dict[str, bytes] = {}
    return _index_chunk(_ordered_chunks(rows, files, archive), files, archive), files


def split_calendar_sequences(
    payload: Mapping[str, Any],
) -> tuple[dict[str, Any], list[dict[str, Any]], dict[str, bytes]]:
    """Remove only known event/date arrays, retaining all other payload fields."""
    inline = dict(payload)
    sequences = []
    files: dict[str, bytes] = {}
    if isinstance(inline.get(_EVENT_LIST_KEY), list):
        sequences.append(
            {"key": _EVENT_LIST_KEY, "index": _index_chunk(_ordered_chunks(inline.pop(_EVENT_LIST_KEY), files), files)}
        )
    for key in _CLUB_LIST_KEYS:
        if isinstance(inline.get(key), dict):
            clubs = inline[key] = dict(inline[key])
            for club, rows in sorted(clubs.items()):
                if isinstance(rows, list):
                    sequences.append(
                        {"key": key, "club": club, "index": _index_chunk(_ordered_chunks(rows, files), files)}
                    )
                    del clubs[club]
    return inline, sequences, files


def _verified_chunk(digest: str, read_chunk: Callable[[str], bytes], archive: str) -> bytes:
    data = read_chunk(_chunk_path(digest, archive))
    if hashlib.sha256(data).hexdigest() != digest:
        raise ValueError(f"Calendar chunk {digest} failed its integrity check")
    return data


def restore_records(
    index: Any, read_chunk: Callable[[str], bytes], archive: str = CALENDAR_ARCHIVE
) -> list[Any]:
    """Verify and concatenate every row an index chunk references, in order."""

    if not is_digest(index):
        raise ValueError("Invalid calendar chunk sequence")
    digests = json.loads(_verified_chunk(index, read_chunk, archive))
    if not isinstance(digests, list):
        raise ValueError("Invalid calendar chunk index")
    rows: list[Any] = []
    for digest in digests:
        if not is_digest(digest):
            raise ValueError("Invalid calendar chunk digest")
        records = json.loads(_verified_chunk(digest, read_chunk, archive))
        if not isinstance(records, list):
            raise ValueError(f"Invalid calendar chunk {digest}: expected an array")
        rows.extend(records)
    return rows


def restore_calendar_sequences(
    payload: dict[str, Any],
    sequences: Any,
    read_chunk: Callable[[str], bytes],
) -> dict[str, Any]:
    """Verify chunk contents and rebuild the original arrays without reordering."""
    if not isinstance(sequences, list):
        raise ValueError("Invalid calendar chunk manifest")
    for entry in sequences:
        if not isinstance(entry, dict):
            raise ValueError("Invalid calendar chunk sequence")
        key, club = entry.get("key"), entry.get("club")
        rows = restore_records(entry.get("index"), read_chunk)
        if key == _EVENT_LIST_KEY and club is None and key not in payload:
            payload[key] = rows
        elif key in _CLUB_LIST_KEYS and isinstance(club, str):
            clubs = payload.get(key)
            if not isinstance(clubs, dict) or club in clubs:
                raise ValueError("Invalid or duplicate club in calendar chunk manifest")
            clubs[club] = rows
        else:
            raise ValueError("Invalid or duplicate key in calendar chunk manifest")
    return payload


def read_calendar_chunk(season_directory: Path, relative: str) -> bytes:
    path = season_directory / relative
    if path.resolve() != season_directory.resolve() / relative:
        raise ValueError(f"Calendar chunk path must not traverse a symlink: {relative}")
    return path.read_bytes()
