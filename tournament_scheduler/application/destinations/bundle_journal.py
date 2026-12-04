"""One durable receipt per destination; parsing establishes exact holder ownership."""

from __future__ import annotations

import json
import os
import re
import stat
from pathlib import Path

PREPARED, COMMITTED, ROLLED_BACK = "prepared", "committed", "rolled-back"


class RecoveryRequired(OSError):
    """Uncertain delivery; retain the destination and its recovery holder."""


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


def read_journal(holder: Path, target: Path) -> dict:
    """Never infer ownership from a matching prefix or borrow another receipt."""
    path = holder / "journal.json"
    try:
        if holder.is_symlink() or not holder.is_dir() or not stat.S_ISREG(path.lstat().st_mode):
            raise ValueError("unsupported holder/receipt object")
        journal = json.loads(path.read_text(encoding="utf-8"))
        if set(journal) != {
            "transaction",
            "phase",
            "target",
            "holder",
            "kind",
            "old_fp",
            "old_identity",
            "new_fp",
            "new_identity",
        }:
            raise ValueError("unexpected receipt fields")
        if {p.name for p in holder.iterdir()} - {"incoming", "previous", "journal.json", "journal.json.tmp"}:
            raise ValueError("unrelated content in holder")
        transaction = journal["transaction"]
        if not isinstance(transaction, str) or not re.fullmatch(r"[0-9a-f]{32}", transaction):
            raise ValueError("bad transaction id")
        expected = target.parent / f".{target.name}.bundle-install-{transaction}"
        if (
            holder != expected
            or journal["target"] != str(target)
            or journal["holder"] != str(holder)
            or target != target.resolve()
            or journal["phase"] not in {PREPARED, COMMITTED, ROLLED_BACK}
            or journal["kind"] not in {"dir", "zip"}
        ):
            raise ValueError("inconsistent receipt ownership")
        for prefix in ("old", "new"):
            fp, identity = journal[f"{prefix}_fp"], journal[f"{prefix}_identity"]
            if prefix == "old" and fp is None and identity is None:
                continue
            if (
                not isinstance(fp, str)
                or not re.fullmatch(r"[0-9a-f]{64}", fp)
                or not isinstance(identity, list)
                or len(identity) != 3
                or any(type(n) is not int for n in identity)
            ):
                raise ValueError("invalid object identity/inventory")
            expected_type = stat.S_IFDIR if journal["kind"] == "dir" else stat.S_IFREG
            if stat.S_IFMT(identity[2]) != expected_type:
                raise ValueError("identity does not match destination kind")
        return journal
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise RecoveryRequired(f"unreadable recovery journal {path}: {exc}") from exc
