"""Durable phase journal serialization and fail-closed recovery parsing."""
from __future__ import annotations

import json
import os
from pathlib import Path

PREPARED, COMMITTED, ROLLED_BACK = "prepared", "committed", "rolled-back"
_RANK = {PREPARED: 0, ROLLED_BACK: 1, COMMITTED: 1}


class RecoveryRequired(OSError):
    """Delivery state is uncertain; retained holders identify what to reconcile."""


def write_json(path: Path, payload: dict) -> None:
    tmp = path.with_name(path.name + ".tmp")
    with tmp.open("w", encoding="utf-8") as stream:
        json.dump(payload, stream, indent=2)
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(tmp, path)
    if os.name != "nt":
        fd = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def read_journal(holder: Path) -> dict | None:
    path = holder / "journal.json"
    if not path.exists():
        if (holder / "previous").exists():
            raise RecoveryRequired(f"missing journal beside backup at {holder}")
        return None
    try:
        journal = json.loads(path.read_text(encoding="utf-8"))
        if journal["phase"] not in _RANK or not journal["participants"]:
            raise ValueError("bad phase/participants")
        for p in journal["participants"]:
            target, recorded = Path(p["target"]), Path(p["holder"])
            if (not target.is_absolute() or recorded.parent != target.parent
                    or not recorded.name.startswith(f".{target.name}.bundle-install-")
                    or p["kind"] not in {"dir", "zip"}
                    or not isinstance(p["had_old"], bool)
                    or not isinstance(p["new_fp"], str)
                    or (p["had_old"] and not isinstance(p["old_fp"], str))):
                raise ValueError("bad participant")
        return journal
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise RecoveryRequired(f"unreadable recovery journal {path}: {exc}") from exc
