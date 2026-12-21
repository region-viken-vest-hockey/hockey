"""#1041: export-only bookkeeping must not turn operate-preflight REVIEW_REQUIRED.

``season export`` dirties tracked season files with freshness markers. The
preflight recognises exactly that (and nothing else) as a distinct READY state,
and still fails closed for any other tracked change.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import pytest

from tests.test_operate_preflight import _advance_origin, _git, _repositories, preflight
from tests.test_refresh_calendar_evidence import _promote
from tournament_scheduler.infrastructure.canonical_season_migration import migrate_season_to_partitioned
from tournament_scheduler.application.canonical_season.store_facade import (
    canonical_state_revision,
    load_decisions,
    load_schedule,
    mark_export_fresh,
)
from tournament_scheduler.infrastructure.canonical_season_export_bookkeeping import classify_export_bookkeeping
from tournament_scheduler.application.ports.readiness import (
    READY_REASONS,
    ReadinessReason,
    ReadinessReport,
    ReadinessStatus,
)

SEASON = "2026-2027"
P = f"season/{SEASON}"


# ---- pure classifier -------------------------------------------------------

def _files() -> dict[str, str]:
    return {
        f"{P}/schedule.json": json.dumps({"plan": {"tournaments": [1]}, "promoted_from": {"run_id": "r", "export_fresh_at": "t0"}}),
        f"{P}/season.json": json.dumps(
            {"canonical_state_revision": "rev", "partitions": [{"name": "schedule", "path": "schedule.json", "sha256": "a"}]}
        ),
        f"{P}/decisions/operations.json": json.dumps(
            {"x": 1, "updated_at": "t0", "export_state": {"status": "stale", "requires_fresh_export": True, "stale_at": "s"}}
        ),
        f"{P}/decisions/history.json": json.dumps({"history": [{"event": "other"}]}),
        f"{P}/change-log.md": "# Ledger\n\nGenerated from canonical `schedule.json`\n",
    }


def _after(head: dict[str, str]) -> dict[str, str]:
    new: dict[str, Any] = {key: json.loads(value) if key.endswith(".json") else value for key, value in head.items()}
    new[f"{P}/schedule.json"]["promoted_from"].update(export_fresh_at="t1", export_fresh_revision="rev")
    new[f"{P}/season.json"]["partitions"][0]["sha256"] = "b"
    ops = new[f"{P}/decisions/operations.json"]
    ops["updated_at"] = "t1"
    ops["export_state"].update(status="fresh", requires_fresh_export=False, fresh_at="t1", export_dir="export/x")
    new[f"{P}/decisions/history.json"]["history"].append({"event": "mark_export_fresh"})
    new[f"{P}/change-log.md"] = "# Ledger\n\nGenerated from canonical `schedule.json`\nrev changed\n"
    return {key: json.dumps(value) if key.endswith(".json") else value for key, value in new.items()}


def _classify(head, work, paths=None, status=" M"):
    paths = paths if paths is not None else sorted(work)
    return classify_export_bookkeeping([(status, p) for p in paths], head.get, work.get)


def test_classifier_accepts_exactly_the_export_bookkeeping_shape():
    head = _files()
    verdict = _classify(head, _after(head))
    assert verdict.verified and not verdict.offending
    assert verdict.paths == tuple(sorted(head))


def test_classifier_accepts_a_subset_of_the_files():
    head = _files()
    work = _after(head)
    only = [f"{P}/change-log.md"]
    assert _classify(head, work, only).verified


@pytest.mark.parametrize(
    "mutate",
    [
        lambda s: s[f"{P}/schedule.json"]["plan"].update(tournaments=[1, 2]),
        lambda s: s[f"{P}/season.json"].update(canonical_state_revision="other"),
        lambda s: s[f"{P}/season.json"]["partitions"].append({"name": "x"}),
        lambda s: s[f"{P}/decisions/operations.json"].update(x=2),
        lambda s: s[f"{P}/decisions/operations.json"]["export_state"].update(stale_reason="sneaky"),
        lambda s: s[f"{P}/decisions/history.json"]["history"].append({"event": "approve"}),
        lambda s: s[f"{P}/decisions/history.json"]["history"].__setitem__(0, {"event": "rewritten"}),
        lambda s: s[f"{P}/schedule.json"]["promoted_from"].update(run_id="forged"),
    ],
)
def test_classifier_rejects_any_non_bookkeeping_change(mutate):
    head = _files()
    work: dict[str, Any] = {k: json.loads(v) if k.endswith(".json") else v for k, v in _after(head).items()}
    mutate(work)
    work = {k: json.dumps(v) if k.endswith(".json") else v for k, v in work.items()}
    verdict = _classify(head, work)
    assert not verdict.verified and verdict.offending


def test_classifier_rejects_staged_unknown_paths_and_unparseable_files():
    head = _files()
    work = _after(head)
    assert not _classify(head, work, status="M ").verified  # staged
    head2 = {**head, "tournament_scheduler/x.py": "a"}
    assert not _classify(head2, {**work, "tournament_scheduler/x.py": "b"}).verified
    assert not _classify(head, {**work, f"{P}/schedule.json": "{not json"}).verified
    missing = {k: v for k, v in work.items() if k != f"{P}/schedule.json"}
    assert not _classify(head, missing, paths=sorted(head)).verified
    assert not classify_export_bookkeeping([], head.get, work.get).verified
    assert not _classify(head, {**work, f"{P}/change-log.md": "hand written\n"}).verified


def test_classifier_accepts_first_export_on_empty_history():
    head = {f"{P}/decisions/history.json": "{}"}
    work = {f"{P}/decisions/history.json": json.dumps({"history": [{"event": "mark_export_fresh"}]})}
    assert _classify(head, work).verified
    other = {f"{P}/decisions/history.json": json.dumps({"history": [{"event": "approve"}]})}
    assert not _classify(head, other).verified


def test_other_season_roots_are_never_bookkeeping():
    head = {"other/2026/schedule.json": "{}"}
    assert not _classify(head, {"other/2026/schedule.json": "{}"}).verified


def test_readiness_contract_ready_reasons():
    assert READY_REASONS == {ReadinessReason.READY_CURRENT, ReadinessReason.READY_EXPORT_BOOKKEEPING}
    ReadinessReport("git", ReadinessStatus.READY, ReadinessReason.READY_EXPORT_BOOKKEEPING, "ok", workflow_version="v")
    with pytest.raises(ValueError):
        ReadinessReport("git", ReadinessStatus.REVIEW_REQUIRED, ReadinessReason.READY_EXPORT_BOOKKEEPING, "no")
    with pytest.raises(ValueError):
        ReadinessReport("git", ReadinessStatus.READY, ReadinessReason.LOCAL_CHANGES, "no", workflow_version="v")


# ---- preflight on a real clone --------------------------------------------

def _seeded(tmp_path: Path) -> tuple[Path, Path]:
    _origin, seed, checkout = _repositories(tmp_path)
    _promote(seed)
    migrate_season_to_partitioned(SEASON, root=seed / "season")
    _git(seed, "add", "--", "season")
    _git(seed, "commit", "-m", "Promote test baseline")
    _git(seed, "push", "origin", "main")
    _git(checkout, "pull", "--ff-only", "origin", "main")
    return seed, checkout


def _export(checkout: Path) -> None:
    root = checkout / "season"
    revision = canonical_state_revision(load_schedule(SEASON, root=root), load_decisions(SEASON, root=root))
    result = mark_export_fresh(season=SEASON, root=root, expected_revision=revision, export_dir="export/x", actor="tester")
    assert result["cleared"] is True


def test_preflight_ready_with_distinct_reason_after_real_export_bookkeeping(tmp_path: Path) -> None:
    _seed, checkout = _seeded(tmp_path)
    clean = preflight.prepare(checkout)
    assert clean["reason_code"] == "ready_current" and clean["export_bookkeeping_paths"] == []

    _export(checkout)
    assert _git(checkout, "status", "--porcelain", "--untracked-files=no")  # genuinely dirty

    report = preflight.prepare(checkout)

    assert report["status"] == "READY", report
    assert report["reason_code"] == "ready_export_bookkeeping"
    assert report["workflow_version"] == report["workflow_commit"] == _git(checkout, "rev-parse", "HEAD")
    assert report["export_bookkeeping_paths"]
    assert all(path.startswith(f"{P}/") for path in report["export_bookkeeping_paths"])
    assert "export freshness bookkeeping" in report["reason"]
    assert "export_bookkeeping:" in preflight.render(report)


def test_preflight_still_refuses_when_other_tracked_work_accompanies_bookkeeping(tmp_path: Path) -> None:
    _seed, checkout = _seeded(tmp_path)
    _export(checkout)
    (checkout / "workflow.txt").write_text("local uncommitted work\n", encoding="utf-8")

    report = preflight.prepare(checkout)

    assert report["status"] == "REVIEW_REQUIRED"
    assert report["reason_code"] == "local_changes"
    assert report["workflow_version"] is None


def test_preflight_refuses_when_a_canonical_field_changes_alongside_export_markers(tmp_path: Path) -> None:
    _seed, checkout = _seeded(tmp_path)
    _export(checkout)
    path = checkout / P / "schedule.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    data = copy.deepcopy(data)
    data["plan"]["tournaments"][0]["date"] = "2099-01-01"
    path.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    report = preflight.prepare(checkout)

    assert report["status"] == "REVIEW_REQUIRED" and report["reason_code"] == "local_changes"


def test_preflight_never_updates_over_bookkeeping_when_origin_advanced(tmp_path: Path) -> None:
    seed, checkout = _seeded(tmp_path)
    _export(checkout)
    old_head = _git(checkout, "rev-parse", "HEAD")
    before = (checkout / P / "decisions" / "operations.json").read_text(encoding="utf-8")
    _advance_origin(seed)

    report = preflight.prepare(checkout)

    assert report["status"] == "REVIEW_REQUIRED" and report["reason_code"] == "local_changes"
    assert report["update_performed"] is False
    assert _git(checkout, "rev-parse", "HEAD") == old_head
    assert (checkout / P / "decisions" / "operations.json").read_text(encoding="utf-8") == before
