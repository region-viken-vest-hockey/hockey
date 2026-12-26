"""Physical encoding of the publication history inside ``decisions/operations.json``.

The logical decisions keep one complete record per publication under
``season_lifecycle`` (every tournament and the decision snapshot at that time), and
every rollback, audit and seal check reads it there. Successive records are nearly
identical, so on disk each large list or mapping inside ``season_lifecycle`` is
replaced by a reference into a content-addressed chunk archive: repeated content is
stored once and publishing adds only what changed.

The encoding is invisible above the persistence boundary and leaves the logical
payload and the canonical revision unchanged. A season whose stored file still holds
the records inline keeps that form until the explicit re-encoding command is run, so
no ordinary command converts an existing season as a side effect.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Callable, Mapping

from .canonical_calendar_chunks import restore_records, split_rows

LIFECYCLE_ARCHIVE = "evidence/lifecycle"
_LIFECYCLE_KEY = "season_lifecycle"
_ROWS, _ITEMS = "$rows", "$items"
# Below this, a reference and its chunk cost more than the value itself.
_INLINE_LIMIT = 4000


def _size(value: Any) -> int:
    return len(json.dumps(value, ensure_ascii=False, separators=(",", ":")))


def _uses_reference_keys(value: Any) -> bool:
    if isinstance(value, dict):
        return bool({_ROWS, _ITEMS} & set(value)) or any(map(_uses_reference_keys, value.values()))
    return isinstance(value, list) and any(map(_uses_reference_keys, value))


def _pack(value: Any, files: dict[str, bytes]) -> Any:
    """Replace every large list/mapping, innermost first, with a chunk reference."""

    if isinstance(value, dict):
        packed: Any = {key: _pack(item, files) for key, item in value.items()}
        kind, rows = _ITEMS, [[key, packed[key]] for key in sorted(packed)]
    elif isinstance(value, list):
        packed = [_pack(item, files) for item in value]
        kind, rows = _ROWS, packed
    else:
        return value
    if len(rows) < 2 or _size(packed) <= _INLINE_LIMIT:
        return packed
    index, chunks = split_rows(rows, LIFECYCLE_ARCHIVE)
    files.update(chunks)
    return {kind: index}


def _unpack(value: Any, read_chunk: Callable[[str], bytes]) -> Any:
    if isinstance(value, list):
        return [_unpack(item, read_chunk) for item in value]
    if not isinstance(value, dict):
        return value
    if set(value) == {_ROWS}:
        return _unpack(restore_records(value[_ROWS], read_chunk, LIFECYCLE_ARCHIVE), read_chunk)
    if set(value) == {_ITEMS}:
        rows = restore_records(value[_ITEMS], read_chunk, LIFECYCLE_ARCHIVE)
        if any(not isinstance(row, list) or len(row) != 2 for row in rows):
            raise ValueError("Invalid lifecycle record chunk: expected key/value pairs")
        return {key: _unpack(item, read_chunk) for key, item in rows}
    return {key: _unpack(item, read_chunk) for key, item in value.items()}


def externalize_lifecycle(payload: dict[str, Any]) -> tuple[dict[str, Any], dict[str, bytes]]:
    """Return the on-disk operations payload and the immutable chunks it references."""

    lifecycle = payload.get(_LIFECYCLE_KEY)
    if not isinstance(lifecycle, dict) or _uses_reference_keys(lifecycle):
        return payload, {}
    files: dict[str, bytes] = {}
    stored = {key: _pack(value, files) for key, value in lifecycle.items()}
    return ({**payload, _LIFECYCLE_KEY: stored}, files) if files else (payload, {})


def inline_lifecycle(payload: Mapping[str, Any], read_chunk: Callable[[str], bytes]) -> dict[str, Any]:
    """Restore the logical operations payload; an inline payload passes through."""

    lifecycle = payload.get(_LIFECYCLE_KEY)
    if not isinstance(lifecycle, dict) or not _uses_reference_keys(lifecycle):
        return dict(payload)
    return {**payload, _LIFECYCLE_KEY: _unpack(lifecycle, read_chunk)}


def stores_lifecycle_inline(operations_file: Path) -> bool:
    """True when a stored operations file would shrink by moving its records to chunks."""

    try:
        stored = json.loads(operations_file.read_bytes())
    except (OSError, ValueError):
        return False
    return isinstance(stored, dict) and bool(externalize_lifecycle(stored)[1])
