"""Independent destination receipts: process interruption and strict ownership."""

from __future__ import annotations

# ruff: noqa: F811
import json
import multiprocessing
import os
import shutil
from contextlib import contextmanager
from pathlib import Path

import pytest

from tournament_scheduler.application.destinations import bundle_install as bi
from tests.test_bundle_destinations import world, hook, install_new, make_bundle, holders  # noqa: F401

fork_only = pytest.mark.skipif(not hasattr(os, "fork"), reason="kill tests need fork")


def _run_killed(step, fn):
    def child():
        bi._step = lambda name: os._exit(9) if name == step else None
        try:
            fn()
        except BaseException:
            os._exit(3)
        os._exit(0)

    proc = multiprocessing.get_context("fork").Process(target=child)
    proc.start()
    proc.join(30)
    assert not proc.is_alive(), "special file/lock must not hang recovery"
    return proc.exitcode


def _single(world, kind="dir"):
    tmp, canonical, out, archive = world
    target = out if kind == "dir" else archive

    def install(prepare_gate=None):
        return bi.install_bundle(
            make_bundle(tmp / "next", "new"),
            output_dir=target if kind == "dir" else None,
            zip_path=target if kind == "zip" else None,
            canonical_root=canonical,
            prepare_gate=prepare_gate,
        )

    return target, install


def test_journal_phase_is_durable_before_backups_are_removed(world, hook):
    _, _, out, _ = world
    phases = []

    def check():
        committed = [
            h for h in holders(out.parent) if json.loads((h / "journal.json").read_text())["phase"] == "committed"
        ]
        assert len(committed) == 1
        assert (committed[0] / "previous").exists()
        phases.append("committed")

    hook("phase-committed", check)
    install_new(*world)
    assert phases == ["committed", "committed"]


def test_incomplete_cleanup_requires_explicit_single_destination_recovery(world, monkeypatch):
    _, canonical, out, archive = world
    real = shutil.rmtree
    monkeypatch.setattr(bi.shutil, "rmtree", lambda *a, **k: (_ for _ in ()).throw(OSError("busy")))
    assert len(install_new(*world)) == 1  # ZIP backup is unlink, independent of rmtree
    monkeypatch.setattr(bi.shutil, "rmtree", real)
    with pytest.raises(bi.RecoveryRequired, match="explicit recovery"):
        install_new(*world)
    assert bi.recover(out, canonical_root=canonical)["action"] == "committed-cleaned"
    assert bi.recover(archive)["action"] == "none"
    install_new(*world)


@fork_only
@pytest.mark.parametrize("kind", ["dir", "zip"])
@pytest.mark.parametrize("absent", [False, True])
@pytest.mark.parametrize(
    "step,expected",
    [
        ("journal", "old"),
        ("backup", "old"),
        ("install", "old"),
        ("phase-committed", "new"),
        ("cleanup-content", "new"),
        ("cleanup-receipt", "new"),
        ("cleanup", "new"),
    ],
)
def test_single_destination_interruption(world, kind, absent, step, expected):
    target, install = _single(world, kind)
    if absent:
        bi._remove(target)
        if step == "backup":
            return  # No backup operation exists for an initially absent target.
    assert _run_killed(step, install) == 9
    result = bi.recover(target)
    assert result["leftovers"] == []
    if expected == "old" and absent:
        assert not target.exists()
    else:
        if kind == "dir":
            assert (target / "a.html").read_text() == expected
        else:
            import zipfile

            with zipfile.ZipFile(target) as z:
                assert z.read("a.html") == expected.encode()
    assert not holders(target.parent)
    assert bi.recover(target)["action"] == "none"
    install()


@fork_only
@pytest.mark.parametrize("first", ["dir", "zip"])
def test_different_parents_have_independent_outcomes(world, first):
    tmp, canonical, out, _ = world
    archive = tmp / "other-parent" / "out.zip"
    bi.install_bundle(make_bundle(tmp / "oldzip", "old"), output_dir=None, zip_path=archive, canonical_root=canonical)
    assert _run_killed("phase-committed", lambda: install_new(tmp, canonical, out, archive)) == 9
    a, b = (out, archive) if first == "dir" else (archive, out)
    bi.recover(a)
    bi.recover(b)
    assert (out / "a.html").read_text() == "new"
    import zipfile

    with zipfile.ZipFile(archive) as z:
        assert z.read("a.html") == b"old"
    assert not holders(out.parent) and not holders(archive.parent)


@fork_only
@pytest.mark.parametrize(
    "corruption",
    ["missing", "json", "structure", "transaction", "target", "holder", "kind", "phase", "participants", "unrelated"],
)
def test_inconsistent_receipts_preserve_everything(world, corruption):
    target, install = _single(world)
    assert _run_killed("backup", install) == 9
    holder = holders(target.parent)[0]
    path = holder / "journal.json"
    data = json.loads(path.read_text())
    if corruption == "missing":
        path.unlink()
    elif corruption == "json":
        path.write_text("not-json")
    elif corruption == "structure":
        path.write_text("[]")
    elif corruption == "unrelated":
        (holder / "precious").write_text("foreign")
    else:
        data[corruption] = {
            "transaction": "0" * 32,
            "target": str(target.parent / "foreign"),
            "holder": str(holder.parent / "foreign"),
            "kind": "zip",
            "phase": "unknown",
            "participants": [],
        }[corruption]
        path.write_text(json.dumps(data))
    before = {str(p): p.read_bytes() for p in holder.rglob("*") if p.is_file()}
    with pytest.raises(bi.RecoveryRequired):
        bi.recover(target)
    assert before == {str(p): p.read_bytes() for p in holder.rglob("*") if p.is_file()}
    assert (holder / "previous" / "a.html").read_text() == "old"


@fork_only
def test_multiple_contradictory_holders_are_refused_without_cleanup(world):
    target, install = _single(world)
    assert _run_killed("phase-committed", install) == 9
    holder = holders(target.parent)[0]
    other = holder.with_name(holder.name[:-32] + "0" * 32)
    shutil.copytree(holder, other)
    receipt = json.loads((other / "journal.json").read_text())
    receipt.update(transaction="0" * 32, holder=str(other), phase="prepared")
    (other / "journal.json").write_text(json.dumps(receipt))
    with pytest.raises(bi.RecoveryRequired, match="multiple inconsistent"):
        bi.recover(target)
    assert holder.exists() and other.exists()


@fork_only
def test_byte_identical_substitution_does_not_authorize_rollback(world):
    target, install = _single(world)
    assert _run_killed("install", install) == 9
    moved = target.with_name("moved")
    target.rename(moved)
    shutil.copytree(moved, target)
    with pytest.raises(bi.RecoveryRequired, match="unrecognised"):
        bi.recover(target)
    assert (target / "a.html").read_text() == "new"
    assert (holders(target.parent)[0] / "previous" / "a.html").read_text() == "old"


@fork_only
def test_restore_is_no_replace_when_foreign_target_appears(world, monkeypatch):
    target, install = _single(world)
    assert _run_killed("backup", install) == 9
    rename = bi.rename_new

    def appear(src, dst):
        if src.name == "previous":
            dst.mkdir()
            (dst / "precious").write_text("foreign")
        rename(src, dst)

    monkeypatch.setattr(bi, "rename_new", appear)
    with pytest.raises(FileExistsError):
        bi.recover(target)
    assert (target / "precious").read_text() == "foreign"
    assert (holders(target.parent)[0] / "previous").exists()


@fork_only
def test_recovery_reads_receipt_only_after_lock(world, monkeypatch):
    target, install = _single(world)
    assert _run_killed("install", install) == 9
    lock = bi._locks

    @contextmanager
    def finished(targets):
        holder = holders(target.parent)[0]
        receipt = bi.read_journal(holder, target)
        bi._set_phase(receipt, "committed")
        bi._cleanup(receipt)
        with lock(targets):
            yield

    monkeypatch.setattr(bi, "_locks", finished)
    assert bi.recover(target)["action"] == "none"
    assert (target / "a.html").read_text() == "new"


def test_no_replace_primitive_preserves_even_empty_foreign_directory(tmp_path):
    from tournament_scheduler.application.destinations.bundle_rename import rename_new

    source, target = tmp_path / "incoming", tmp_path / "target"
    source.mkdir()
    (source / "new").write_text("ours")
    target.mkdir()
    identity = target.stat().st_ino
    with pytest.raises(FileExistsError):
        rename_new(source, target)
    assert target.stat().st_ino == identity and not list(target.iterdir())


@fork_only
def test_rollback_interruption_is_idempotent(world, monkeypatch):
    target, install = _single(world)
    real = bi._apply

    def fail(p):
        real(p)
        raise OSError("install failure")

    monkeypatch.setattr(bi, "_apply", fail)
    assert _run_killed("rollback", install) == 9
    monkeypatch.undo()
    assert bi.recover(target)["action"] == "rolled-back"
    assert (target / "a.html").read_text() == "old"


@fork_only
@pytest.mark.parametrize("kind", ["dir", "zip"])
@pytest.mark.parametrize("absent", [False, True])
def test_preparation_phase_write_failure_raises_recoveryrequired(world, kind, absent):
    """Phase write failure during preparation abort raises RecoveryRequired, not OSError."""
    target, install = _single(world, kind)
    if absent:
        bi._remove(target)

    real_set_phase = bi._set_phase

    def fail_rollback(p, phase):
        if phase == "rolled-back":
            raise OSError("receipt write failed")
        real_set_phase(p, phase)

    bi._set_phase = fail_rollback
    try:
        # Trigger preparation failure by making prepare_gate fail
        def failing_gate():
            raise ValueError("canonical moved")

        with pytest.raises(bi.RecoveryRequired, match="rollback write failed"):
            install(failing_gate)
    finally:
        bi._set_phase = real_set_phase
    # Holder should remain with prepared phase
    holder = bi._holders_beside(target)[0]
    receipt = bi.read_journal(holder, target)
    assert receipt["phase"] == "prepared"
    # Previous output should remain intact
    if not absent:
        if kind == "dir":
            assert (target / "a.html").read_text() == "old"
        else:
            import zipfile
            with zipfile.ZipFile(target) as zf:
                assert zf.read("a.html").decode() == "old"
    # Explicit recovery should succeed
    result = bi.recover(target, canonical_root=world[1])
    assert result["action"] == "rolled-back"
    assert result["leftovers"] == []


@fork_only
@pytest.mark.parametrize("kind", ["dir", "zip"])
def test_preparation_abort_partial_deletion_raises_recoveryrequired(world, kind):
    """Partial recursive deletion during preparation abort raises RecoveryRequired with leftovers."""
    target, install = _single(world, kind)

    real_cleanup = bi._cleanup

    def partial_delete(p):
        # Simulate partial deletion of incoming, then fail
        holder = Path(p["holder"])
        incoming = holder / "incoming"
        if incoming.exists():
            # Delete one file from incoming then fail
            for f in incoming.rglob("*"):
                if f.is_file():
                    f.unlink()
                    break
        raise OSError("partial deletion failed")

    bi._cleanup = partial_delete
    try:
        # Trigger preparation failure by making prepare_gate fail
        def failing_gate():
            raise ValueError("canonical moved")

        with pytest.raises(bi.RecoveryRequired, match="cleanup incomplete"):
            install(failing_gate)
    finally:
        bi._cleanup = real_cleanup
    # Holder should remain
    holder = bi._holders_beside(target)[0]
    receipt = bi.read_journal(holder, target)
    # Journal should be rolled-back since _set_phase succeeded before _cleanup failed
    assert receipt["phase"] == "rolled-back"
    # Previous output should remain intact
    if kind == "dir":
        assert (target / "a.html").read_text() == "old"
    else:
        import zipfile
        with zipfile.ZipFile(target) as zf:
            assert zf.read("a.html").decode() == "old"
    # Explicit recovery should succeed and clean up leftovers
    result = bi.recover(target, canonical_root=world[1])
    assert result["action"] == "rolled-back"
    assert result["leftovers"] == []
