"""The infeasibility record/release CLI handlers must reach the canonical facade."""

from __future__ import annotations

import argparse

import pytest

from tournament_scheduler.application.canonical_season import store_facade
from tournament_scheduler.cli import issue_management_command as cli


def _args(tmp_path, **extra):
    return argparse.Namespace(
        season="2026-2027",
        root=str(tmp_path),
        finding=["unplaced_placement:U10:2026-12-26:1"],
        actor="tester",
        note="n",
        expected_revision="rev",
        dry_run=True,
        json=True,
        **extra,
    )


@pytest.mark.parametrize(
    ("handler", "facade_name"),
    [
        ("_cmd_season_record_infeasibility", "record_placement_infeasibility_proofs"),
        ("_cmd_season_release_infeasibility", "release_placement_infeasibility_proofs"),
    ],
)
def test_handler_delegates_to_store_facade(monkeypatch, tmp_path, capsys, handler, facade_name):
    calls = []

    def fake(**kwargs):
        calls.append(kwargs)
        return {"dry_run": True, "proofs": []}

    monkeypatch.setattr(store_facade, facade_name, fake)

    assert getattr(cli, handler)(_args(tmp_path)) == 0
    assert calls and calls[0]["season"] == "2026-2027"
    assert calls[0]["finding_ids"] == ["unplaced_placement:U10:2026-12-26:1"]
    assert "proofs" in capsys.readouterr().out
