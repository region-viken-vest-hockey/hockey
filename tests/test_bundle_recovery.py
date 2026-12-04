"""Durable phase and process-interruption recovery tests."""
from __future__ import annotations

# Imported pytest fixtures are intentionally requested by name below.
# ruff: noqa: F811

import json
import multiprocessing
import os
import shutil
import zipfile

import pytest

from tournament_scheduler.application.destinations import bundle_install as bi
from tests.test_bundle_destinations import (  # noqa: F401
    world, hook, install_new, make_bundle, holders, snapshot,
)

fork_only = pytest.mark.skipif(not hasattr(os, "fork"), reason="kill tests need fork")


def test_journal_phase_is_durable_before_backups_are_removed(world, hook):
    tmp_path, canonical, out, archive = world
    phases = []

    def check():
        for h in holders(out.parent):
            phases.append(json.loads((h / "journal.json").read_text())["phase"])
            assert (h / "previous").exists(), "backup must still exist when 'committed' is persisted"

    hook("phase-committed", check)
    install_new(tmp_path, canonical, out, archive)
    assert phases == ["committed", "committed"]


def test_incomplete_cleanup_is_reported_and_later_settled(world, monkeypatch):
    tmp_path, canonical, out, archive = world
    real = shutil.rmtree
    monkeypatch.setattr(bi.shutil, "rmtree", lambda p, *a, **k: (_ for _ in ()).throw(OSError("busy")))
    leftovers = install_new(tmp_path, canonical, out, archive)
    assert len(leftovers) == 2 and (out / "a.html").read_text() == "new"
    monkeypatch.setattr(bi.shutil, "rmtree", real)
    bi.install_bundle(make_bundle(tmp_path / "s3", "third"), output_dir=out, zip_path=archive, canonical_root=canonical)
    assert not holders(out.parent) and (out / "a.html").read_text() == "third"


# --- kill (process death) at each phase, then operator recovery ----------------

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
    proc.join(60)
    return proc.exitcode


@fork_only
@pytest.mark.parametrize("step,expect", [
    ("journal", "old"), ("backup", "old"), ("install", "old"), ("rollback", "old"),
    ("phase-committed", "new"), ("cleanup", "new"),
])
def test_killed_install_is_recoverable_to_an_unambiguous_state(world, step, expect):
    tmp_path, canonical, out, archive = world
    real = bi._apply

    def run():
        if step == "rollback":
            def apply(p):
                if p["kind"] == "zip":
                    raise OSError("force rollback")
                return real(p)
            bi._apply = apply
        install_new(tmp_path, canonical, out, archive)

    assert _run_killed(step, run) == 9
    result = bi.recover(out)
    assert result["action"] in {"rolled-back", "committed-cleaned"} and not result["leftovers"]
    assert not holders(out.parent)
    folder, zipped = snapshot(out, archive)
    assert folder["a.html"] == expect.encode()
    with zipfile.ZipFile(archive) as zf:
        assert zf.read("a.html") == expect.encode()
    assert bi.recover(out)["action"] == "none"
    install_new(tmp_path, canonical, out, archive)  # destinations are usable again


@pytest.mark.parametrize("corruption", ["missing", "json", "structure"])
def test_invalid_journal_never_discards_backups(world, corruption):
    tmp_path, canonical, out, archive = world
    assert _run_killed("backup", lambda: install_new(tmp_path, canonical, out, archive)) == 9
    retained = holders(out.parent)
    for holder in retained:
        path = holder / "journal.json"
        if corruption == "missing":
            path.unlink()
        else:
            path.write_text("not-json" if corruption == "json" else '{"phase":"unknown"}')
    with pytest.raises(bi.RecoveryRequired):
        bi.recover(out)
    assert all(holder.exists() for holder in retained)
    assert any((holder / "previous").exists() for holder in retained)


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
    assert (source / "new").read_text() == "ours"


def test_partial_commit_receipt_never_triggers_rollback(world, monkeypatch):
    tmp_path, canonical, out, archive = world
    write = bi._write_json
    committed = []

    def fail_second_receipt(path, journal):
        if journal["phase"] == "committed":
            committed.append(path)
            if len(committed) == 2:
                raise OSError("journal disk error")
        write(path, journal)

    monkeypatch.setattr(bi, "_write_json", fail_second_receipt)
    with pytest.raises(bi.RecoveryRequired, match="commit journal incomplete"):
        install_new(tmp_path, canonical, out, archive)
    assert (out / "a.html").read_text() == "new"
    assert all((h / "previous").exists() for h in holders(out.parent))
    monkeypatch.undo()
    assert bi.recover(out)["action"] == "committed-cleaned"
    assert (out / "a.html").read_text() == "new"


def test_recovery_reloads_receipt_after_acquiring_locks(world, monkeypatch):
    from contextlib import contextmanager

    tmp_path, canonical, out, archive = world
    assert _run_killed("install", lambda: install_new(tmp_path, canonical, out, archive)) == 9
    lock = bi._locks

    @contextmanager
    def installer_finished(targets):
        # The installer finishes between discovery and lock acquisition: its
        # prepared receipt is obsolete, both new outputs are now authoritative.
        journal = bi._combined_journal(holders(out.parent))
        bi._apply(journal["participants"][1])
        bi._set_phase(journal, "committed")
        bi._cleanup(journal)
        with lock(targets):
            yield

    monkeypatch.setattr(bi, "_locks", installer_finished)
    assert bi.recover(out)["action"] == "none"
    assert (out / "a.html").read_text() == "new"
    with zipfile.ZipFile(archive) as zf:
        assert zf.read("a.html") == b"new"


@fork_only
@pytest.mark.parametrize("step,committed", [
    ("journal", False), ("install", False), ("phase-committed", True), ("cleanup", True),
])
def test_initially_absent_destinations_recover_without_inventing_backups(tmp_path, step, committed):
    canonical = tmp_path / "season"
    canonical.mkdir()
    out, archive = tmp_path / "out", tmp_path / "out.zip"
    staged = make_bundle(tmp_path / "staged")
    assert _run_killed(step, lambda: bi.install_bundle(
        staged, output_dir=out, zip_path=archive, canonical_root=canonical)) == 9
    assert bi.recover(out)["leftovers"] == []
    assert out.exists() == archive.exists() == committed
    assert not holders(tmp_path)
    assert bi.recover(out)["action"] == "none"
