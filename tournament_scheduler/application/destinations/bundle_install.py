"""One recoverable installation transaction for a bundle folder and/or ZIP.

Stage both outputs, call the revision gate, then install under ordered locks.
Fsynced phase journals distinguish interrupted installation from cleanup;
identity-bound recovery keeps uncertain destinations and backups intact.
This is not globally atomic. Destination parents must be trusted. Recovery,
power-loss limits and operator commands: ``docs/offline-html-bundle.md``.
"""
from __future__ import annotations

import os
import shutil
import tempfile
from pathlib import Path

from .zip_destination import write_verified_zip
from .bundle_inventory import (
    MANIFEST_NAME, OWNER, check_inventory as _check_inventory, check_owned_dir, check_owned_zip,
    directory_files, fingerprint, tree_files,
)
from .bundle_locks import locks as _locks
from .bundle_journal import (
    PREPARED, COMMITTED, ROLLED_BACK, RecoveryRequired, _RANK,
    read_journal as _read_journal, write_json as _write_json,
)

__all__ = ["MANIFEST_NAME", "OWNER", "directory_files", "fingerprint", "install_bundle", "recover", "RecoveryRequired"]

def _step(name: str) -> None:
    """Fault-injection seam; a no-op in production."""


def _overlap(a: Path, b: Path) -> bool:
    return a == b or a in b.parents or b in a.parents


def _no_symlinks(target: Path) -> None:
    if any(p.is_symlink() for p in (target, *target.parents)):
        raise ValueError(f"symlink in destination path: {target}")


# --- validation ---------------------------------------------------------------

def validate_destinations(output_dir: Path | None, zip_path: Path | None, canonical_root: Path) -> list[Path]:
    """Path policy plus ownership of anything that exists (pure checks, no pending-journal handling)."""
    targets = [p.absolute() for p in (output_dir, zip_path) if p is not None]
    canonical = canonical_root.resolve()
    for target in targets:
        _no_symlinks(target)
        if _overlap(target.resolve(), canonical):
            raise ValueError(f"destination overlaps canonical storage: {target}")
    if len(targets) == 2 and _overlap(targets[0].resolve(), targets[1].resolve()):
        raise ValueError("bundle destinations overlap")
    if output_dir and os.path.lexists(output_dir):
        check_owned_dir(output_dir.absolute())
    if zip_path and os.path.lexists(zip_path):
        check_owned_zip(zip_path.absolute())
    return targets


# --- journal ---------------------------------------------------------------

def _set_phase(journal: dict, phase: str) -> None:
    journal["phase"] = phase
    for p in journal["participants"]:
        holder = Path(p["holder"])
        if holder.is_dir():
            _write_json(holder / "journal.json", journal)
    _step(f"phase-{phase}")


def _remove(path: Path) -> None:
    if path.is_dir() and not path.is_symlink():
        shutil.rmtree(path)
    else:
        path.unlink(missing_ok=True)


def _restore(p: dict) -> None:
    """Idempotently return one participant to its previous state, or refuse."""
    target, previous = Path(p["target"]), Path(p["holder"]) / "previous"
    try:
        current = fingerprint(target)
    except (ValueError, OSError) as exc:
        raise RecoveryRequired(f"cannot identify {target}: {exc}") from exc
    if previous.exists():
        if fingerprint(previous) != p["old_fp"]:
            raise RecoveryRequired(f"backup identity differs at {previous}; nothing restored")
        if current is not None and current == p["new_fp"]:
            _remove(target)
        elif current is not None:
            raise RecoveryRequired(f"{target} holds unrecognised content; backup kept at {previous}")
        os.replace(previous, target)
        _step("rollback")
    elif not p["had_old"] and current is not None and current == p["new_fp"]:
        _remove(target)  # our no-replace install completed; undo it
    elif p["had_old"] and current != p["old_fp"]:
        raise RecoveryRequired(f"{target} no longer matches its previous content and no backup exists")
    elif not p["had_old"] and current is not None:
        raise RecoveryRequired(f"cannot identify interrupted install at {target}")


def _cleanup(journal: dict) -> list[str]:
    leftovers = []
    for p in journal["participants"]:
        holder = Path(p["holder"])
        try:
            if holder.exists():
                shutil.rmtree(holder)
        except OSError:
            leftovers.append(str(holder))
        _step("cleanup")
    return leftovers


def _holders_beside(target: Path) -> list[Path]:
    return sorted(target.parent.glob(f".{target.name}.bundle-install-*"))


def _combined_journal(holders: list[Path]) -> dict | None:
    journals = [j for j in (_read_journal(h) for h in holders) if j]
    if not journals:
        return None
    best = max(journals, key=lambda j: _RANK[j["phase"]])
    return best


def _settle_pending(target: Path) -> None:
    """Under the target lock: clear finished/never-started holders, refuse an unfinished install."""
    holders = _holders_beside(target)
    if not holders:
        return
    journal = _combined_journal(holders)
    if journal is None:  # killed while staging: nothing destructive ever happened
        for holder in holders:
            shutil.rmtree(holder, ignore_errors=False)
        return
    if journal["phase"] == PREPARED:
        raise RecoveryRequired(
            f"an earlier bundle install beside {target} did not finish; run bundle recovery for this destination"
        )
    if _cleanup(journal):
        raise RecoveryRequired(f"cleanup of a finished install beside {target} is incomplete; remove {holders}")


def recover(destination: str | Path) -> dict:
    """Operator recovery for one destination: roll back an unfinished install or finish its cleanup."""
    target = Path(destination).absolute()
    holders = _holders_beside(target)
    # Cleanup may have removed this participant's holder before interruption.
    # Any surviving participant journal still identifies the complete transaction.
    for holder in target.parent.glob(".*.bundle-install-*"):
        candidate = _read_journal(holder)
        if candidate and any(p["target"] == str(target) for p in candidate["participants"]):
            if holder not in holders:
                holders.append(holder)
    journal = _combined_journal(holders)
    if journal is None:
        with _locks([target]):
            if _combined_journal(holders) is not None:
                raise RecoveryRequired("transaction advanced before recovery acquired its lock; retry recovery")
            for holder in holders:
                if holder.exists():
                    shutil.rmtree(holder)
        return {"action": "none" if not holders else "removed-staging-debris", "leftovers": []}
    with _locks([Path(p["target"]) for p in journal["participants"]]):
        # The installer can finish between discovery and lock acquisition. Never
        # restore from a stale in-memory prepared journal after it has committed.
        journal = _combined_journal(holders)
        if journal is None:
            return {"action": "none", "leftovers": []}
        phase = journal["phase"]
        if phase == PREPARED:
            for p in reversed(journal["participants"]):
                _restore(p)
            _set_phase(journal, ROLLED_BACK)
            phase = ROLLED_BACK
        leftovers = _cleanup(journal)
    return {"action": "rolled-back" if phase == ROLLED_BACK else "committed-cleaned", "leftovers": leftovers}


# --- install ---------------------------------------------------------------

def _apply(p: dict) -> None:
    target, holder = Path(p["target"]), Path(p["holder"])
    _no_symlinks(target)
    if fingerprint(target) != p["old_fp"]:
        raise ValueError(f"{target} changed while the install was prepared; nothing replaced")
    if p["had_old"]:
        os.replace(target, holder / "previous")
        _step("backup")
    if os.path.lexists(target):
        raise ValueError(f"{target} appeared during the install; refusing to replace it")
    incoming = holder / "incoming"
    from .bundle_rename import rename_new

    try:
        rename_new(incoming, target)
    except FileExistsError:
        raise ValueError(f"{target} appeared during the install; refusing to replace it") from None
    _step("install")


def install_bundle(staged: Path, *, output_dir: Path | None, zip_path: Path | None,
                   canonical_root: Path, prepare_gate=None) -> list[str]:
    """Install both outputs or restore both. Returns holders whose cleanup was incomplete.

    ``prepare_gate`` runs after staging and journaling, immediately before the
    first destructive step; raising aborts with previous outputs untouched.
    ``RecoveryRequired`` means delivery state needs recovery (see :func:`recover`).
    """
    wanted = [(output_dir, "dir"), (zip_path, "zip")]
    targets = [(Path(t).absolute(), kind) for t, kind in wanted if t is not None]
    with _locks([t for t, _ in targets]):
        for target, _ in targets:
            _settle_pending(target)
        validate_destinations(output_dir, zip_path, canonical_root)
        files, dirs = tree_files(staged)
        _check_inventory(files, dirs)
        participants: list[dict] = []
        journal = {"phase": PREPARED, "participants": participants}
        try:
            for target, kind in targets:
                target.parent.mkdir(parents=True, exist_ok=True)
                holder = Path(tempfile.mkdtemp(prefix=f".{target.name}.bundle-install-", dir=target.parent))
                old_fp = fingerprint(target)
                p = {"target": str(target), "holder": str(holder), "kind": kind,
                     "had_old": old_fp is not None, "old_fp": old_fp, "new_fp": None}
                participants.append(p)
                incoming = holder / "incoming"
                if kind == "dir":
                    shutil.copytree(staged, incoming)
                else:
                    write_verified_zip(files, incoming)
                p["new_fp"] = fingerprint(incoming)
                if kind == "dir" and tree_files(incoming)[0] != files:
                    raise ValueError("directory staging integrity mismatch")
        except BaseException as exc:
            leftovers = _cleanup({"participants": participants})
            if leftovers:
                raise RecoveryRequired(f"staging failed ({exc}); staging debris retained: {leftovers}") from exc
            raise
        for p in participants:
            _write_json(Path(p["holder"]) / "journal.json", journal)
        _step("journal")
        started = False
        try:
            if prepare_gate is not None:
                prepare_gate()
            for p in participants:
                _no_symlinks(Path(p["target"]))
                if fingerprint(Path(p["target"])) != p["old_fp"]:
                    raise ValueError(f"{p['target']} changed while staging; nothing replaced")
            started = True
            for p in participants:
                _apply(p)
        except BaseException as exc:
            try:
                for p in reversed(participants) if started else []:
                    _restore(p)
                _set_phase(journal, ROLLED_BACK)
            except (RecoveryRequired, OSError) as rollback_error:
                raise RecoveryRequired(
                    f"install failed ({exc}); rollback incomplete ({rollback_error}); "
                    f"holders retained: {[p['holder'] for p in participants]}"
                ) from exc
            leftovers = _cleanup(journal)
            if leftovers:
                raise RecoveryRequired(f"install refused ({exc}); rolled-back cleanup incomplete: {leftovers}") from exc
            raise
        try:
            _set_phase(journal, COMMITTED)
        except OSError as exc:
            # A participant may already have a durable committed receipt. Keep
            # every output/backup; recovery uses that receipt, never rolls back
            # a transaction whose cleanup was authorized.
            raise RecoveryRequired(f"outputs installed; commit journal incomplete: {exc}") from exc
        return _cleanup(journal)
