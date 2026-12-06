"""Bundle tree ownership and content identity; shared by staging, replacement and recovery."""

from __future__ import annotations

import hashlib
import json
import os
import stat
import zipfile
from pathlib import Path

from .zip_destination import validate_member_names

MANIFEST_NAME = "bundle_manifest.json"
OWNER = "rvv-local-bundle-v1"

# --- tree inspection --------------------------------------------------------


def tree_files(root: Path) -> tuple[dict[str, bytes], set[str]]:
    """Regular files and directories only; any other object type is refused."""
    files: dict[str, bytes] = {}
    dirs: set[str] = set()

    def walk(directory: Path, prefix: str) -> None:
        with os.scandir(directory) as entries:
            for entry in sorted(entries, key=lambda e: e.name):
                mode = entry.stat(follow_symlinks=False).st_mode
                rel = prefix + entry.name
                if stat.S_ISDIR(mode):
                    dirs.add(rel)
                    walk(Path(entry.path), rel + "/")
                elif stat.S_ISREG(mode):
                    files[rel] = Path(entry.path).read_bytes()
                else:
                    raise ValueError(f"unsupported object type in bundle tree: {rel}")

    walk(root, "")
    return files, dirs


def directory_files(root: Path) -> dict[str, bytes]:
    return tree_files(root)[0]


def check_inventory(files: dict[str, bytes], dirs: set[str]) -> None:
    """Manifest structure first, then exact membership, hashes and directory ancestry."""
    if MANIFEST_NAME not in files:
        raise ValueError("no bundle manifest")
    try:
        manifest = json.loads(files[MANIFEST_NAME])
        inventory = manifest["files"]
        if manifest.get("owner") != OWNER or not isinstance(inventory, dict):
            raise ValueError("bad owner/inventory")
        for name, info in inventory.items():
            if (
                not isinstance(name, str)
                or not isinstance(info.get("sha256"), str)
                or not isinstance(info.get("size"), int)
            ):
                raise ValueError("bad inventory entry")
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        raise ValueError(f"malformed bundle manifest: {exc}") from exc
    validate_member_names([*inventory, MANIFEST_NAME])
    if set(files) != {*inventory, MANIFEST_NAME}:
        raise ValueError("bundle membership differs from its manifest")
    for name, info in inventory.items():
        data = files[name]
        if hashlib.sha256(data).hexdigest() != info["sha256"] or len(data) != info["size"]:
            raise ValueError(f"bundle file differs from its manifest: {name}")
    ancestors = {"/".join(n.split("/")[:i]) for n in files for i in range(1, len(n.split("/")))}
    if dirs - ancestors:
        raise ValueError(f"unexpected directories in bundle: {sorted(dirs - ancestors)}")


def check_owned_dir(path: Path) -> None:
    """Raise unless *path* is absent-equivalent (empty) or a pristine owned bundle."""
    if not path.is_dir():
        raise ValueError(f"not an owned replaceable bundle directory: {path}")
    if not any(path.iterdir()):
        return
    try:
        check_inventory(*tree_files(path))
    except (ValueError, OSError) as exc:
        raise ValueError(f"not an owned replaceable bundle directory: {path} ({exc})") from exc


def check_owned_zip(path: Path) -> None:
    try:
        if not path.is_file():
            raise ValueError("not a regular file")
        with zipfile.ZipFile(path) as archive:
            for member in archive.infolist():
                mode = member.external_attr >> 16
                if stat.S_IFMT(mode) not in {0, stat.S_IFREG} or member.is_dir():
                    raise ValueError(f"unsupported ZIP member type: {member.filename}")
                if member.orig_filename != member.filename:
                    raise ValueError("ZIP member name was normalized")
            names = [m.orig_filename for m in archive.infolist()]
            validate_member_names(names)
            files = {n: archive.read(n) for n in names}
        check_inventory(files, set())
    except (ValueError, OSError, zipfile.BadZipFile) as exc:
        raise ValueError(f"not an owned replaceable bundle ZIP: {path} ({exc})") from exc


def fingerprint(path: Path) -> str | None:
    """Content identity of a folder or file; ``None`` when absent."""
    if not os.path.lexists(path):
        return None
    mode = path.lstat().st_mode
    if not (stat.S_ISDIR(mode) or stat.S_ISREG(mode)):
        raise ValueError(f"unsupported object type where a bundle output was expected: {path}")
    digest = hashlib.sha256()
    if stat.S_ISDIR(mode):
        files, dirs = tree_files(path)
        digest.update(b"dir\0" + json.dumps(sorted(dirs)).encode())
        for name in sorted(files):
            digest.update(name.encode() + b"\0" + hashlib.sha256(files[name]).digest())
    else:
        digest.update(b"file\0" + path.read_bytes())
    return digest.hexdigest()
