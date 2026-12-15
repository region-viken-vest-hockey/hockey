"""The documented late-registered-team workflow must match the CLI's apply contract."""

from __future__ import annotations

import argparse
import re
from pathlib import Path

from tournament_scheduler.cli.season_registered_team_command import add_registered_team_parser

DOC = Path(__file__).resolve().parents[1] / ".agents/commands/rvv-miniputt/team-management.md"


def _apply_command() -> str:
    text = DOC.read_text(encoding="utf-8")
    match = re.search(r"```bash\n(.*?)```", text.split("## Late-registered team", 1)[1], re.S)
    assert match, "late-registered team section must contain a bash block"
    joined = match.group(1).replace("\\\n", " ")
    lines = [ln for ln in joined.splitlines() if "add-registered-team" in ln and "--apply" in ln]
    assert len(lines) == 1, "documented workflow must show exactly one apply command"
    return lines[0]


def test_documented_apply_command_passes_every_flag_the_cli_requires_for_apply() -> None:
    root = argparse.ArgumentParser()
    sub = root.add_subparsers()
    add_registered_team_parser(sub)
    parser = sub.choices["add-registered-team"]
    required = {
        opt for action in parser._actions if "required for --apply" in (action.help or "") for opt in action.option_strings
    }
    assert {"--expected-revision", "--expected-registration-fingerprint"} <= required
    documented = set(re.findall(r"--[a-z][a-z-]*", _apply_command()))
    assert required <= documented, f"documented apply command lacks {sorted(required - documented)}"
