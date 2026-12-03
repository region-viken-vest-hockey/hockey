"""One recoverable installation transaction for a bundle folder and/or ZIP.

Stage *all* outputs on their destination filesystems before touching targets.
Keep backups and an on-disk recovery record until install or rollback completes.
A pending record refuses a new install: an operator must restore its backups
(or accept the new outputs) before deleting the record. Never discard recovery
material on an installation/rollback failure or process interruption.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import tempfile
from pathlib import Path

from .zip_destination import validate_member_names, write_verified_zip

MANIFEST_NAME = "bundle_manifest.json"
OWNER = "rvv-local-bundle-v1"


class RecoveryRequired(OSError):
    """An install could not be rolled back; retained records identify recovery."""


def _overlap(a: Path, b: Path) -> bool:
    return a == b or a in b.parents or b in a.parents


def _owned(files: dict[str, bytes]) -> bool:
    try:
        manifest = json.loads(files[MANIFEST_NAME])
        inventory = manifest["files"]
        return (manifest.get("owner") == OWNER
                and set(files) == {*inventory, MANIFEST_NAME}
                and all(hashlib.sha256(files[n]).hexdigest() == info["sha256"]
                        and len(files[n]) == info["size"] for n, info in inventory.items()))
    except (ValueError, KeyError, TypeError):
        return False


def directory_files(root: Path) -> dict[str, bytes]:
    paths = sorted(root.rglob("*"))
    if any(p.is_symlink() for p in paths):
        raise ValueError("bundle contains symlinks")
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in paths if p.is_file()}


def validate_destinations(output_dir: Path | None, zip_path: Path | None,
                          canonical_root: Path) -> list[Path]:
    """No symlink components, overlap, foreign content or pending transactions."""
    targets = [p.absolute() for p in (output_dir, zip_path) if p is not None]
    canonical = canonical_root.resolve()
    for target in targets:
        if any(p.is_symlink() for p in (target, *target.parents)):
            raise ValueError(f"symlink destination: {target}")
        if _overlap(target.resolve(), canonical):
            raise ValueError(f"destination overlaps canonical storage: {target}")
        if list(target.parent.glob(f".{target.name}.bundle-install-*")):
            raise RecoveryRequired(f"pending bundle installation beside {target}; recover it first")
    if len(targets) == 2 and _overlap(targets[0].resolve(), targets[1].resolve()):
        raise ValueError("bundle destinations overlap")
    if output_dir and output_dir.exists():
        if not output_dir.is_dir() or not _owned(directory_files(output_dir)):
            raise ValueError(f"not an owned replaceable bundle directory: {output_dir}")
    if zip_path and zip_path.exists():
        import zipfile

        try:
            with zipfile.ZipFile(zip_path) as archive:
                validate_member_names(archive.namelist())
                owned = _owned({n: archive.read(n) for n in archive.namelist()})
        except (OSError, ValueError, zipfile.BadZipFile):
            owned = False
        if not owned:
            raise ValueError(f"not an owned replaceable bundle ZIP: {zip_path}")
    return targets


def _remove(path: Path) -> None:
    if path.is_dir():
        shutil.rmtree(path)
    else:
        path.unlink(missing_ok=True)


def install_bundle(staged: Path, *, output_dir: Path | None, zip_path: Path | None,
                   canonical_root: Path) -> None:
    """Install both or restore both; rollback failures retain every backup.

    ``RecoveryRequired`` is distinct from refusal: delivery state is uncertain
    and paths in the recovery records must be reconciled before another run.
    """
    validate_destinations(output_dir, zip_path, canonical_root)
    records: list[dict] = []
    keep = False
    try:
        files = directory_files(staged)
        if not _owned(files):
            raise ValueError("staged bundle ownership/integrity check failed")
        for target, is_dir in ((output_dir, True), (zip_path, False)):
            if target is None:
                continue
            target = target.absolute()
            target.parent.mkdir(parents=True, exist_ok=True)
            holder = Path(tempfile.mkdtemp(prefix=f".{target.name}.bundle-install-", dir=target.parent))
            record = {"target": target, "holder": holder, "had_old": target.exists(),
                      "installed": False, "backed_up": False}
            records.append(record)  # staging is inside the cleanup boundary
            incoming = holder / "incoming"
            if is_dir:
                shutil.copytree(staged, incoming)
                if directory_files(incoming) != files:
                    raise ValueError("directory staging integrity mismatch")
            else:
                write_verified_zip(files, incoming)
        # Every record names all participants so interrupted installs can be
        # recovered together, even when their parents are on different disks.
        journal = [{"target": str(r["target"]), "holder": str(r["holder"]),
                    "had_old": r["had_old"]} for r in records]
        for r in records:
            with (r["holder"] / "recovery.json").open("w", encoding="utf-8") as stream:
                json.dump(journal, stream, indent=2)
                stream.flush()
                os.fsync(stream.fileno())
        try:
            for r in records:
                if r["had_old"]:
                    os.replace(r["target"], r["holder"] / "old")
                    r["backed_up"] = True
                os.replace(r["holder"] / "incoming", r["target"])
                r["installed"] = True
        except Exception as install_error:
            failures = []
            for r in reversed(records):
                try:
                    if r["installed"]:
                        _remove(r["target"])
                    if r["backed_up"]:
                        os.replace(r["holder"] / "old", r["target"])
                except OSError as exc:
                    failures.append(str(exc))
            if failures:
                keep = True
                raise RecoveryRequired(
                    f"install failed: {install_error}; rollback failed: {failures}; "
                    f"retained recovery records: {[str(r['holder']) for r in records]}"
                ) from install_error
            raise
    except BaseException as exc:
        # KeyboardInterrupt/SystemExit may occur between renames. Preserve
        # journals/backups even if the in-memory flags were not yet updated.
        if not isinstance(exc, Exception):
            keep = any((r["holder"] / "recovery.json").exists() for r in records)
        raise
    finally:
        if not keep:
            for r in records:
                shutil.rmtree(r["holder"], ignore_errors=True)
