"""``season export --bundle-dir/--bundle-zip`` on a frozen promoted canonical season (issue #985)."""

from __future__ import annotations

import json
import zipfile
from pathlib import Path

import pytest

from tests.test_export_freshness import SEASON, _canonical_tree_bytes, _stale_after_refresh
from tournament_scheduler.cli.rvv_cli import main
from tournament_scheduler.publication.export_lifecycle import write_draft_manifest


def _with_manifest(monkeypatch) -> None:
    """The minimal promoted fixture predates canonical manifest metadata; add the revision-bound one."""
    import tournament_scheduler.cli.season_export_bundle as cli

    real = cli.render_canonical_season_export

    def render(args):
        result = real(args)
        write_draft_manifest(
            result["export_dir"], export_id="bundle-test", generated_at="2026-10-16T00:00:00+00:00",
            export_fingerprint=result["export_fingerprint"], source_run_id=None,
            canonical_season=SEASON, canonical_revision=result["canonical_revision"],
        )
        return result

    monkeypatch.setattr(cli, "render_canonical_season_export", render)


def _fresh_season(tmp_path: Path, monkeypatch) -> list[str]:
    _stale_after_refresh(tmp_path, monkeypatch)
    common = ["season", "export", "--season", SEASON, "--root", str(tmp_path / "season"),
              "--work-dir", str(tmp_path / ".pipeline")]
    assert main([*common, "--export-dir", str(tmp_path / "ordinary"), "--flat"]) == 0
    return common


def _run(common: list[str], capsys, *extra: str) -> tuple[int, dict]:
    capsys.readouterr()
    rc = main([*common, *extra])
    return rc, json.loads(capsys.readouterr().out)


def test_stale_season_is_refused_and_writes_nothing(tmp_path, monkeypatch, capsys):
    _stale_after_refresh(tmp_path, monkeypatch)
    common = ["season", "export", "--season", SEASON, "--root", str(tmp_path / "season"),
              "--work-dir", str(tmp_path / ".pipeline")]
    out = tmp_path / "bundle"
    rc, report = _run(common, capsys, "--bundle-dir", str(out))
    assert rc == 1 and report["status"] == "refused"
    assert any("stale_export" in r for r in report["reasons"])
    assert not out.exists()


def test_bundle_dir_and_zip_from_fresh_canonical_revision(tmp_path, monkeypatch, capsys):
    common = _fresh_season(tmp_path, monkeypatch)
    _with_manifest(monkeypatch)
    before = _canonical_tree_bytes(tmp_path / "season")
    out, zip_path = tmp_path / "share" / "bundle", tmp_path / "share" / "sesong.zip"

    rc, report = _run(common, capsys, "--bundle-dir", str(out), "--bundle-zip", str(zip_path))
    assert rc == 0, report
    assert report["status"] == "ok" and report["publication"] == {"performed": False, "authorized": False}
    assert _canonical_tree_bytes(tmp_path / "season") == before, "local bundle must not mutate canonical state"

    manifest = json.loads((out / "bundle_manifest.json").read_text(encoding="utf-8"))
    assert manifest["canonical_revision"] == report["canonical_revision"]
    assert manifest["publication"] == {"performed": False}
    # Norwegian names, stable relative links, public allowlist only.
    names = sorted(p.name for p in out.iterdir())
    assert "sesjonplan.html" in names and "sesjonplan.xlsx" in names and "sesjonplan.csv" in names
    assert not any(n.startswith("season_plan") for n in names)
    assert "review_packets" not in names and "evidence_bundle.json" not in names
    html = (out / "sesjonplan.html").read_text(encoding="utf-8")
    assert 'href="sesjonplan_report.html"' in html or 'href="rapport.html"' in html
    # ZIP carries the same bytes as the directory plus a README.
    with zipfile.ZipFile(zip_path) as zf:
        zipped = {n: zf.read(n) for n in zf.namelist()}
    for name in manifest["files"]:
        assert zipped[name] == (out / name).read_bytes()
    assert "README.md" in zipped

    # Re-running replaces the previous bundle atomically; leftovers are not accumulated.
    rc, _ = _run(common, capsys, "--bundle-dir", str(out))
    assert rc == 0
    assert not [p for p in out.parent.iterdir() if p.name.startswith(".bundle.new-")]


def test_foreign_non_empty_directory_is_never_overwritten(tmp_path, monkeypatch, capsys):
    common = _fresh_season(tmp_path, monkeypatch)
    _with_manifest(monkeypatch)
    target = tmp_path / "mine"
    target.mkdir()
    (target / "keep.txt").write_text("precious")
    rc, report = _run(common, capsys, "--bundle-dir", str(target))
    assert rc == 1 and report["status"] == "refused"
    assert (target / "keep.txt").read_text() == "precious"


def test_missing_manifest_means_parity_cannot_pass_and_nothing_is_delivered(tmp_path, monkeypatch, capsys):
    common = _fresh_season(tmp_path, monkeypatch)  # no manifest writer: parity cannot bind the revision
    out = tmp_path / "bundle"
    rc, report = _run(common, capsys, "--bundle-dir", str(out))
    assert rc == 1 and report["status"] == "refused"
    assert not out.exists()


@pytest.mark.parametrize("locale,html", [("nn-NO", "sesjonsplan.html"), ("en-US", "season_plan.html")])
def test_locales(tmp_path, monkeypatch, capsys, locale, html):
    common = _fresh_season(tmp_path, monkeypatch)
    _with_manifest(monkeypatch)
    rc, _ = _run(common, capsys, "--bundle-dir", str(tmp_path / "b"), "--bundle-locale", locale)
    assert rc == 0 and (tmp_path / "b" / html).is_file()
