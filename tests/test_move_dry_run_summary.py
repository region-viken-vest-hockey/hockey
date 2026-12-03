"""`season move --dry-run` prints a compact verdict summary; --verbose keeps the full payload."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from tests.test_consequence_preview import SEASON, _fixed_busy_root, _state_bytes, _write
from tournament_scheduler.cli.rvv_cli import main as cli_main


def _move(root: Path, *extra: str) -> list[str]:
    return ["season", "move", "--season", SEASON, "--root", str(root), "--dry-run", *extra]


def _json_run(capsys: pytest.CaptureFixture[str], argv: list[str]) -> dict:
    assert cli_main(argv) == 0
    return json.loads(capsys.readouterr().out)


def test_applicable_dry_run_json_is_compact_and_stable(tmp_path: Path, capsys) -> None:
    root = tmp_path / "season"
    _write(root)
    before = _state_bytes(root)

    summary = _json_run(capsys, _move(root, "--tournament-id", "u10-a", "--date", "2026-10-05", "--json"))

    assert set(summary) == {
        "contract", "season", "tournament_id", "dry_run", "verdict", "violations", "placement",
        "candidate_fingerprint",
    }
    assert summary["verdict"]["status"] == "safe_to_apply"
    assert summary["verdict"]["applicable"] is True
    assert summary["verdict"]["blockers"] == []
    assert summary["placement"]["before"]["date"] == "2026-10-03"
    assert summary["placement"]["after"]["date"] == "2026-10-05"
    assert set(summary["violations"]) == {"new", "worsened", "resolved"}
    assert "plan" not in summary and "move_preview" not in summary
    assert _state_bytes(root) == before


def test_verbose_dry_run_keeps_the_full_payload(tmp_path: Path, capsys) -> None:
    root = tmp_path / "season"
    _write(root)

    full = _json_run(capsys, _move(root, "--tournament-id", "u10-a", "--date", "2026-10-05", "--json", "--verbose"))

    assert full["dry_run"] is True
    assert "plan" in full
    assert "verification_result" in full["move_preview"]


def test_blocked_dry_run_lists_every_blocker_in_text_and_json(tmp_path: Path, capsys) -> None:
    root, problem = _fixed_busy_root(tmp_path)
    argv = _move(root, "--tournament-id", "T1", "--date", "2026-10-17")

    assert cli_main(argv) == 0
    text = capsys.readouterr().out
    assert "blocked" in text
    assert "consequences_acceptable" in text

    summary = _json_run(capsys, [*argv, "--json"])
    assert summary["verdict"]["status"] == "blocked"
    assert summary["verdict"]["applicable"] is False
    assert "consequences_acceptable" in summary["verdict"]["blockers"]
    assert summary["verdict"]["checks"]["consequences_acceptable"] is False
    for blocker in summary["verdict"]["blockers"]:
        assert blocker in text


def test_hard_verification_refusal_reports_each_rule_and_the_other_gates(tmp_path: Path, capsys) -> None:
    root = tmp_path / "season"
    _write(root)
    # u10-b is already on 2026-10-10 with the same five teams, so the move
    # breaks several hard rules at once.
    summary = _json_run(capsys, _move(root, "--tournament-id", "u10-a", "--date", "2026-10-10", "--json"))

    assert summary["verdict"]["status"] == "blocked"
    blockers = summary["verdict"]["blockers"]
    assert "schedule_acceptable" in blockers
    messages = [b for b in blockers if b != "schedule_acceptable" and b in {v["message"] for v in summary["violations"]["new"]}]
    assert len(messages) == 5  # one blocker per double-booked team, not only the first
    # Gates after hard verification are evaluated, not skipped.
    assert "consequences_acceptable" in summary["verdict"]["checks"]
    assert "change_protection_acceptable" in summary["verdict"]["checks"]
    assert summary["placement"]["after"]["date"] == "2026-10-10"
