"""Offline tests for the read-only season export comparer and its CLI."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from copy import deepcopy
from typing import Any
from pathlib import Path

import pytest
from openpyxl import Workbook

from tests.test_publication_evidence import _tournament, _tp
from tournament_scheduler.publication.export_diff import (
    ExportDiffError,
    build_export_diff,
    fail_on_triggered,
    render_json,
    render_table,
)
from tournament_scheduler.publication.export_diff.artifacts import flatten_json

SEASON = "2026-2027"


def _projection(*tournaments: dict) -> dict:
    return _tp({"tournaments": list(tournaments)})


def _workbook(path: Path, cells: dict[str, str], stamp: str) -> None:
    wb = Workbook()
    ws: Any = wb.create_sheet("Plan")
    wb.remove(wb.worksheets[0])
    for ref, value in cells.items():
        ws[ref] = value
    meta: Any = wb.create_sheet("Eksportmetadata")
    meta["A1"] = "Generert"
    meta["B1"] = stamp
    path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(path)


def _export(
    root: Path,
    export_id: str,
    *,
    revision: str = "rev-1",
    projection: dict | None = None,
    stamp: str = "t0",
    status: str = "draft",
    cell: str = "Frisk Asker",
    age: str = "3 days ago",
    reconciliation: dict | None = None,
    extras: tuple[str, ...] = (),
    season: str = SEASON,
    pages_run_id: str | None = None,
    pages_bundle_fingerprint: str | None = None,
) -> Path:
    directory = root / export_id
    directory.mkdir(parents=True)
    _workbook(directory / "season_plan.xlsx", {"A1": cell, "B2": "13:00"}, stamp)
    (directory / "season_plan.csv").write_text("id,host\nt1,Asker\n", encoding="utf-8")
    (directory / "season_plan.ics").write_text(
        f"BEGIN:VEVENT\nUID:t1\nDTSTAMP:{stamp}\nSUMMARY:Asker\nEND:VEVENT\n", encoding="utf-8"
    )
    (directory / "season_plan.html").write_text(
        f"<html><style>x{{}}</style><script>var s='{stamp}'</script><p>Asker</p><p>Oppdatert {age}</p></html>",
        encoding="utf-8",
    )
    (directory / "booking_reconciliation.json").write_text(
        json.dumps(
            reconciliation
            or {"counts": {"associated": 1}, "tournaments": [{"tournament_id": "t1", "classification": "associated"}]}
        ),
        encoding="utf-8",
    )
    for name in extras:
        (directory / name).write_text("{}", encoding="utf-8")
    manifest: dict[str, Any] = {
        "export_id": export_id,
        "generated_at": f"{stamp}",
        "canonical_season": season,
        "canonical_revision": revision,
        "lifecycle_status": status,
        "export_fingerprint": f"fp-{stamp}",
        "schedule_projection": projection,
    }
    if pages_run_id is not None:
        manifest["pages_run_id"] = pages_run_id
    if pages_bundle_fingerprint is not None:
        manifest["pages_bundle_fingerprint"] = pages_bundle_fingerprint
    (directory / "export_manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    return directory


def _diff(root: Path, source: str, target: str, **kwargs) -> dict:
    return build_export_diff(
        season=SEASON,
        from_ref=source,
        to_ref=target,
        export_root=root,
        **kwargs,
    )


def _by_path(report: dict) -> dict:
    return {entry["path"]: entry for entry in report["artifacts"]}


# ---------------------------------------------------------------------------
# Core comparison tests
# ---------------------------------------------------------------------------


def test_same_revision_exports_differ_only_in_metadata(tmp_path: Path) -> None:
    projection = _projection(_tournament("t1", "2026-10-10", "13:00", "Hall", "Asker"))
    _export(tmp_path, "a", projection=projection, stamp="t0")
    _export(tmp_path, "b", projection=projection, stamp="t1", age="9 days ago")

    report = _diff(tmp_path, "a", "b")
    artifacts = _by_path(report)

    assert report["tournament_data"]["status"] == "unchanged"
    for name in ("season_plan.xlsx", "season_plan.csv", "season_plan.ics", "season_plan.html"):
        assert artifacts[name]["status"] == "identical", name
    assert artifacts["season_plan.xlsx"]["metadata_differs"] is True
    assert artifacts["export_manifest.json"]["classification"] == "metadata_lifecycle"
    assert report["summary"]["changed_by_class"] == {"metadata_lifecycle": 1}
    assert report["booking_evidence"] == []
    assert not fail_on_triggered(report, "tournament-data")


def test_moved_tournament_is_reported_with_before_after(tmp_path: Path) -> None:
    before = _projection(_tournament("t1", "2026-10-10", "13:00", "Hall", "Asker"))
    after = _projection(_tournament("t1", "2026-10-17", "13:00", "Hall", "Asker"))
    _export(tmp_path, "a", projection=before)
    _export(tmp_path, "b", revision="rev-2", projection=after, cell="Holmen")

    report = _diff(tmp_path, "a", "b")

    assert report["tournament_data"]["status"] == "changed"
    change = report["tournament_data"]["delta"]["field_changes"][0]
    assert change["tournament_id"] == "t1"
    assert change["fields"]["date"] == {"before": "2026-10-10", "after": "2026-10-17"}
    artifact = _by_path(report)["season_plan.xlsx"]
    assert artifact["classification"] == "tournament_data"
    assert artifact["summary"]["samples"][0] == {"at": "Plan!R1C1", "before": "Frisk Asker", "after": "Holmen"}
    assert fail_on_triggered(report, "tournament-data")
    assert "t1 date" in render_table(report)


def test_changed_roster_is_tournament_data(tmp_path: Path) -> None:
    old = _tournament("t1", "2026-10-10", "13:00", "Hall", "Asker")
    new = deepcopy(old)
    new["teams"] = [*new["teams"], {"club": "Extra", "label": "E1", "age_group": "U10"}]
    _export(tmp_path, "a", projection=_projection(old))
    _export(tmp_path, "b", revision="rev-2", projection=_projection(new))

    delta = _diff(tmp_path, "a", "b")["tournament_data"]
    assert delta["status"] == "changed"
    assert "participants" in delta["delta"]["field_changes"][0]["fields"]


def test_presentation_only_change_has_zero_tournament_data_and_lists_booking_transitions(tmp_path: Path) -> None:
    projection = _projection(_tournament("t1", "2026-10-10", "13:00", "Hall", "Asker"))
    _export(tmp_path, "a", projection=projection, status="published")
    _export(
        tmp_path,
        "b",
        projection=projection,
        cell="Restyled",
        reconciliation={
            "counts": {"associated": 0, "unmatched": 1},
            "tournaments": [{"tournament_id": "t1", "classification": "unmatched"}],
        },
    )

    report = _diff(tmp_path, "a", "b")

    assert report["tournament_data"]["status"] == "unchanged"
    assert _by_path(report)["season_plan.xlsx"]["classification"] == "presentation"
    booking = report["booking_evidence"][0]
    assert booking["status_transitions"] == [{"tournament_id": "t1", "before": "associated", "after": "unmatched"}]
    assert booking["count_changes"]["unmatched"] == {"before": None, "after": 1}
    assert fail_on_triggered(report, "booking-evidence")
    assert not fail_on_triggered(report, "tournament-data")
    assert not fail_on_triggered(report, None)


def test_added_and_removed_artifacts_are_flagged_expected_or_not(tmp_path: Path) -> None:
    projection = _projection(_tournament("t1", "2026-10-10", "13:00", "Hall", "Asker"))
    _export(tmp_path, "a", projection=projection)
    _export(tmp_path, "b", projection=projection, extras=("semantic_audit.json", "surprise.json"))

    report = _diff(tmp_path, "a", "b")
    artifacts = _by_path(report)

    assert artifacts["semantic_audit.json"] == {
        "path": "semantic_audit.json",
        "status": "added",
        "classification": "added_removed",
        "expected": True,
    }
    assert artifacts["surprise.json"]["expected"] is False
    assert report["summary"]["added"] == 2
    assert report["summary"]["unexpected_presence_changes"] == 1
    assert fail_on_triggered(report, "unexpected-artifacts")


def test_missing_projection_with_different_revisions_is_not_silently_unchanged(tmp_path: Path) -> None:
    _export(tmp_path, "a", projection=None)
    _export(tmp_path, "b", revision="rev-2", projection=None)

    report = _diff(tmp_path, "a", "b")

    assert report["tournament_data"]["status"] == "not_determinable"
    assert fail_on_triggered(report, "tournament-data")


def test_incomplete_projection_schema_fails_closed(tmp_path: Path) -> None:
    legacy = {"t1": {"id": "t1", "date": "2026-10-10"}}
    _export(tmp_path, "a", projection=legacy)
    _export(tmp_path, "b", projection=legacy)

    assert _diff(tmp_path, "a", "b")["tournament_data"]["status"] == "not_determinable"


def test_refuses_to_compare_different_seasons(tmp_path: Path) -> None:
    _export(tmp_path, "a")
    _export(tmp_path, "b", season="2025-2026")

    with pytest.raises(ExportDiffError, match="refusing to compare seasons"):
        _diff(tmp_path, "a", "b")


def test_json_output_is_byte_stable_and_read_only(tmp_path: Path) -> None:
    projection = _projection(_tournament("t1", "2026-10-10", "13:00", "Hall", "Asker"))
    _export(tmp_path, "a", projection=projection)
    _export(tmp_path, "b", projection=projection, cell="Other")
    snapshot = sorted((p.relative_to(tmp_path), p.read_bytes()) for p in tmp_path.rglob("*") if p.is_file())

    first = render_json(_diff(tmp_path, "a", "b"))
    second = render_json(_diff(tmp_path, "a", "b"))

    assert first == second
    assert json.loads(first)["schema_version"] == 3
    assert snapshot == sorted((p.relative_to(tmp_path), p.read_bytes()) for p in tmp_path.rglob("*") if p.is_file())


# ---------------------------------------------------------------------------
# published alias — Pages-pointer-based selection
# ---------------------------------------------------------------------------


def _pointer(run_id: str, bundle_fp: str) -> dict:
    return {"run_id": run_id, "bundle_fingerprint": bundle_fp}


def test_published_alias_selects_by_pages_pointer(tmp_path: Path) -> None:
    """With two published exports for the same revision, the pointer selects the right one."""
    projection = _projection(_tournament("t1", "2026-10-10", "13:00", "Hall", "Asker"))
    _export(
        tmp_path,
        "pub-old",
        revision="rev-p",
        projection=projection,
        status="published",
        stamp="2026-11-01",
        pages_run_id="run-1",
        pages_bundle_fingerprint="fp-run-1",
    )
    _export(
        tmp_path,
        "pub-new",
        revision="rev-p",
        projection=projection,
        status="published",
        stamp="2026-12-01",
        pages_run_id="run-2",
        pages_bundle_fingerprint="fp-run-2",
    )
    _export(tmp_path, "draft", revision="rev-p", projection=projection, stamp="2026-12-14")

    # Pointer targets the first publication (run-1)
    report = _diff(
        tmp_path,
        "published",
        "draft",
        pages_season_pointer=lambda: _pointer("run-1", "fp-run-1"),
    )
    assert report["from"]["export_id"] == "pub-old"
    assert report["tournament_data"]["status"] == "unchanged"

    # Pointer targets the second publication (run-2)
    report2 = _diff(
        tmp_path,
        "published",
        "draft",
        pages_season_pointer=lambda: _pointer("run-2", "fp-run-2"),
    )
    assert report2["from"]["export_id"] == "pub-new"


def test_published_alias_selects_after_rollback(tmp_path: Path) -> None:
    """After a Pages rollback the pointer targets the older export, not the newest published."""
    projection = _projection(_tournament("t1", "2026-10-10", "13:00", "Hall", "Asker"))
    # Older export: published first (run-1)
    _export(
        tmp_path,
        "pub-v1",
        revision="rev-1",
        projection=projection,
        status="published",
        stamp="2026-10-01",
        pages_run_id="run-1",
        pages_bundle_fingerprint="fp-run-1",
    )
    # Newer export: published second (run-2), but then rolled back
    _export(
        tmp_path,
        "pub-v2",
        revision="rev-2",
        projection=projection,
        status="published",
        stamp="2026-11-01",
        pages_run_id="run-2",
        pages_bundle_fingerprint="fp-run-2",
    )

    # After rollback the pointer points back to run-1
    report = _diff(
        tmp_path,
        "published",
        "pub-v2",
        pages_season_pointer=lambda: _pointer("run-1", "fp-run-1"),
    )
    assert report["from"]["export_id"] == "pub-v1"
    assert report["to"]["export_id"] == "pub-v2"


def test_published_alias_activity_only_update_unchanged(tmp_path: Path) -> None:
    """An activity-only deploy does not move the season pointer; published still resolves."""
    projection = _projection(_tournament("t1", "2026-10-10", "13:00", "Hall", "Asker"))
    _export(
        tmp_path,
        "pub-season",
        revision="rev-s",
        projection=projection,
        status="published",
        stamp="2026-10-01",
        pages_run_id="run-season",
        pages_bundle_fingerprint="fp-season",
    )
    # Activity export is a draft; it has no pages_run_id/bundle_fingerprint for the season
    _export(tmp_path, "activity", revision="rev-s", projection=projection, stamp="2026-12-14")

    report = _diff(
        tmp_path,
        "published",
        "activity",
        pages_season_pointer=lambda: _pointer("run-season", "fp-season"),
    )
    assert report["from"]["export_id"] == "pub-season"
    # Tournament data unchanged (same revision, same projection)
    assert report["tournament_data"]["status"] == "unchanged"


def test_published_alias_no_pointer_refused(tmp_path: Path) -> None:
    """Without a pages_season_pointer callback, 'published' is refused."""
    _export(tmp_path, "a", status="published")
    with pytest.raises(ExportDiffError, match="no Pages season pointer available"):
        _diff(tmp_path, "published", "a")


def test_published_alias_pointer_returns_none_refused(tmp_path: Path) -> None:
    """When the pointer callback returns None, 'published' is refused."""
    _export(tmp_path, "a", status="published")
    with pytest.raises(ExportDiffError, match="Pages season pointer returned nothing"):
        _diff(tmp_path, "published", "a", pages_season_pointer=lambda: None)


def test_published_alias_pointer_missing_fields_refused(tmp_path: Path) -> None:
    """Pointer with missing run_id or bundle_fingerprint is refused."""
    _export(tmp_path, "a", status="published")
    with pytest.raises(ExportDiffError, match="missing run_id or bundle_fingerprint"):
        _diff(tmp_path, "published", "a", pages_season_pointer=lambda: {"run_id": "r1"})


def test_published_alias_no_matching_export_refused(tmp_path: Path) -> None:
    """Pointer that matches no export is refused."""
    projection = _projection(_tournament("t1", "2026-10-10", "13:00", "Hall", "Asker"))
    _export(
        tmp_path,
        "pub",
        revision="rev-p",
        projection=projection,
        status="published",
        pages_run_id="run-1",
        pages_bundle_fingerprint="fp-run-1",
    )
    with pytest.raises(ExportDiffError, match="no published export found"):
        _diff(
            tmp_path,
            "published",
            "pub",
            pages_season_pointer=lambda: _pointer("run-X", "fp-run-X"),
        )


def test_published_alias_duplicate_identity_refused(tmp_path: Path) -> None:
    """Two exports matching the same pointer are refused as ambiguous."""
    projection = _projection(_tournament("t1", "2026-10-10", "13:00", "Hall", "Asker"))
    for eid in ("pub-a", "pub-b"):
        _export(
            tmp_path,
            eid,
            revision="rev-p",
            projection=projection,
            status="published",
            pages_run_id="run-1",
            pages_bundle_fingerprint="fp-run-1",
        )
    with pytest.raises(ExportDiffError, match="ambiguous"):
        _diff(
            tmp_path,
            "published",
            "pub-a",
            pages_season_pointer=lambda: _pointer("run-1", "fp-run-1"),
        )


def test_explicit_id_works_without_pages_pointer(tmp_path: Path) -> None:
    """Explicit export ids resolve without any pages_season_pointer."""
    projection = _projection(_tournament("t1", "2026-10-10", "13:00", "Hall", "Asker"))
    _export(tmp_path, "a", projection=projection)
    _export(tmp_path, "b", projection=projection, cell="Other")

    report = _diff(tmp_path, "a", "b")
    assert report["from"]["export_id"] == "a"
    assert report["to"]["export_id"] == "b"


# ---------------------------------------------------------------------------
# ICS per-event comparison — detect property swaps between events
# ---------------------------------------------------------------------------


def _two_event_ics(event1_summary: str, event2_summary: str, stamp: str = "20261014T120000Z") -> str:
    return (
        "BEGIN:VCALENDAR\r\n"
        "BEGIN:VEVENT\r\n"
        f"UID:e1@test\r\n"
        f"DTSTAMP:{stamp}\r\n"
        f"DTSTART:20261010T120000Z\r\n"
        f"SUMMARY:{event1_summary}\r\n"
        "END:VEVENT\r\n"
        "BEGIN:VEVENT\r\n"
        f"UID:e2@test\r\n"
        f"DTSTAMP:{stamp}\r\n"
        f"DTSTART:20261017T120000Z\r\n"
        f"SUMMARY:{event2_summary}\r\n"
        "END:VEVENT\r\n"
        "END:VCALENDAR\r\n"
    )


def test_ics_per_event_detects_property_swap(tmp_path: Path) -> None:
    """Swapping SUMMARY between two events is detected, even though the global line multiset is identical."""
    from tournament_scheduler.publication.export_diff.artifacts import normalize_artifact
    from tournament_scheduler.publication.export_diff.content_diff import _diff_lines

    ics_a = tmp_path / "a.ics"
    ics_b = tmp_path / "b.ics"
    ics_a.write_text(_two_event_ics("TeamX vs TeamY", "TeamA vs TeamB"), encoding="utf-8")
    # Swap: same lines but different events own them
    ics_b.write_text(_two_event_ics("TeamA vs TeamB", "TeamX vs TeamY"), encoding="utf-8")

    art_a = normalize_artifact(ics_a)
    art_b = normalize_artifact(ics_b)
    diff = _diff_lines(art_a.lines, art_b.lines)
    # Property swap must be detected as a change
    assert diff["added"] > 0 or diff["removed"] > 0, "swap between events must be detected"


def test_ics_per_event_same_content_is_identical(tmp_path: Path) -> None:
    """Same ICS with only DTSTAMP changes is still identical after normalization."""
    from tournament_scheduler.publication.export_diff.artifacts import normalize_artifact

    ics_a = tmp_path / "a.ics"
    ics_b = tmp_path / "b.ics"
    ics_a.write_text(_two_event_ics("TeamX vs TeamY", "TeamA vs TeamB", stamp="20261014T120000Z"), encoding="utf-8")
    ics_b.write_text(_two_event_ics("TeamX vs TeamY", "TeamA vs TeamB", stamp="20261015T130000Z"), encoding="utf-8")

    art_a = normalize_artifact(ics_a)
    art_b = normalize_artifact(ics_b)
    assert art_a.lines == art_b.lines, "DTSTAMP-only change should be invisible after normalization"


# ---------------------------------------------------------------------------
# JSON flatten path — no collision between literal dot keys and nesting
# ---------------------------------------------------------------------------


def test_json_flatten_no_collision_with_literal_dot_key() -> None:
    """``{"a.b": "v"}`` and ``{"a": {"b": "v"}}`` must produce distinct paths."""
    flat_literal = flatten_json({"a.b": "v"})
    flat_nested = flatten_json({"a": {"b": "v"}})
    assert set(flat_literal.keys()) & set(flat_nested.keys()) == set(), (
        f"paths collide: {flat_literal} vs {flat_nested}"
    )
    # Literal dot key uses escaped form
    assert any("\\." in k for k in flat_literal), "escaped dot must appear in literal-key path"
    # Nested key uses plain dot
    assert any("." in k and "\\." not in k for k in flat_nested), "nested path must use plain dot"


def test_json_flatten_normal_keys_unchanged() -> None:
    """Keys without dots are not affected by escaping."""
    result = flatten_json({"a": {"b": {"c": "val"}}})
    assert "$.a.b.c" in result
    assert result["$.a.b.c"] == '"val"'


# ---------------------------------------------------------------------------
# CLI tests
# ---------------------------------------------------------------------------


def _cli(*args: str, cwd: Path) -> subprocess.CompletedProcess[str]:
    repo = Path(__file__).resolve().parent.parent
    env = {**os.environ, "PYTHONPATH": str(repo)}
    return subprocess.run(
        [sys.executable, "-m", "tournament_scheduler.cli.rvv_cli", "season", "export-diff", *args],
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


def test_cli_json_table_and_exit_codes(tmp_path: Path) -> None:
    exports = tmp_path / "export"
    exports.mkdir()
    before = _projection(_tournament("t1", "2026-10-10", "13:00", "Hall", "Asker"))
    after = _projection(_tournament("t1", "2026-10-17", "13:00", "Hall", "Asker"))
    _export(exports, "a", projection=before)
    _export(exports, "b", revision="rev-2", projection=after)
    common = ["--season", SEASON, "--from", "a", "--to", "b", "--export-root", str(exports)]

    plain = _cli(*common, cwd=tmp_path)
    assert plain.returncode == 0, plain.stdout + plain.stderr
    assert "Tournament data" in plain.stdout and "changed" in plain.stdout

    machine = _cli(*common, "--json", cwd=tmp_path)
    assert machine.returncode == 0, machine.stderr
    assert json.loads(machine.stdout)["tournament_data"]["status"] == "changed"
    assert machine.stdout == _cli(*common, "--json", cwd=tmp_path).stdout

    gated = _cli(*common, "--fail-on", "tournament-data", cwd=tmp_path)
    assert gated.returncode == 1

    refused = _cli("--season", SEASON, "--from", "a", "--to", "nope", "--export-root", str(exports), cwd=tmp_path)
    assert refused.returncode == 2
    assert "Traceback" not in refused.stderr


def test_cli_published_without_pages_ref_refused(tmp_path: Path) -> None:
    """``--from published`` without ``--pages-ref`` exits 2 with an informative message."""
    exports = tmp_path / "export"
    exports.mkdir()
    projection = _projection(_tournament("t1", "2026-10-10", "13:00", "Hall", "Asker"))
    _export(exports, "a", projection=projection, status="published")
    _export(exports, "b", projection=projection)

    result = _cli(
        "--season",
        SEASON,
        "--from",
        "published",
        "--to",
        "b",
        "--export-root",
        str(exports),
        cwd=tmp_path,
    )
    assert result.returncode == 2
    assert (
        "Pages season pointer" in result.stdout
        or "pages-ref" in result.stdout.lower()
        or "Pages season pointer" in result.stderr
        or "pages-ref" in result.stderr.lower()
    ), f"expected informative pointer message; got: stdout={result.stdout!r} stderr={result.stderr!r}"
    assert "Traceback" not in result.stderr


def _init_pages_git(tmp_path: Path, run_id: str, bundle_fp: str) -> tuple[Path, str]:
    """Create a local git repo with a gh-pages branch containing the season pointer.

    Returns ``(repo_path, commit_sha)`` where *repo_path* is the git directory
    and *commit_sha* is the SHA of the commit on ``gh-pages`` that holds the pointer.
    The CLI reads the pointer via ``git show <sha>:latest/_season_meta.json``.
    """
    repo = tmp_path / "pages-repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", "-b", "gh-pages", str(repo)], check=True, capture_output=True)
    (repo / "latest").mkdir()
    (repo / "latest" / "_season_meta.json").write_text(
        json.dumps({"run_id": run_id, "bundle_fingerprint": bundle_fp}), encoding="utf-8"
    )
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True, capture_output=True)
    subprocess.run(
        ["git", "-c", "user.email=t@t.com", "-c", "user.name=T", "commit", "-q", "-m", "init"],
        cwd=repo,
        check=True,
        capture_output=True,
    )
    sha = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=repo, capture_output=True, text=True, check=True
    ).stdout.strip()
    return repo, sha


def test_cli_published_with_pages_ref(tmp_path: Path) -> None:
    """``--from published --pages-ref <sha>`` selects the matching export."""
    exports = tmp_path / "export"
    exports.mkdir()
    projection = _projection(_tournament("t1", "2026-10-10", "13:00", "Hall", "Asker"))
    _export(
        exports,
        "pub-run1",
        revision="rev-p",
        projection=projection,
        status="published",
        pages_run_id="run-1",
        pages_bundle_fingerprint="fp-run-1",
    )
    _export(exports, "draft-current", revision="rev-p", projection=projection)

    # Create a git repo containing both the season root and a gh-pages branch with the pointer.
    # The CLI discovers the git root from --root, then reads the pointer via git show <sha>:...
    repo, sha = _init_pages_git(tmp_path, "run-1", "fp-run-1")
    (repo / "season").mkdir()

    result = _cli(
        "--season",
        SEASON,
        "--from",
        "published",
        "--to",
        "draft-current",
        "--export-root",
        str(exports),
        "--root",
        str(repo / "season"),
        "--pages-ref",
        sha,
        "--json",
        cwd=tmp_path,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    data = json.loads(result.stdout)
    assert data["from"]["export_id"] == "pub-run1"
    assert data["tournament_data"]["status"] == "unchanged"


# ---------------------------------------------------------------------------
# P1-1: Per-artifact classification — presentation artifact stays "presentation"
#        even when unrelated tournament data changed elsewhere.
# ---------------------------------------------------------------------------


def test_p1_1_unrelated_xlsx_stays_presentation_when_tournament_data_changed(tmp_path: Path) -> None:
    """An xlsx with purely cosmetic content (no schedule values) must be classified as
    'presentation' even when the global tournament data changed in the operational
    projection.  Before the fix all changed schedule-suffixed artifacts were classified
    as 'tournament_data' via the global flag."""
    proj_a = _projection(_tournament("t1", "2026-10-10", "13:00", "Hall", "Asker"))
    proj_b = _projection(_tournament("t1", "2026-10-17", "13:00", "Hall", "Asker"))

    _export(tmp_path, "a", projection=proj_a)
    _export(tmp_path, "b", revision="rev-2", projection=proj_b)

    # Add a "cover" xlsx to both exports whose cells contain only branding text that
    # does not appear anywhere in the schedule projection.
    _workbook(tmp_path / "a" / "cover.xlsx", {"A1": "Cover Page Version One"}, "t0")
    _workbook(tmp_path / "b" / "cover.xlsx", {"A1": "Cover Page Version Two"}, "t1")

    report = _diff(tmp_path, "a", "b")
    assert report["tournament_data"]["status"] == "changed"

    artifacts = _by_path(report)
    assert artifacts["cover.xlsx"]["classification"] == "presentation", (
        "cover.xlsx changed in a way unrelated to the tournament date change; must stay 'presentation'"
    )
    # The schedule xlsx (Asker appears in both projections) must still be tournament_data or
    # presentation depending on whether its own cells changed — verify it was unchanged here.
    assert artifacts["season_plan.xlsx"]["status"] == "identical"


# ---------------------------------------------------------------------------
# P1-2: flatten_json must escape [ and ] in dict keys to avoid path collisions.
# ---------------------------------------------------------------------------


def test_p1_2_bracket_key_does_not_collide_with_array_index() -> None:
    """``{"a[0]": "v"}`` and ``{"a": ["v"]}`` must produce distinct flat paths.
    Before the fix only '.' was escaped, so both produced '$.a[0]'."""
    flat_literal = flatten_json({"a[0]": "v"})
    flat_array = flatten_json({"a": ["v"]})
    assert set(flat_literal.keys()) & set(flat_array.keys()) == set(), f"paths collide: {flat_literal} vs {flat_array}"
    assert any("\\[" in k for k in flat_literal), "escaped bracket must appear in literal-key path"
    assert any("[0]" in k and "\\[" not in k for k in flat_array), "array index must use unescaped brackets"


# ---------------------------------------------------------------------------
# P2-1: CLI output must be UTF-8 with LF newlines regardless of platform
#        encoding settings.
# ---------------------------------------------------------------------------


def test_p2_1_cli_output_is_utf8_with_lf_despite_ascii_env(tmp_path: Path) -> None:
    """With PYTHONIOENCODING=ascii, the CLI must still emit valid UTF-8 bytes because
    it writes directly to sys.stdout.buffer.  Before the fix, print() would encode
    using the ambient locale and could corrupt or error on non-ASCII content."""
    exports = tmp_path / "export"
    exports.mkdir()
    proj = _projection(_tournament("t1", "2026-10-10", "13:00", "Hall", "Asker"))
    # Include a non-ASCII character in the booking reconciliation so the JSON output
    # contains non-ASCII content (render_json uses ensure_ascii=False).
    _export(
        exports,
        "a",
        projection=proj,
        reconciliation={
            "counts": {"associé": 1},
            "tournaments": [{"tournament_id": "t1", "classification": "associé"}],
        },
    )
    _export(
        exports,
        "b",
        projection=proj,
        reconciliation={
            "counts": {"associé": 2},
            "tournaments": [{"tournament_id": "t1", "classification": "associé"}],
        },
    )
    repo = Path(__file__).resolve().parent.parent
    env = {**os.environ, "PYTHONPATH": str(repo), "PYTHONIOENCODING": "ascii"}
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "tournament_scheduler.cli.rvv_cli",
            "season",
            "export-diff",
            "--season",
            SEASON,
            "--from",
            "a",
            "--to",
            "b",
            "--export-root",
            str(exports),
            "--json",
        ],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=False,  # raw bytes
        check=False,
    )
    assert result.returncode == 0, result.stderr
    decoded = result.stdout.decode("utf-8")
    assert "associé" in decoded, "non-ASCII content must survive PYTHONIOENCODING=ascii"
    assert "\r\n" not in decoded, "output must use LF-only newlines"


# ---------------------------------------------------------------------------
# P2-2: _diff_lines must detect order changes (not just multiset changes).
# ---------------------------------------------------------------------------


def test_p2_2_diff_lines_detects_order_change() -> None:
    """When the same two lines are swapped, the Counter/multiset approach reports
    zero changes.  The SequenceMatcher approach must detect this as a change."""
    from tournament_scheduler.publication.export_diff.content_diff import _diff_lines

    old = ("Section A content", "Section B content")
    new = ("Section B content", "Section A content")

    diff = _diff_lines(old, new)
    assert diff["removed"] > 0 or diff["added"] > 0, "swapping two lines must be detected as a change"


# ---------------------------------------------------------------------------
# P2-3: normalize_artifact failure must be disclosed, not silently binary-compared.
# ---------------------------------------------------------------------------


def test_p2_3_normalization_failure_note_in_report(tmp_path: Path) -> None:
    """When a normalizer raises (e.g. a corrupt xlsx), the artifact entry in the
    report must carry a 'normalization_note' field so operators know bytes were
    compared.  Before the fix the fallback was silent."""
    proj = _projection(_tournament("t1", "2026-10-10", "13:00", "Hall", "Asker"))
    _export(tmp_path, "a", projection=proj)
    _export(tmp_path, "b", projection=proj, cell="Changed")

    # Overwrite the xlsx in export B with deliberately corrupt content so the
    # openpyxl normalizer raises.
    (tmp_path / "b" / "season_plan.xlsx").write_bytes(b"NOT A VALID XLSX FILE")

    report = _diff(tmp_path, "a", "b")
    artifacts = _by_path(report)
    xlsx_entry = artifacts["season_plan.xlsx"]
    assert "normalization_note" in xlsx_entry, "failed normalizer must add 'normalization_note' to the artifact entry"
    assert "normalization failed" in xlsx_entry["normalization_note"].lower()
    # Human table must also surface the note
    table = render_table(report)
    assert "normalization failed" in table.lower()


# ---------------------------------------------------------------------------
# P2-4: Added/removed booking_reconciliation.json counts as booking evidence.
# ---------------------------------------------------------------------------


def test_p2_4_added_booking_artifact_is_booking_evidence(tmp_path: Path) -> None:
    """When booking_reconciliation.json is added between exports it must appear in
    the 'booking_evidence' list and trigger --fail-on booking-evidence.  Before the
    fix it only appeared as an added/removed artifact with classification='added_removed'."""
    proj = _projection(_tournament("t1", "2026-10-10", "13:00", "Hall", "Asker"))

    # Export A: no booking_reconciliation.json
    dir_a = tmp_path / "a"
    dir_a.mkdir()
    _workbook(dir_a / "season_plan.xlsx", {"A1": "Asker"}, "t0")
    (dir_a / "season_plan.csv").write_text("id,host\nt1,Asker\n", encoding="utf-8")
    (dir_a / "season_plan.ics").write_text(
        "BEGIN:VEVENT\nUID:t1\nDTSTAMP:t0\nSUMMARY:Asker\nEND:VEVENT\n", encoding="utf-8"
    )
    (dir_a / "season_plan.html").write_text("<html><p>Asker</p></html>", encoding="utf-8")
    (dir_a / "export_manifest.json").write_text(
        json.dumps(
            {
                "export_id": "a",
                "generated_at": "t0",
                "canonical_season": SEASON,
                "canonical_revision": "rev-1",
                "lifecycle_status": "draft",
                "export_fingerprint": "fp-t0",
                "schedule_projection": proj,
            }
        ),
        encoding="utf-8",
    )

    # Export B: same content but WITH booking_reconciliation.json added
    _export(tmp_path, "b", projection=proj)

    report = _diff(tmp_path, "a", "b")

    # The artifact must still be listed as "added" in the artifacts list
    artifacts = _by_path(report)
    assert artifacts["booking_reconciliation.json"]["status"] == "added"
    assert artifacts["booking_reconciliation.json"]["classification"] == "added_removed"

    # AND it must also appear in booking_evidence
    booking_paths = [e["path"] for e in report["booking_evidence"]]
    assert "booking_reconciliation.json" in booking_paths, (
        "added booking_reconciliation.json must appear in booking_evidence"
    )
    assert fail_on_triggered(report, "booking-evidence"), (
        "added booking_reconciliation.json must trigger --fail-on booking-evidence"
    )


def test_p2_4_removed_booking_artifact_is_booking_evidence(tmp_path: Path) -> None:
    """Removed booking_reconciliation.json must also trigger booking-evidence."""
    proj = _projection(_tournament("t1", "2026-10-10", "13:00", "Hall", "Asker"))
    _export(tmp_path, "a", projection=proj)

    # Export B: no booking_reconciliation.json
    dir_b = tmp_path / "b"
    dir_b.mkdir()
    _workbook(dir_b / "season_plan.xlsx", {"A1": "Asker"}, "t0")
    (dir_b / "season_plan.csv").write_text("id,host\nt1,Asker\n", encoding="utf-8")
    (dir_b / "season_plan.ics").write_text(
        "BEGIN:VEVENT\nUID:t1\nDTSTAMP:t0\nSUMMARY:Asker\nEND:VEVENT\n", encoding="utf-8"
    )
    (dir_b / "season_plan.html").write_text("<html><p>Asker</p></html>", encoding="utf-8")
    (dir_b / "export_manifest.json").write_text(
        json.dumps(
            {
                "export_id": "b",
                "generated_at": "t0",
                "canonical_season": SEASON,
                "canonical_revision": "rev-1",
                "lifecycle_status": "draft",
                "export_fingerprint": "fp-t0",
                "schedule_projection": proj,
            }
        ),
        encoding="utf-8",
    )

    report = _diff(tmp_path, "a", "b")

    artifacts = _by_path(report)
    assert artifacts["booking_reconciliation.json"]["status"] == "removed"

    booking_paths = [e["path"] for e in report["booking_evidence"]]
    assert "booking_reconciliation.json" in booking_paths
    assert fail_on_triggered(report, "booking-evidence")


def test_new_public_bundle_page_added_is_expected_but_removal_is_not(tmp_path: Path) -> None:
    projection = _projection(_tournament("t1", "2026-10-10", "13:00", "Hall", "Asker"))
    _export(tmp_path, "a", projection=projection, extras=("season_changes.html",))
    _export(tmp_path, "b", projection=projection, extras=("cancelled_tournaments.html", "surprise.json"))

    artifacts = _by_path(_diff(tmp_path, "a", "b"))
    assert artifacts["cancelled_tournaments.html"]["expected"] is True
    assert artifacts["season_changes.html"]["status"] == "removed"
    assert artifacts["season_changes.html"]["expected"] is False
    assert artifacts["surprise.json"]["expected"] is False


def test_abbreviated_age_counters_are_not_presentation_changes(tmp_path: Path) -> None:
    projection = _projection(_tournament("t1", "2026-10-10", "13:00", "Hall", "Asker"))
    _export(tmp_path, "a", projection=projection, age="94d siden")
    _export(tmp_path, "b", projection=projection, age="3m siden")

    assert _by_path(_diff(tmp_path, "a", "b"))["season_plan.html"]["status"] == "identical"
    for age in ("5t siden", "30s siden", "2 dager siden", "9 days ago"):
        _export(tmp_path, f"c-{age}", projection=projection, age=age)
        assert _by_path(_diff(tmp_path, "a", f"c-{age}"))["season_plan.html"]["status"] == "identical"


def test_html_volatile_header_data_is_ignored_but_real_content_is_not(tmp_path: Path) -> None:
    projection = _projection(_tournament("t1", "2026-10-10", "13:00", "Hall", "Asker"))

    def page(export_id: str, *, header: str, badge: str, host: str, date: str) -> None:
        _export(tmp_path, export_id, projection=projection)
        (tmp_path / export_id / "season_plan.html").write_text(
            f"<html><p>{header}</p><p>{badge}</p><p>(hendelsesliste fra 93d siden)</p>"
            f"<p>Vert: {host}</p><p>Dato: {date}</p></html>",
            encoding="utf-8",
        )

    old = "169 turneringer · 9 kilder · 8038 hendelser · 2026-09-18 15:56 CEST"
    new = "169 turneringer · 9 kilder · 8797 hendelser · 2026-12-20 17:06 CET"
    page("a", header=old, badge="Utdatert", host="Asker", date="2026-10-10")
    page("b", header=new, badge="Fersk", host="Asker", date="2026-10-10")
    page("c", header=new, badge="Fersk", host="Jar", date="2026-10-10")
    page("d", header=new, badge="Fersk", host="Asker", date="2026-10-17")

    assert _by_path(_diff(tmp_path, "a", "b"))["season_plan.html"]["status"] == "identical"
    assert _by_path(_diff(tmp_path, "a", "c"))["season_plan.html"]["status"] == "changed"
    assert _by_path(_diff(tmp_path, "a", "d"))["season_plan.html"]["status"] == "changed"


def test_html_header_turnering_count_change_is_still_reported(tmp_path: Path) -> None:
    projection = _projection(_tournament("t1", "2026-10-10", "13:00", "Hall", "Asker"))
    for export_id, count in (("a", 169), ("b", 170)):
        _export(tmp_path, export_id, projection=projection)
        (tmp_path / export_id / "season_plan.html").write_text(
            f"<html><p>{count} turneringer · 9 kilder · 8038 hendelser · 2026-09-18 15:56 CEST</p></html>",
            encoding="utf-8",
        )
    assert _by_path(_diff(tmp_path, "a", "b"))["season_plan.html"]["status"] == "changed"


def test_html_scrape_total_variants_are_ignored(tmp_path: Path) -> None:
    projection = _projection(_tournament("t1", "2026-10-10", "13:00", "Hall", "Asker"))
    for export_id, total in (("a", 8038), ("b", 8797)):
        _export(tmp_path, export_id, projection=projection)
        (tmp_path / export_id / "season_plan.html").write_text(
            f"<html><p>9 kilder, {total} hendelser</p><p>{total} hendelser</p></html>", encoding="utf-8"
        )
    assert _by_path(_diff(tmp_path, "a", "b"))["season_plan.html"]["status"] == "identical"
