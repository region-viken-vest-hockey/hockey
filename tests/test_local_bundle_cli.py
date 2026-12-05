"""Production CLI on a frozen canonical fixture, without manifest injection."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

from tests.test_export_freshness import SEASON, _canonical_tree_bytes, _stale_after_refresh
from tournament_scheduler.cli.rvv_cli import main
from tournament_scheduler.pipeline.bundle_filenames import Locale, localized_names


def _fresh_season(tmp_path: Path, monkeypatch) -> list[str]:
    _stale_after_refresh(tmp_path, monkeypatch)
    common = [
        "season",
        "export",
        "--season",
        SEASON,
        "--root",
        str(tmp_path / "season"),
        "--work-dir",
        str(tmp_path / ".pipeline"),
    ]
    assert main([*common, "--export-dir", str(tmp_path / "ordinary"), "--flat"]) == 0
    return common[:-2]  # Bundle mode deliberately has no pipeline-work-dir option.


def _run(common: list[str], capsys, *extra: str) -> tuple[int, dict]:
    capsys.readouterr()
    rc = main([*common, *extra])
    return rc, json.loads(capsys.readouterr().out)


def test_stale_season_is_refused_and_writes_nothing(tmp_path, monkeypatch, capsys):
    _stale_after_refresh(tmp_path, monkeypatch)
    common = ["season", "export", "--season", SEASON, "--root", str(tmp_path / "season")]
    out = tmp_path / "bundle"
    rc, report = _run(common, capsys, "--bundle-dir", str(out))
    assert rc == 1 and report["status"] == "refused"
    assert any("stale_export" in r for r in report["reasons"])
    assert not out.exists() and report["artifacts_written"] == []


def assert_inventory(out: Path, archive: Path, report: dict):
    manifest = json.loads((out / "bundle_manifest.json").read_text())
    assert manifest["canonical_revision"] == manifest["approval_revision"] == report["canonical_revision"]
    assert manifest["approvals"]["approved"] < manifest["approvals"]["total"], "booking approval is not a sharing gate"
    review = manifest["privacy_review"]
    assert review["verdict"] == "ok" and review["policy"] == "rvv-public-bundle-privacy/v1"
    assert isinstance(review["acknowledged_findings"], int)
    assert "blocking_findings" not in review and "redactions" not in review
    expected = {p.relative_to(out).as_posix(): p.read_bytes() for p in out.rglob("*") if p.is_file()}
    assert set(expected) == {*manifest["files"], "bundle_manifest.json"}
    for name, info in manifest["files"].items():
        assert hashlib.sha256(expected[name]).hexdigest() == info["sha256"]
        assert len(expected[name]) == info["size"]
    with zipfile.ZipFile(archive) as zf:
        assert sorted(zf.namelist()) == sorted(expected)
        assert {n: zf.read(n) for n in zf.namelist()} == expected
    assert report["delivered_parity"]["status"] == "PASS"


def test_bundle_dir_and_zip_from_fresh_canonical_revision(tmp_path, monkeypatch, capsys):
    common = _fresh_season(tmp_path, monkeypatch)
    before = _canonical_tree_bytes(tmp_path / "season")
    out, archive = tmp_path / "share" / "bundle", tmp_path / "share" / "sesong.zip"
    rc, report = _run(common, capsys, "--bundle-dir", str(out), "--bundle-zip", str(archive))
    assert rc == 0, report.get("reasons", report)
    assert report["publication"] == {"performed": False, "authorized": False}
    assert _canonical_tree_bytes(tmp_path / "season") == before
    assert_inventory(out, archive, report)
    assert "review_packets" not in {p.name for p in out.iterdir()}
    assert not any(p.name.startswith("season_plan") for p in out.iterdir())
    rc, report = _run(common, capsys, "--bundle-dir", str(out), "--bundle-zip", str(archive))
    assert rc == 0, report
    assert not list(out.parent.glob(".*.bundle-install-*"))


@pytest.mark.parametrize("locale", list(Locale))
def test_locales(tmp_path, monkeypatch, capsys, locale):
    common = _fresh_season(tmp_path, monkeypatch)
    out = tmp_path / "b"
    rc, report = _run(common, capsys, "--bundle-dir", str(out), "--bundle-locale", locale.value)
    assert rc == 0, report.get("reasons", report)
    names = json.loads((out / "bundle_manifest.json").read_text())["renamed"]
    readme = (out / "README.md").read_text()
    assert names["season_plan.html"] == localized_names(locale)["season_plan.html"]
    for name in names.values():
        assert f"]({name})" in readme and (out / name).is_file()
    assert ("Opne" in readme) == (locale == Locale.NN_NO)


def test_production_cli_subprocess_without_git_or_network(tmp_path, monkeypatch):
    common = _fresh_season(tmp_path, monkeypatch)
    before = _canonical_tree_bytes(tmp_path / "season")
    # A subprocess sitecustomize disables network; empty PATH removes Git.
    hooks = tmp_path / "hooks"
    hooks.mkdir()
    (hooks / "sitecustomize.py").write_text(
        "import socket\n"
        "def blocked(*a, **k): raise AssertionError('network forbidden')\n"
        "socket.socket.connect = blocked\nsocket.create_connection = blocked\n"
    )
    env = {**os.environ, "PATH": "", "PYTHONPATH": os.pathsep.join([str(hooks), str(Path.cwd())])}
    out, archive = tmp_path / "out", tmp_path / "out.zip"
    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "tournament_scheduler.cli.rvv_cli",
            *common,
            "--bundle-dir",
            str(out),
            "--bundle-zip",
            str(archive),
        ],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    report = json.loads(proc.stdout)
    assert_inventory(out, archive, report)
    assert _canonical_tree_bytes(tmp_path / "season") == before
