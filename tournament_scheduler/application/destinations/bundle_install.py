"""Independent, recoverable installs for folder and ZIP (not jointly atomic).

Each destination owns one lock, holder and receipt. Trusted destination parents
must not be concurrently renamed or edited by non-cooperating writers. See
``docs/offline-html-bundle.md`` for process-interruption recovery guarantees.
"""

from __future__ import annotations

import os
import shutil
import uuid
from contextlib import ExitStack
from pathlib import Path

from .zip_destination import write_verified_zip
from .bundle_inventory import (
    MANIFEST_NAME,
    OWNER,
    check_inventory,
    check_owned_dir,
    check_owned_zip,
    directory_files,
    fingerprint,
    tree_files,
)
from .bundle_locks import locks as _locks
from .bundle_journal import (
    PREPARED,
    COMMITTED,
    ROLLED_BACK,
    RecoveryRequired,
    read_journal,
    write_json as _write_json,
)
from .bundle_rename import rename_new

__all__ = ["MANIFEST_NAME", "OWNER", "directory_files", "fingerprint", "install_bundle", "recover", "RecoveryRequired"]


def _step(name: str) -> None:
    """Fault-injection seam; a no-op in production."""


def _overlap(a: Path, b: Path) -> bool:
    return a == b or a in b.parents or b in a.parents


def _no_symlinks(target: Path) -> None:
    if any(p.is_symlink() for p in (target, *target.parents)):
        raise ValueError(f"symlink in destination path: {target}")


def _path_policy(target: Path, canonical_root: Path) -> None:
    _no_symlinks(target)
    if _overlap(target.resolve(), canonical_root.resolve()):
        raise ValueError(f"destination overlaps canonical storage: {target}")


def validate_destinations(output_dir: Path | None, zip_path: Path | None, canonical_root: Path) -> list[Path]:
    """Pure path and ownership checks, before even creating lock files."""
    targets = [p.absolute() for p in (output_dir, zip_path) if p is not None]
    for target in targets:
        _path_policy(target, canonical_root)
    if len(targets) == 2 and _overlap(*[p.resolve() for p in targets]):
        raise ValueError("bundle destinations overlap")
    if output_dir and os.path.lexists(output_dir):
        check_owned_dir(output_dir)
    if zip_path and os.path.lexists(zip_path):
        check_owned_zip(zip_path)
    return targets


def _identity(path: Path) -> list[int] | None:
    try:
        s = path.lstat()
        return [s.st_dev, s.st_ino, s.st_mode]
    except FileNotFoundError:
        return None


def _remove(path: Path) -> None:
    try:
        if path.is_dir() and not path.is_symlink():
            shutil.rmtree(path)
        else:
            path.unlink(missing_ok=True)
    except FileNotFoundError:
        pass  # Idempotent cleanup after an interrupted prior attempt.


def _set_phase(receipt: dict, phase: str) -> None:
    receipt["phase"] = phase
    _write_json(Path(receipt["holder"]) / "journal.json", receipt)
    _step(f"phase-{phase}")


def _matches(path: Path, receipt: dict, prefix: str) -> bool:
    return _identity(path) == receipt[f"{prefix}_identity"] and fingerprint(path) == receipt[f"{prefix}_fp"]


def _restore(p: dict) -> None:
    """Only remove our exact installed object; restore backups without replacement."""
    target, previous = Path(p["target"]), Path(p["holder"]) / "previous"
    if os.path.lexists(previous):
        if not _matches(previous, p, "old"):
            raise RecoveryRequired(f"backup identity differs at {previous}")
        if os.path.lexists(target):
            if not _matches(target, p, "new"):
                raise RecoveryRequired(f"{target} holds unrecognised content; backup kept at {previous}")
            _remove(target)
        rename_new(previous, target)
        _step("rollback")
    elif _matches(target, p, "old"):
        return
    elif p["old_identity"] is None and _matches(target, p, "new"):
        _remove(target)
        _step("rollback")
    else:
        raise RecoveryRequired(f"cannot identify interrupted install at {target}")


def _cleanup(p: dict) -> list[str]:
    """Delete payloads first, durable outcome receipt last; retries are idempotent."""
    holder = Path(p["holder"])
    try:
        for name in ("previous", "incoming", "journal.json.tmp"):
            path = holder / name
            expected = p["old_identity"] if name == "previous" else p["new_identity"]
            if name != "journal.json.tmp" and os.path.lexists(path) and _identity(path) != expected:
                raise RecoveryRequired(f"cleanup object identity differs: {path}")
            _remove(path)
            _step("cleanup-content")
        (holder / "journal.json").unlink(missing_ok=True)
        _step("cleanup-receipt")
        holder.rmdir()
        _step("cleanup")
        return []
    except OSError:
        return [str(holder)]


def _holders_beside(target: Path) -> list[Path]:
    return sorted(target.parent.glob(f".{target.name}.bundle-install-*"))


def _recover_locked(target: Path) -> dict:
    actions, leftovers = [], []
    holders = _holders_beside(target)
    if len(holders) > 1:
        raise RecoveryRequired(f"multiple inconsistent holders beside {target}; retain all for inspection")
    for holder in holders:
        # An empty holder is the sole safe journal-less cleanup state. Staging
        # debris without a receipt is retained, never guessed to be ours.
        if holder.is_dir() and not holder.is_symlink() and not any(holder.iterdir()):
            holder.rmdir()
            actions.append("removed-staging-debris")
            continue
        p = read_journal(holder, target)
        phase = p["phase"]
        if phase == PREPARED:
            _restore(p)
            _set_phase(p, ROLLED_BACK)
            phase = ROLLED_BACK
        expected = "old" if phase == ROLLED_BACK else "new"
        if not _matches(target, p, expected):
            raise RecoveryRequired(f"terminal receipt does not match {target}; holder retained")
        actions.append("rolled-back" if phase == ROLLED_BACK else "committed-cleaned")
        leftovers.extend(_cleanup(p))
    return {"action": actions[-1] if actions else "none", "leftovers": leftovers}


def recover(destination: str | Path, *, canonical_root: Path = Path("season")) -> dict:
    """Recover this destination only; no other destination's outcome is inferred."""
    target = Path(destination).absolute()
    _path_policy(target, canonical_root)
    with _locks([target]):
        _path_policy(target, canonical_root)
        return _recover_locked(target)


def _apply(p: dict) -> None:
    target, holder = Path(p["target"]), Path(p["holder"])
    _no_symlinks(target)
    if _identity(target) != p["old_identity"]:
        raise ValueError(f"{target} changed while the install was prepared; nothing replaced")
    if p["old_identity"] is not None:
        rename_new(target, holder / "previous")
        _step("backup")
    rename_new(holder / "incoming", target)
    _step("install")


def _stage(target: Path, kind: str, staged: Path, files: dict) -> dict:
    transaction = uuid.uuid4().hex
    holder = target.parent / f".{target.name}.bundle-install-{transaction}"
    holder.mkdir()
    p = {
        "transaction": transaction,
        "phase": PREPARED,
        "target": str(target),
        "holder": str(holder),
        "kind": kind,
        "old_identity": _identity(target),
        "old_fp": fingerprint(target),
    }
    try:
        incoming = holder / "incoming"
        if kind == "dir":
            shutil.copytree(staged, incoming)
            if tree_files(incoming)[0] != files:
                raise ValueError("directory staging integrity mismatch")
        else:
            write_verified_zip(files, incoming)
        p.update(new_fp=fingerprint(incoming), new_identity=_identity(incoming))
        _write_json(holder / "journal.json", p)
        _step("journal")
        return p
    except BaseException:
        # No destructive operation has started; only this newly-created holder.
        shutil.rmtree(holder)
        raise


def install_bundle(
    staged: Path, *, output_dir: Path | None, zip_path: Path | None, canonical_root: Path, prepare_gate=None
) -> list[str]:
    """Stage/verify all, then independently commit each destination.

    A later destination failure does not undo an earlier committed destination.
    Errors explicitly name the committed targets. No fingerprinting occurs after
    the final revision gate; trusted parents and cooperative locks bind identities.
    """
    validate_destinations(output_dir, zip_path, canonical_root)
    targets = [(Path(t).resolve(), kind) for t, kind in ((output_dir, "dir"), (zip_path, "zip")) if t is not None]
    files, dirs = tree_files(staged)
    check_inventory(files, dirs)
    prepared, committed, leftovers = [], [], []
    with ExitStack() as stack:
        # Independent locks are held in deterministic order while staging all
        # destinations, so a stale revision refuses before either is changed.
        for target, _ in sorted(targets):
            stack.enter_context(_locks([target]))
        validate_destinations(output_dir, zip_path, canonical_root)
        for target, _ in targets:
            if _holders_beside(target):
                raise RecoveryRequired(f"pending install beside {target}; run explicit recovery")
        try:
            for target, kind in targets:
                prepared.append(_stage(target, kind, staged, files))
            for p in prepared:
                _no_symlinks(Path(p["target"]))
                if not _matches(Path(p["target"]), p, "old"):
                    raise ValueError(f"{p['target']} changed while staging; nothing replaced")
            if prepare_gate:
                prepare_gate()
        except BaseException as prep_exc:
            rollback_failed = []
            for p in prepared:
                try:
                    _set_phase(p, ROLLED_BACK)
                    leftovers.extend(_cleanup(p))
                except OSError as phase_exc:
                    rollback_failed.append((p, phase_exc))
            if leftovers or rollback_failed:
                names = [p['target'] for p, _ in rollback_failed]
                raise RecoveryRequired(
                    f"preparation refused; rollback write failed for {names}; cleanup incomplete: {leftovers}"
                ) from prep_exc
            raise
        for p in prepared:
            try:
                _apply(p)
            except BaseException as exc:
                try:
                    _restore(p)
                    _set_phase(p, ROLLED_BACK)
                    leftovers.extend(_cleanup(p))
                except (OSError, ValueError) as recovery_error:
                    raise RecoveryRequired(
                        f"committed={committed}; recovery required for {p['target']}: {recovery_error}"
                    ) from exc
                raise RecoveryRequired(
                    f"committed={committed}; failed={p['target']}; previous restored; recover any prepared destinations"
                ) from exc
            try:
                _set_phase(p, COMMITTED)
            except OSError as exc:
                raise RecoveryRequired(
                    f"installed {p['target']}; outcome receipt incomplete; recover this destination"
                ) from exc
            committed.append(p["target"])
            leftovers.extend(_cleanup(p))
    return leftovers
