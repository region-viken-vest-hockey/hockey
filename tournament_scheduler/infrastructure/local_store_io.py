"""Atomic local auxiliary JSON I/O and filesystem durability helpers."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Mapping




def _fsync_file(path: Path) -> None:
    """fsync a file to ensure durability."""
    if os.name == "nt":
        return
    with path.open("rb") as f:
        os.fsync(f.fileno())


def _fsync_directory(path: Path) -> None:
    """fsync a directory to ensure entry durability."""
    if os.name == "nt":
        return
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _atomic_write_json(path: Path, data: Mapping[str, Any]) -> None:
    """Atomically write JSON data to a file using temp + rename."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(".tmp")
    try:
        tmp_path.write_text(json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
        _fsync_file(tmp_path)
        os.replace(tmp_path, path)
        _fsync_directory(path.parent)
    finally:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)


def _read_json(path: Path) -> dict[str, Any] | None:
    """Read JSON from a file, returning None if not found or invalid."""
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return None
