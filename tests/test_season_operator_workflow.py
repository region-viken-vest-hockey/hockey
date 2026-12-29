"""One routine published-season change, end to end, using only the public CLI.

A club reports that its U10 teams play an external cup on one weekend. It hosts two
tournaments that weekend and has a team in a third. The operator cancels the two home
tournaments and finds a replacement for the third.

After the fixture has built the season, each step uses only what the previous command
printed: no canonical file is read, no mutation is tried to see whether it would work, and
every decision rests on a documented verdict or exit code.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from tests.test_canonical_batch_maintenance import _promote, _tournament
from tests.test_published_season_sealing import _current_revision, _seal_full
from tournament_scheduler.cli.rvv_cli import main as cli_main
from tournament_scheduler.testing.reviewed_export import build_problem_from_candidate

SEASON = "2026-2027"
REQUEST = "club-feedback:falk:u10:cup-weekend"
CUP_TEAMS = ("Falk 1", "Falk 2", "Falk 5")


def _published_season(tmp_path: Path) -> Path:
    def u10(tournament_id: str, date: str, host: str, start: str, *teams: str) -> dict:
        roster = [(label.rsplit(" ", 1)[0], label) for label in teams]
        return _tournament(tournament_id, date, host, f"{host} ishall", roster, start)

    candidate = {
        "schema_version": 1,
        "start_date": "2026-09-01",
        "end_date": "2027-04-30",
        "tournaments": [
            u10("home-1", "2027-02-13", "Falk", "10:00", "Falk 1", "Ulv 1", "Rev 1", "Elg 1"),
            u10("home-2", "2027-02-13", "Falk", "14:00", "Falk 2", "Ulv 2", "Rev 2", "Elg 2"),
            u10("away-1", "2027-02-14", "Ulv", "10:00", "Falk 5", "Ulv 3", "Rev 3", "Elg 3"),
            u10("autumn-1", "2026-10-10", "Rev", "10:00", "Falk 1", "Ulv 1", "Rev 1", "Elg 1"),
            u10("autumn-2", "2026-10-17", "Elg", "10:00", "Falk 2", "Ulv 2", "Rev 2", "Elg 2"),
            u10("autumn-3", "2026-10-24", "Ulv", "10:00", "Falk 5", "Ulv 3", "Rev 3", "Elg 3"),
            u10("winter-1", "2027-01-16", "Rev", "10:00", "Falk 5", "Ulv 4", "Rev 4", "Elg 3"),
            u10("spring-1", "2027-03-13", "Rev", "10:00", "Falk 5", "Ulv 1", "Rev 1", "Elg 4"),
        ],
    }
    _work_dir, root = _promote(tmp_path, candidate=candidate, problem=build_problem_from_candidate(candidate))
    _seal_full(root, publication_id="published", canonical_revision=_current_revision(root), run_id="run-1")
    return root


class Operator:
    """Runs public season commands and keeps what they print."""

    def __init__(self, root: Path, capsys: pytest.CaptureFixture[str]) -> None:
        self.root, self.capsys = root, capsys

    def run(self, *arguments: str) -> tuple[int, str]:
        command, *rest = arguments
        subcommand = [rest.pop(0)] if command == "inspect" else []
        code = cli_main(["season", command, *subcommand, "--season", SEASON, "--root", str(self.root), *rest])
        return code, self.capsys.readouterr().out

    def json(self, *arguments: str, expect: int = 0) -> dict:
        code, out = self.run(*arguments, "--json")
        assert code == expect, out
        return json.loads(out)


def test_cup_weekend_is_handled_from_inspection_to_verified_change(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    operator = Operator(_published_season(tmp_path), capsys)

    # Record the request, then ask which tournaments it conflicts with.
    for team in CUP_TEAMS:
        operator.json(
            "add-constraint", "--type", "team_unavailable", "--request-id", REQUEST,
            "--team-club", "Falk", "--team-label", team, "--team-age-group", "U10",
            "--date-from", "2027-02-13", "--date-to", "2027-02-14",
        )
    constraints = operator.json("inspect", "constraints", "--team", "Falk")["constraints"]
    conflicts = {
        violation["tournament_id"]: constraint
        for constraint in constraints
        for violation in constraint["violations"]
    }
    assert set(conflicts) == {"home-1", "home-2", "away-1"}

    # Home tournaments are cancelled; elsewhere the absent team is replaced.
    operations = []
    for tournament_id, constraint in sorted(conflicts.items()):
        tournament = operator.json("inspect", "tournament", "--tournament-id", tournament_id)["tournament"]
        if tournament["host_club"] == "Falk":
            operations.append({"op": "cancel", "tournament_id": tournament_id, "reason": "host plays an external cup"})
            continue
        absent = constraint["teams"][0]["label"]
        found = operator.json(
            "inspect", "candidates", "--tournament-id", tournament_id, "--replace", absent, "--legal-only"
        )
        best = found["best_candidate"]
        operations.append(
            {
                "op": "replace_participant",
                "tournament_id": tournament_id,
                "remove_team": absent,
                "add_team": best["add_team"]["label"],
                "removal_reason": "the club plays an external cup",
            }
        )
    assert [operation["op"] for operation in operations] == ["replace_participant", "cancel", "cancel"]
    scenario = tmp_path / "cup-weekend.json"
    scenario.write_text(
        json.dumps({"schema": "canonical-scenario/1", "scope": sorted(conflicts), "operations": operations})
    )

    # The preview names consequences to review and refuses until they are accepted.
    preview = ["preview", "--operation", "batch", "--operations-file", str(scenario), "--request-id", REQUEST]
    review = operator.json(*preview, "--fail-on-blocked", expect=3)["verdict"]["review"]
    assert review["required"] and review["consequences"]
    acceptance = [
        "--accept-reviewed-consequences", review["token"],
        "--accept-regression-reason", "the club confirmed the cup and the lost home tournaments",
    ]
    accepted = operator.json(*preview, *acceptance, "--fail-on-blocked")
    assert accepted["verdict"]["status"] == "safe_to_apply"

    intended = [part for constraint in conflicts.values() for part in ("--finding", constraint["id"])]
    assert operator.json("verify-change", "--since-revision", accepted["expected_revision"], expect=2)["reasons"]

    code, out = operator.run(
        "batch", "--operations", str(scenario), "--request-id", REQUEST, *acceptance,
        "--expected-revision", accepted["expected_revision"], "--reviewed-token", accepted["reviewed_token"],
    )
    assert code == 0, out

    # One command answers whether it worked. All three conflicts are gone, but the club
    # now hosts nothing, so the verdict is REGRESSED and names that instead of VERIFIED.
    verification = operator.json("verify-change", "--request-id", REQUEST, *intended, expect=1)
    assert verification["status"] == "REGRESSED"
    assert [reason["message"] for reason in verification["reasons"]] == ["hosting_balance:U10:Falk"]
    assert verification["in_effect"] is True
    assert {item["status"] for item in verification["intended_findings"]} == {"resolved"}
    assert verification["season_verification"]["ok"] is True
    assert verification["season_verification"]["published_baseline_reconciles"] is True
    assert {code for row in verification["affected_teams"] for code in row["accepted_regressions"]}
    lost = {row["team"]: row["planned"]["delta"]["season"] for row in verification["affected_teams"]}
    assert lost["Falk 1"] == lost["Falk 2"] == lost["Falk 5"] == -1
    same = operator.json(
        "verify-change", "--since-revision", accepted["expected_revision"], *intended, expect=1
    )
    assert same["findings"] == verification["findings"]
    assert operator.json("lifecycle")["reconciliation"]["ok"] is True
