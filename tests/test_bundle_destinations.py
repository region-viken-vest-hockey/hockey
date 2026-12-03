"""Destination safety: two-output transaction, ownership, aliases, ZIP names."""
from __future__ import annotations

import hashlib
import json
import os
import zipfile
from pathlib import Path

import pytest

from tournament_scheduler.application.destinations import bundle_install as bi
from tournament_scheduler.application.destinations.zip_destination import validate_member_names, write_verified_zip


def make_bundle(root: Path, text: str = "one") -> Path:
    root.mkdir(parents=True, exist_ok=True)
    (root / "a.html").write_text(text)
    data = (root / "a.html").read_bytes()
    (root / "bundle_manifest.json").write_text(json.dumps({
        "owner": bi.OWNER,
        "files": {"a.html": {"sha256": hashlib.sha256(data).hexdigest(), "size": len(data)}},
    }))
    return root


def snapshot(out: Path, archive: Path):
    return ({p.name: p.read_bytes() for p in out.iterdir()} if out.exists() else None,
            archive.read_bytes() if archive.exists() else None)


@pytest.fixture
def world(tmp_path):
    canonical = tmp_path / "season"
    canonical.mkdir()
    out, archive = tmp_path / "share" / "out", tmp_path / "share" / "out.zip"
    bi.install_bundle(make_bundle(tmp_path / "s1", "old"), output_dir=out, zip_path=archive, canonical_root=canonical)
    return tmp_path, canonical, out, archive


def install_new(tmp_path, canonical, out, archive):
    bi.install_bundle(make_bundle(tmp_path / "s2", "new"), output_dir=out, zip_path=archive, canonical_root=canonical)


def test_zip_install_failure_leaves_both_previous_outputs_intact(world, monkeypatch):
    tmp_path, canonical, out, archive = world
    before = snapshot(out, archive)
    real = os.replace

    def failing(src, dst):
        if str(dst) == str(archive) and "incoming" in str(src):
            raise OSError("zip install boom")
        return real(src, dst)

    monkeypatch.setattr(bi.os, "replace", failing)
    with pytest.raises(OSError, match="zip install boom"):
        install_new(tmp_path, canonical, out, archive)
    assert snapshot(out, archive) == before
    assert not list(out.parent.glob(".*bundle-install-*"))


def test_zip_staging_failure_happens_before_any_install(world, monkeypatch):
    tmp_path, canonical, out, archive = world
    before = snapshot(out, archive)
    monkeypatch.setattr(bi, "write_verified_zip", lambda *a: (_ for _ in ()).throw(ValueError("staging boom")))
    with pytest.raises(ValueError):
        install_new(tmp_path, canonical, out, archive)
    assert snapshot(out, archive) == before


def test_install_and_rollback_failure_keep_backups_and_block_new_runs(world, monkeypatch):
    tmp_path, canonical, out, archive = world
    real = os.replace
    state = {"installing": False}

    def failing(src, dst):
        s, d = str(src), str(dst)
        if d == str(archive) and "incoming" in s:
            state["installing"] = True
            raise OSError("install boom")
        if state["installing"] and d == str(out) and s.endswith("old"):
            raise OSError("rollback boom")
        return real(src, dst)

    monkeypatch.setattr(bi.os, "replace", failing)
    with pytest.raises(bi.RecoveryRequired):
        install_new(tmp_path, canonical, out, archive)
    holders = list(out.parent.glob(".*bundle-install-*"))
    assert holders and any((h / "old").exists() for h in holders), "backups are never deleted"
    assert all((h / "recovery.json").exists() for h in holders)
    monkeypatch.setattr(bi.os, "replace", real)
    with pytest.raises(bi.RecoveryRequired):
        install_new(tmp_path, canonical, out, archive)


def test_destinations_cannot_target_canonical_state_or_overlap(tmp_path):
    canonical = tmp_path / "season"
    canonical.mkdir()
    with pytest.raises(ValueError, match="canonical"):
        bi.validate_destinations(None, canonical / "x.zip", canonical)
    with pytest.raises(ValueError, match="canonical"):
        bi.validate_destinations(tmp_path, None, canonical)  # parent contains canonical storage
    with pytest.raises(ValueError, match="overlap"):
        bi.validate_destinations(tmp_path / "a", tmp_path / "a" / "b.zip", canonical)
    with pytest.raises(ValueError, match="overlap"):
        bi.validate_destinations(tmp_path / "a", tmp_path / "a", canonical)


def test_symlink_aliases_are_refused(tmp_path):
    canonical = tmp_path / "season"
    canonical.mkdir()
    real = tmp_path / "real"
    real.mkdir()
    (tmp_path / "alias").symlink_to(real, target_is_directory=True)
    with pytest.raises(ValueError, match="symlink"):
        bi.validate_destinations(tmp_path / "alias" / "out", None, canonical)
    (tmp_path / "link.zip").symlink_to(canonical / "x")
    with pytest.raises(ValueError, match="symlink"):
        bi.validate_destinations(None, tmp_path / "link.zip", canonical)


def test_unrelated_and_foreign_manifest_targets_are_never_replaced(tmp_path):
    canonical = tmp_path / "season"
    canonical.mkdir()
    unrelated = tmp_path / "file.zip"
    unrelated.write_bytes(b"precious")
    with pytest.raises(ValueError, match="owned"):
        bi.validate_destinations(None, unrelated, canonical)
    foreign = tmp_path / "foreign"
    foreign.mkdir()
    (foreign / "bundle_manifest.json").write_text("{}")  # merely a file of that name
    (foreign / "keep.txt").write_text("mine")
    with pytest.raises(ValueError, match="owned"):
        bi.validate_destinations(foreign, None, canonical)
    tampered = make_bundle(tmp_path / "tampered")
    (tampered / "a.html").write_text("edited after install")
    with pytest.raises(ValueError, match="owned"):
        bi.validate_destinations(tampered, None, canonical)
    assert unrelated.read_bytes() == b"precious" and (foreign / "keep.txt").read_text() == "mine"


@pytest.mark.parametrize("names", [
    ["/abs.html"], ["../x"], ["a/../../x"], ["a\\b"], ["C:/x"], ["CON.txt"], ["a."], ["dup", "dup"],
    ["Readme.md", "README.md"], ["a//b"],
])
def test_zip_member_validation(names):
    with pytest.raises(ValueError):
        validate_member_names(names)


def test_zip_writer_roundtrip_and_no_nonatomic_mode(tmp_path):
    target = tmp_path / "x.zip"
    write_verified_zip({"a.html": b"1", "d/b.csv": b"2"}, target)
    with zipfile.ZipFile(target) as zf:
        assert sorted(zf.namelist()) == ["a.html", "d/b.csv"]
    with pytest.raises(ValueError):
        write_verified_zip({"../x": b"1"}, tmp_path / "bad.zip")
