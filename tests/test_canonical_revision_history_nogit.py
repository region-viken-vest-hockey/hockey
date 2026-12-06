"""Legacy published-baseline recovery needs Git only for committed history; durable snapshots do not."""
import json

from tournament_scheduler.infrastructure import canonical_revision_history as history


def test_no_git_no_snapshot_fails_closed_and_snapshot_needs_no_git(tmp_path, monkeypatch):
    monkeypatch.setenv("PATH", "")
    root = tmp_path / "season"
    (root / "2026-2027").mkdir(parents=True)
    assert history.load_canonical_schedule_at_revision("2026-2027", "rev1", season_root=root) is None
    snapshot = history.revision_snapshot_path("2026-2027", "rev1", season_root=root)
    snapshot.parent.mkdir(parents=True)
    snapshot.write_text(json.dumps({"revision": "rev1", "plan": {"tournaments": []}}))
    assert history.load_canonical_schedule_at_revision("2026-2027", "rev1", season_root=root)["revision"] == "rev1"
