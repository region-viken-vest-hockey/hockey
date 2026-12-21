"""Default Pages run id is derived from the export bundle (issue #1040)."""

from __future__ import annotations

import json

from tournament_scheduler.publication.export_lifecycle import derive_run_id


def _bundle(tmp_path, export_id):
    (tmp_path / "export_manifest.json").write_text(json.dumps({"export_id": export_id}), encoding="utf-8")
    return tmp_path


def test_run_id_follows_published_run_convention(tmp_path):
    assert derive_run_id(_bundle(tmp_path, "2026-12-20T2214")) == "run-2026-12-20T22-14"


def test_run_id_is_stable_for_identical_bundle(tmp_path):
    bundle = _bundle(tmp_path, "2026-12-20T2214")
    assert derive_run_id(bundle) == derive_run_id(bundle)


def test_missing_or_malformed_export_id_yields_none(tmp_path):
    assert derive_run_id(tmp_path) is None
    assert derive_run_id(_bundle(tmp_path, "not-an-id")) is None


def test_derived_id_replaces_already_published_legacy_run_id(tmp_path):
    """A run manifest still saying 'legacy' must not decide the Pages run id."""
    assert derive_run_id(_bundle(tmp_path, "2026-12-20T2214")) != "legacy"
