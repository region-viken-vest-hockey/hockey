"""Full-tree ownership, path policy and cross-platform member names."""
from __future__ import annotations

import hashlib
import json
import os
import zipfile

import pytest

from tournament_scheduler.application.destinations import bundle_install as bi
from tournament_scheduler.application.destinations.zip_destination import validate_member_names, write_verified_zip
from tests.test_bundle_destinations import make_bundle

# --- P1-R2-03: ownership covers the whole tree ----------------------------------

def test_empty_directory_is_replaceable_but_unrelated_trees_are_not(tmp_path):
    canonical = tmp_path / "season"
    canonical.mkdir()
    empty = tmp_path / "empty"
    empty.mkdir()
    bi.validate_destinations(empty, None, canonical)
    nested_empty = tmp_path / "nested"
    (nested_empty / "sub").mkdir(parents=True)
    with pytest.raises(ValueError, match="owned"):
        bi.validate_destinations(nested_empty, None, canonical)
    unrelated = tmp_path / "unrelated"
    unrelated.mkdir()
    (unrelated / "x.txt").write_text("mine")
    with pytest.raises(ValueError, match="owned"):
        bi.validate_destinations(unrelated, None, canonical)


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="needs mkfifo")
def test_special_file_in_an_otherwise_owned_bundle_is_refused(tmp_path):
    canonical = tmp_path / "season"
    canonical.mkdir()
    bundle = make_bundle(tmp_path / "b")
    os.mkfifo(bundle / "pipe")
    with pytest.raises(ValueError, match="owned"):
        bi.validate_destinations(bundle, None, canonical)


@pytest.mark.parametrize("manifest", [
    "[]", "{}", '{"owner": "rvv-local-bundle-v1"}', '{"owner": "rvv-local-bundle-v1", "files": []}',
    '{"owner": "rvv-local-bundle-v1", "files": {"a.html": "x"}}',
    '{"owner": "rvv-local-bundle-v1", "files": {"a.html": {"sha256": 1, "size": "x"}}}', "not json",
])
def test_malformed_manifest_means_not_owned(tmp_path, manifest):
    canonical = tmp_path / "season"
    canonical.mkdir()
    target = tmp_path / "t"
    target.mkdir()
    (target / "a.html").write_text("x")
    (target / "bundle_manifest.json").write_text(manifest)
    with pytest.raises(ValueError, match="owned"):
        bi.validate_destinations(target, None, canonical)


def test_unexpected_nested_content_or_tampering_means_not_owned(tmp_path):
    canonical = tmp_path / "season"
    canonical.mkdir()
    extra = make_bundle(tmp_path / "extra")
    (extra / "sub").mkdir()
    (extra / "sub" / "stray.txt").write_text("stray")
    emptydir = make_bundle(tmp_path / "emptydir")
    (emptydir / "hollow").mkdir()
    tampered = make_bundle(tmp_path / "tampered")
    (tampered / "a.html").write_text("edited")
    for target in (extra, emptydir, tampered):
        with pytest.raises(ValueError, match="owned"):
            bi.validate_destinations(target, None, canonical)
    nested = make_bundle(tmp_path / "nested_ok", extra={"deep/er/b.csv": "1"})
    bi.validate_destinations(nested, None, canonical)


def test_unrelated_zip_and_foreign_manifest_names_are_never_replaced(tmp_path):
    canonical = tmp_path / "season"
    canonical.mkdir()
    unrelated = tmp_path / "file.zip"
    unrelated.write_bytes(b"precious")
    with pytest.raises(ValueError, match="owned"):
        bi.validate_destinations(None, unrelated, canonical)
    foreign = tmp_path / "foreign"
    foreign.mkdir()
    (foreign / "bundle_manifest.json").write_text("{}")
    (foreign / "keep.txt").write_text("mine")
    with pytest.raises(ValueError, match="owned"):
        bi.validate_destinations(foreign, None, canonical)
    assert unrelated.read_bytes() == b"precious" and (foreign / "keep.txt").read_text() == "mine"


def test_destinations_cannot_target_canonical_state_or_overlap(tmp_path):
    canonical = tmp_path / "season"
    canonical.mkdir()
    with pytest.raises(ValueError, match="canonical"):
        bi.validate_destinations(None, canonical / "x.zip", canonical)
    with pytest.raises(ValueError, match="canonical"):
        bi.validate_destinations(tmp_path, None, canonical)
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


# --- P2-R2-02: one naming policy for ZIP and folder ------------------------------

@pytest.mark.parametrize("names", [
    ["/abs.html"], ["../x"], ["a/../../x"], ["a\\b"], ["C:/x"], ["CON.txt"], ["a."], ["dup", "dup"],
    ["Readme.md", "README.md"], ["a//b"], ["a\x01b"], ["a\x00b"], ["a\x7fb"], ["a<b"], ["a|b"], ["a?b"], ['a"b'],
    ["a", "a/b.csv"], ["Dir/x", "dir"],
])
def test_member_validation(names):
    with pytest.raises(ValueError):
        validate_member_names(names)


def test_folder_delivery_applies_the_same_names(tmp_path):
    canonical = tmp_path / "season"
    canonical.mkdir()
    staged = tmp_path / "bad"
    staged.mkdir()
    (staged / "a?.html").write_text("x")
    data = b"x"
    (staged / "bundle_manifest.json").write_text(json.dumps({
        "owner": bi.OWNER, "files": {"a?.html": {"sha256": hashlib.sha256(data).hexdigest(), "size": 1}}}))
    with pytest.raises(ValueError, match="unsafe"):
        bi.install_bundle(staged, output_dir=tmp_path / "out", zip_path=None, canonical_root=canonical)
    assert not (tmp_path / "out").exists()


def test_zip_writer_roundtrip_and_refusal(tmp_path):
    target = tmp_path / "x.zip"
    write_verified_zip({"a.html": b"1", "d/b.csv": b"2"}, target)
    with zipfile.ZipFile(target) as zf:
        assert sorted(zf.namelist()) == ["a.html", "d/b.csv"]
    with pytest.raises(ValueError):
        write_verified_zip({"../x": b"1"}, tmp_path / "bad.zip")
    assert not (tmp_path / "bad.zip").exists()
