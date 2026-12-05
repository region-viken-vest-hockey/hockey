"""Round-three path invariance, object types, overlapping locks and cleanup."""

from __future__ import annotations

import json
import os
import shutil
import stat
import zipfile

import pytest

from tournament_scheduler.application.destinations import bundle_install as bi
from tournament_scheduler.application.destinations.bundle_inventory import check_owned_zip
from tests.test_bundle_destinations import make_bundle
from tests.test_bundle_recovery import _run_killed, fork_only


@pytest.mark.parametrize("operation", ["folder", "zip", "recover"])
@pytest.mark.parametrize("relative", ["season/new/out", "season", "."])
def test_canonical_overlap_refused_before_any_filesystem_write(tmp_path, operation, relative):
    canonical = tmp_path / "season"
    canonical.mkdir()
    (canonical / "precious").write_text("canonical")
    staged = make_bundle(tmp_path / "staged")
    before = sorted((str(p), p.read_bytes() if p.is_file() else None) for p in tmp_path.rglob("*"))
    target = tmp_path / relative
    with pytest.raises(ValueError, match="canonical"):
        if operation == "recover":
            bi.recover(target, canonical_root=canonical)
        else:
            bi.install_bundle(
                staged,
                output_dir=target if operation == "folder" else None,
                zip_path=target if operation == "zip" else None,
                canonical_root=canonical,
            )
    assert before == sorted((str(p), p.read_bytes() if p.is_file() else None) for p in tmp_path.rglob("*"))


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="needs mkfifo")
def test_root_fifo_fingerprint_and_recovery_fail_without_reading(tmp_path):
    target = tmp_path / "out"
    os.mkfifo(target)
    with pytest.raises(ValueError, match="unsupported object"):
        bi.fingerprint(target)
    # A prepared receipt with the expected identity of a FIFO cannot trick
    # recovery into reading it: the receipt kind/mode is refused first.
    holder = tmp_path / (".out.bundle-install-" + "a" * 32)
    holder.mkdir()
    (holder / "journal.json").write_text(
        json.dumps(
            {
                "transaction": "a" * 32,
                "target": str(target),
                "holder": str(holder),
                "phase": "prepared",
                "kind": "dir",
                "old_identity": None,
                "old_fp": None,
                "new_identity": bi._identity(target),
                "new_fp": "0" * 64,
            }
        )
    )
    with pytest.raises(bi.RecoveryRequired):
        bi.recover(target)
    assert stat.S_ISFIFO(target.lstat().st_mode)


@pytest.mark.parametrize("mode", [stat.S_IFLNK, stat.S_IFIFO, stat.S_IFCHR, stat.S_IFSOCK, stat.S_IFDIR])
def test_zip_special_member_metadata_is_not_owned(tmp_path, mode):
    bundle = make_bundle(tmp_path / "staged")
    target = tmp_path / "out.zip"
    with zipfile.ZipFile(target, "w") as archive:
        for path in bundle.iterdir():
            member = zipfile.ZipInfo(path.name)
            member.create_system = 3
            member.external_attr = ((mode if path.name == "a.html" else stat.S_IFREG) | 0o644) << 16
            archive.writestr(member, path.read_bytes())
    before = target.read_bytes()
    with pytest.raises(ValueError, match="unsupported ZIP member"):
        check_owned_zip(target)
    assert target.read_bytes() == before


@fork_only
def test_interruption_inside_rmtree_retains_outcome_receipt(tmp_path, monkeypatch):
    canonical = tmp_path / "season"
    canonical.mkdir()
    out = tmp_path / "out"
    bi.install_bundle(
        make_bundle(tmp_path / "old", "old", extra={"nested/b": "old"}),
        output_dir=out,
        zip_path=None,
        canonical_root=canonical,
    )
    real = shutil.rmtree

    def interrupted(path, *args, **kwargs):
        if path.name == "previous":
            (path / "a.html").unlink()
            os._exit(9)  # interruption INSIDE recursive cleanup, not before it
        return real(path, *args, **kwargs)

    monkeypatch.setattr(bi.shutil, "rmtree", interrupted)
    assert (
        _run_killed(
            "never",
            lambda: bi.install_bundle(
                make_bundle(tmp_path / "new", "new"), output_dir=out, zip_path=None, canonical_root=canonical
            ),
        )
        == 9
    )
    monkeypatch.undo()
    holder = next(tmp_path.glob(".out.bundle-install-*"))
    assert json.loads((holder / "journal.json").read_text())["phase"] == "committed"
    assert bi.recover(out)["action"] == "committed-cleaned"
    assert (out / "a.html").read_text() == "new" and not holder.exists()


@fork_only
@pytest.mark.parametrize("dual", [False, True])
def test_overlapping_installs_refuse_pending_single_destination(tmp_path, dual):
    canonical = tmp_path / "season"
    canonical.mkdir()
    out, archive = tmp_path / "out", tmp_path / "other" / "out.zip"
    assert (
        _run_killed(
            "journal",
            lambda: bi.install_bundle(
                make_bundle(tmp_path / "old", "old"), output_dir=out, zip_path=None, canonical_root=canonical
            ),
        )
        == 9
    )
    holder = next(tmp_path.glob(".out.bundle-install-*"))
    before = (holder / "journal.json").read_bytes()
    with pytest.raises(bi.RecoveryRequired, match="explicit recovery"):
        bi.install_bundle(
            make_bundle(tmp_path / "new", "new"),
            output_dir=out,
            zip_path=archive if dual else None,
            canonical_root=canonical,
        )
    assert not out.exists() and not archive.exists()
    assert (holder / "journal.json").read_bytes() == before
    bi.recover(out)
