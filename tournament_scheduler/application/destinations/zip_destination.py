"""Validated ZIP serialization and the member-naming policy shared with folder delivery.

The canonical bundle service supplies already verified, sanitized bytes. This
transport only validates member names and round-trips the exact inventory.
"""

from __future__ import annotations

import unicodedata
import zipfile
from pathlib import Path

_INVALID_CHARS = frozenset('<>:"|?*\\')
_RESERVED = {"con", "prn", "aux", "nul", *(f"com{i}" for i in "123456789¹²³"), *(f"lpt{i}" for i in "123456789¹²³")}


def _bad_name(name: str) -> bool:
    if not name or name.startswith("/"):
        return True
    if any(ord(c) < 32 or ord(c) == 127 or c in _INVALID_CHARS for c in name):
        return True
    return any(
        part in {"", ".", ".."} or part.endswith((".", " ")) or part.split(".")[0].casefold() in _RESERVED
        for part in name.split("/")
    )


def validate_member_names(names: list[str]) -> None:
    """Reject absolute/traversal/control/Windows-invalid names, duplicates and file/dir prefix collisions."""
    keys: set[str] = set()
    components: dict[str, str] = {}
    for name in names:
        parts = name.split("/")
        for i in range(1, len(parts) + 1):
            original = "/".join(parts[:i])
            folded = unicodedata.normalize("NFC", original).casefold()
            if folded in components and components[folded] != original:
                raise ValueError(f"case/Unicode alias in bundle member: {name!r}")
            components[folded] = original
        key = unicodedata.normalize("NFC", name).casefold()
        if _bad_name(name) or key in keys:
            raise ValueError(f"unsafe or duplicate bundle member: {name!r}")
        keys.add(key)
    for key in keys:
        if any(other.startswith(key + "/") for other in keys):
            raise ValueError(f"bundle member {key!r} is both a file and a directory")


def write_verified_zip(files: dict[str, bytes], target: Path) -> None:
    """Write a private staged ZIP; the caller owns atomic destination installation.

    No implicit README, no non-atomic mode, no partial success.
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
