"""Destination transaction: locks, no-replace, phase journal, kill/recovery, ownership, names."""

from __future__ import annotations

import hashlib
import json
import shutil
from pathlib import Path

import pytest

from tournament_scheduler.application.destinations import bundle_install as bi


def make_bundle(root: Path, text: str = "one", extra: dict[str, str] | None = None) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    contents = {"a.html": text, **(extra or {})}
    inventory = {}
    for name, body in contents.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(body)
        data = body.encode()
        inventory[name] = {"sha256": hashlib.sha256(data).hexdigest(), "size": len(data)}
    (root / "bundle_manifest.json").write_text(json.dumps({"owner": bi.OWNER, "files": inventory}))
    return root


def snapshot(out: Path, archive: Path):
    folder = {p.name: p.read_bytes() for p in out.iterdir()} if out.exists() else None
    return folder, archive.read_bytes() if archive.exists() else None


def holders(parent: Path):
    return list(parent.glob(".*bundle-install-*"))


@pytest.fixture
def world(tmp_path):
    canonical = tmp_path / "season"
    canonical.mkdir()
    out, archive = tmp_path / "share" / "out", tmp_path / "share" / "out.zip"
    bi.install_bundle(make_bundle(tmp_path / "s1", "old"), output_dir=out, zip_path=archive, canonical_root=canonical)
    return tmp_path, canonical, out, archive


def install_new(tmp_path, canonical, out, archive, **kw):
    return bi.install_bundle(
        make_bundle(tmp_path / "s2", "new"), output_dir=out, zip_path=archive, canonical_root=canonical, **kw
    )


@pytest.fixture
def hook(monkeypatch):
    def set_hook(step, action):
        real = bi._step
        monkeypatch.setattr(bi, "_step", lambda name: action() if name == step else real(name))

    return set_hook


# --- P1-R2-01: locks, revalidation, no-replace ----------------------------------


def test_concurrent_install_is_refused_by_destination_lock(world, hook):
    tmp_path, canonical, out, archive = world
    seen = []

    def second():
        with pytest.raises(ValueError, match="busy"):
            bi.install_bundle(
                make_bundle(tmp_path / "s3", "other"), output_dir=out, zip_path=archive, canonical_root=canonical
            )
        seen.append(True)

    hook("journal", second)
    install_new(tmp_path, canonical, out, archive)
    assert seen and (out / "a.html").read_text() == "new"
    assert len(list(out.parent.glob(".*bundle-lock"))) == 2  # persistent inodes, locks released


def test_abandoned_lock_inode_does_not_block_install(world):
    tmp_path, canonical, out, archive = world
    (out.parent / f".{out.name}.bundle-lock").write_text("999999999")
    install_new(tmp_path, canonical, out, archive)
    assert (out / "a.html").read_text() == "new"


def test_target_substituted_after_validation_is_never_replaced(world, hook):
    tmp_path, canonical, out, archive = world
    before_zip = archive.read_bytes()

    def swap():
        shutil.rmtree(out)
        out.mkdir()
        (out / "precious.txt").write_text("foreign")

    hook("journal", swap)
    with pytest.raises(ValueError, match="changed"):
        install_new(tmp_path, canonical, out, archive)
    assert (out / "precious.txt").read_text() == "foreign" and archive.read_bytes() == before_zip
    assert not holders(out.parent)


def test_initially_absent_target_that_appears_is_not_replaced(tmp_path, hook):
    canonical = tmp_path / "season"
    canonical.mkdir()
    out = tmp_path / "share" / "out"

    def appear():
        out.mkdir(parents=True, exist_ok=True)
        (out / "mine.txt").write_text("foreign")

    hook("journal", appear)
    with pytest.raises(ValueError, match="changed"):
        bi.install_bundle(make_bundle(tmp_path / "s", "new"), output_dir=out, zip_path=None, canonical_root=canonical)
    assert (out / "mine.txt").read_text() == "foreign" and not (out / "a.html").exists()


def test_symlinked_parent_swapped_in_is_refused(world, hook):
    tmp_path, canonical, out, archive = world
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    before = snapshot(out, archive)

    def swap_parent():
        moved = tmp_path / "share-moved"
        if moved.exists():
            return
        out.parent.rename(moved)
        (tmp_path / "share").symlink_to(moved, target_is_directory=True)

    hook("journal", swap_parent)
    with pytest.raises(ValueError, match="symlink"):
        install_new(tmp_path, canonical, out, archive)
    assert snapshot(tmp_path / "share-moved" / "out", tmp_path / "share-moved" / "out.zip") == before


def test_prepare_gate_refusal_leaves_everything_untouched(world):
    tmp_path, canonical, out, archive = world
    before = snapshot(out, archive)

    def gate():
        raise ValueError("canonical moved")

    with pytest.raises(ValueError, match="canonical moved"):
        install_new(tmp_path, canonical, out, archive, prepare_gate=gate)
    assert snapshot(out, archive) == before and not holders(out.parent)


# --- independent installs, rollback identity -------------------------------


def test_zip_install_failure_leaves_folder_new_and_zip_previous(world, monkeypatch):
    tmp_path, canonical, out, archive = world
    before = snapshot(out, archive)
    real = bi._apply

    def failing(p):
        if p["kind"] == "zip":
            raise OSError("zip install boom")
        return real(p)

    monkeypatch.setattr(bi, "_apply", failing)
    with pytest.raises(bi.RecoveryRequired, match="committed=.*out.*failed=.*zip"):
        install_new(tmp_path, canonical, out, archive)
    assert (out / "a.html").read_text() == "new"
    assert archive.read_bytes() == before[1] and not holders(out.parent)


def test_zip_staging_failure_happens_before_any_install(world, monkeypatch):
    tmp_path, canonical, out, archive = world
    before = snapshot(out, archive)
    monkeypatch.setattr(bi, "write_verified_zip", lambda *a: (_ for _ in ()).throw(ValueError("staging boom")))
    with pytest.raises(ValueError):
        install_new(tmp_path, canonical, out, archive)
    assert snapshot(out, archive) == before and not holders(out.parent)


def test_rollback_keeps_destination_and_backup_when_installed_output_was_replaced(world, monkeypatch):
    tmp_path, canonical, out, archive = world
    real = bi._apply

    def apply(p):
        real(p)
        if p["kind"] == "dir":
            out.rename(out.with_name("ours-moved"))
            out.mkdir()
            (out / "foreign.txt").write_text("not ours")
            raise OSError("folder boom")

    monkeypatch.setattr(bi, "_apply", apply)
    with pytest.raises(bi.RecoveryRequired):
        install_new(tmp_path, canonical, out, archive)
    assert (out / "foreign.txt").read_text() == "not ours", "unrecognised destination content is never deleted"
    kept = holders(out.parent)
    assert kept and any((h / "previous" / "a.html").read_text() == "old" for h in kept if (h / "previous").is_dir())


def test_initially_absent_foreign_substitution_requires_recovery(tmp_path, monkeypatch):
    canonical = tmp_path / "season"
    canonical.mkdir()
    out, archive = tmp_path / "out", tmp_path / "out.zip"
    real = bi._apply

    def swap_before_install(p):
        if p["kind"] == "dir":
            out.mkdir()
            (out / "foreign.txt").write_text("not ours")
        return real(p)

    monkeypatch.setattr(bi, "_apply", swap_before_install)
    with pytest.raises(bi.RecoveryRequired):
        bi.install_bundle(make_bundle(tmp_path / "staged"), output_dir=out, zip_path=archive, canonical_root=canonical)
    assert (out / "foreign.txt").read_text() == "not ours"
    assert holders(tmp_path) and not archive.exists()


def test_install_and_rollback_failure_keep_backups_and_block_new_runs(world, monkeypatch):
    tmp_path, canonical, out, archive = world
    real_replace = bi.rename_new
    real = bi._apply
    state = {"failed": False}

    def apply(p):
        real(p)
        if p["kind"] == "dir":
            state["failed"] = True
            raise OSError("install boom")

    def replace(src, dst):
        if state["failed"] and str(dst) == str(out):
            raise OSError("rollback boom")
        return real_replace(src, dst)

    monkeypatch.setattr(bi, "_apply", apply)
    monkeypatch.setattr(bi, "rename_new", replace)
    with pytest.raises(bi.RecoveryRequired):
        install_new(tmp_path, canonical, out, archive)
    monkeypatch.undo()
    kept = holders(out.parent)
    assert kept and all((h / "journal.json").exists() for h in kept)
    assert json.loads((kept[0] / "journal.json").read_text())["phase"] == "prepared"
    with pytest.raises(bi.RecoveryRequired, match="recovery"):
        install_new(tmp_path, canonical, out, archive)
    result = bi.recover(out)  # Each destination is explicitly recovered independently.
    bi.recover(archive)
    assert result["action"] == "rolled-back" and not holders(out.parent)
    assert (out / "a.html").read_bytes() == b"old"
    assert bi.recover(out)["action"] == "none"  # idempotent
    install_new(tmp_path, canonical, out, archive)
