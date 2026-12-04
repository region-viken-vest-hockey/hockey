"""CLI refusal invariance and shared lifecycle compatibility."""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from tests.test_local_bundle_cli import _fresh_season, _run
from tests.test_export_freshness import SEASON, _canonical_tree_bytes
from tournament_scheduler.application.destinations import bundle_install as bi
from tournament_scheduler.application.canonical_season.store_facade import add_banned_date
from tournament_scheduler.cli.rvv_cli import main
from tournament_scheduler.pipeline import local_bundle
from tournament_scheduler.publication.export_lifecycle import read_export_manifest, find_export_manifests


def _outputs(folder, archive):
    return {p.relative_to(folder).as_posix(): p.read_bytes() for p in folder.rglob("*") if p.is_file()}, archive.read_bytes()


@pytest.mark.parametrize("failure", ["privacy", "parity", "destination", "staging-revision", "staging-readiness"])
def test_refusal_preserves_both_outputs_and_canonical_state(tmp_path, monkeypatch, capsys, failure):
    common = _fresh_season(tmp_path, monkeypatch)
    folder, archive = tmp_path / "out", tmp_path / "out.zip"
    assert _run(common, capsys, "--bundle-dir", str(folder), "--bundle-zip", str(archive))[0] == 0
    if failure == "destination":
        (folder / "foreign.txt").write_text("precious")
    before_outputs = _outputs(folder, archive)
    canonical = [_canonical_tree_bytes(tmp_path / "season")]
    if failure == "privacy":
        monkeypatch.setattr(local_bundle, "build_public_bundle", lambda *a, **k: SimpleNamespace(
            status="refused", summary="privacy refused", problems=["private fixture"]))
    if failure == "parity":
        monkeypatch.setattr(local_bundle, "verify_local_bundle", lambda *a, **k: {"status": "FAIL", "reasons": ["mutated"]})
    if failure.startswith("staging-"):
        real = bi.write_verified_zip

        def change(*a, **k):
            real(*a, **k)
            if failure == "staging-revision":
                add_banned_date(season=SEASON, date="2027-02-15", request_id="during-staging", root=tmp_path / "season")
            else:
                from tournament_scheduler.application.canonical_season_service import CanonicalSeasonService
                service = CanonicalSeasonService(root=tmp_path / "season")
                snapshot = service.load(SEASON)
                decisions = dict(snapshot.decisions)
                decisions["export_state"] = {"requires_fresh_export": True}
                service._commit(snapshot.with_decisions(decisions))
            canonical[0] = _canonical_tree_bytes(tmp_path / "season")
        monkeypatch.setattr(bi, "write_verified_zip", change)
    rc, report = _run(common, capsys, "--bundle-dir", str(folder), "--bundle-zip", str(archive))
    assert rc == 1 and report["status"] == "refused", report
    assert report["artifacts_written"] == []
    assert _outputs(folder, archive) == before_outputs
    assert _canonical_tree_bytes(tmp_path / "season") == canonical[0]
    assert not list(tmp_path.glob(".*.bundle-install-*"))


@pytest.mark.parametrize("options", [
    ["--presentation-only", "--bundle-dir", "unused"],
    ["--presentation-only", "--bundle-locale", "en-US"],
    ["--bundle-locale", "en-US"], ["--allow-finding", "anything"],
    ["--bundle-recover", "unused", "--bundle-dir", "unused"],
])
def test_conflicting_or_ineffective_options_refused_before_loading(tmp_path, capsys, options):
    assert main(["season", "export", "--season", SEASON, "--root", str(tmp_path / "absent"), *options]) == 2
    assert not (tmp_path / "absent").exists()


def test_invalid_locale_rejected_and_normalized_locale_accepted():
    from tournament_scheduler.cli.args import build_parser
    from tournament_scheduler.pipeline.bundle_filenames import parse_locale, Locale
    with pytest.raises(SystemExit) as exc:
        build_parser().parse_args(["season", "export", "--bundle-locale", "klingon"])
    assert exc.value.code == 2
    with pytest.raises(ValueError):
        parse_locale("klingon")
    assert parse_locale("nb_NO") == Locale.NB_NO


def test_repeated_ordinary_flat_drafts_preserve_published_evidence(tmp_path, monkeypatch, capsys):
    common = _fresh_season(tmp_path, monkeypatch)
    out = tmp_path / "ordinary"
    first = read_export_manifest(out)
    assert first["lifecycle_status"] == "draft"
    assert main([*common, "--export-dir", str(out), "--flat"]) == 0
    assert read_export_manifest(out)["lifecycle_status"] == "draft"
    # Discovery finds drafts, not publication candidates: consumers must filter on lifecycle_status.
    assert all(r["lifecycle_status"] == "draft" for r in find_export_manifests(out))
    manifest = out / "export_manifest.json"
    published = {**read_export_manifest(out), "lifecycle_status": "published", "published_at": "2027-01-01",
                 "publication": {"backend": "pages", "run_id": "existing"}}
    manifest.write_text(json.dumps(published))
    evidence = manifest.read_bytes()
    assert main([*common, "--export-dir", str(out), "--flat"]) == 0
    assert manifest.read_bytes() == evidence
    assert read_export_manifest(out)["publication"] == published["publication"]
