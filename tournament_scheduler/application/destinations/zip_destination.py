"""Validated ZIP serialization, not a second manual-sharing/export API.

The canonical bundle service supplies already verified, sanitized bytes. This
transport only validates member names and round-trips the exact inventory.
"""
from __future__ import annotations

import unicodedata
import zipfile
from pathlib import Path, PurePosixPath


def validate_member_names(names: list[str]) -> None:
    seen: set[str] = set()
    reserved = {"con", "prn", "aux", "nul", *(f"com{i}" for i in range(1, 10)),
                *(f"lpt{i}" for i in range(1, 10))}
    for name in names:
        parts = PurePosixPath(name).parts
        key = unicodedata.normalize("NFC", name).casefold()
        if (not parts or name.startswith("/") or "\\" in name or ":" in name
                or any(p in {".", ".."} or p.endswith((".", " "))
                       or p.split(".")[0].casefold() in reserved for p in name.split("/"))
                or any(not p for p in name.split("/")) or key in seen):
            raise ValueError(f"unsafe or duplicate ZIP member: {name!r}")
        seen.add(key)


def write_verified_zip(files: dict[str, bytes], target: Path) -> None:
    """Write a private staged ZIP; caller owns atomic destination installation.

    No implicit README, non-atomic mode, filesystem extraction or partial success.
    """
    validate_member_names(list(files))
    with zipfile.ZipFile(target, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, content in sorted(files.items()):
            archive.writestr(name, content)
    with zipfile.ZipFile(target) as archive:
        if sorted(archive.namelist()) != sorted(files):
            raise ValueError("ZIP inventory mismatch")
        if any(archive.read(name) != content for name, content in files.items()):
            raise ValueError("ZIP content mismatch")
