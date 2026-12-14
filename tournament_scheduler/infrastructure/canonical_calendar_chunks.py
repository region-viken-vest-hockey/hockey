"""Physical encoding shared by current and archived canonical calendar facts.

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


def is_digest(value: Any) -> bool:
    return isinstance(value, str) and _DIGEST.fullmatch(value) is not None


def _chunk_path(digest: str) -> str:
    return f"{CALENDAR_ARCHIVE}/chunks/{digest}.json"


def _ordered_chunks(rows: list[Any], files: dict[str, bytes]) -> list[str]:
    items: list[bytes] = []
    digests: list[str] = []

    def flush() -> None:
        data = b"[\n" + b",\n".join(items) + b"\n]\n"
        digest = hashlib.sha256(data).hexdigest()
        files[_chunk_path(digest)] = data
        digests.append(digest)
        items.clear()

    for row in rows:
        data = json.dumps(row, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
        items.append(data)
        # Mean natural boundary: 32 rows. Cap large chunks; the next natural
        # boundary still resynchronizes an insertion/deletion with old chunks.
        if hashlib.sha256(data).digest()[0] & 31 == 0 or len(items) == 64:
            flush()
    if items:
        flush()
    return digests


def split_calendar_sequences(
    payload: Mapping[str, Any],
) -> tuple[dict[str, Any], list[dict[str, Any]], dict[str, bytes]]:
    """Remove only known event/date arrays, retaining all other payload fields."""
    inline = dict(payload)
    sequences = []
    files: dict[str, bytes] = {}
    if isinstance(inline.get(_EVENT_LIST_KEY), list):
        sequences.append({"key": _EVENT_LIST_KEY, "chunks": _ordered_chunks(inline.pop(_EVENT_LIST_KEY), files)})
    for key in _CLUB_LIST_KEYS:
        if isinstance(inline.get(key), dict):
            clubs = inline[key] = dict(inline[key])
            for club, rows in sorted(clubs.items()):
                if isinstance(rows, list):
                    sequences.append({"key": key, "club": club, "chunks": _ordered_chunks(rows, files)})
                    del clubs[club]
    return inline, sequences, files


def restore_calendar_sequences(
    payload: dict[str, Any], sequences: Any, read_chunk: Callable[[str], bytes],
) -> dict[str, Any]:
    """Verify chunk contents and rebuild the original arrays without reordering."""
    if not isinstance(sequences, list):
        raise ValueError("Invalid calendar chunk manifest")
    for entry in sequences:
        if not isinstance(entry, dict) or not isinstance(entry.get("chunks"), list):
            raise ValueError("Invalid calendar chunk sequence")
        key, club = entry.get("key"), entry.get("club")
        rows: list[Any] = []
        for digest in entry["chunks"]:
            if not is_digest(digest):
                raise ValueError("Invalid calendar chunk digest")
            data = read_chunk(_chunk_path(digest))
            if hashlib.sha256(data).hexdigest() != digest:
                raise ValueError(f"Calendar chunk {digest} failed its integrity check")
            records = json.loads(data)
            if not isinstance(records, list):
                raise ValueError(f"Invalid calendar chunk {digest}: expected an array")
            rows.extend(records)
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
