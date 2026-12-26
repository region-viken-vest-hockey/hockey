#!/usr/bin/env python3
"""Validate that the repository team list is what its recorded source delivered.

The list is a complete snapshot from SharePoint or from an imported file. This stops
a hand edit, and stops an older branch from silently bringing back removed teams.
The rules live in ``tournament_scheduler/intake/registration_source.py``.
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from tournament_scheduler.intake.registration_source import (  # noqa: E402
    RegistrationSourceError,
    check_snapshot,
    check_succession,
    parse_state,
    source_of,
)

CSV_PATH = Path("inputs/registrations/registered-teams.csv")
STATE_PATH = Path("inputs/registrations/source-state.json")


def _read_git_file(ref: str, path: Path) -> bytes | None:
    result = subprocess.run(
        ["git", "show", f"{ref}:{path.as_posix()}"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, check=False
    )
    return result.stdout if result.returncode == 0 else None


def _check(base_ref: str | None) -> str:
    for path in (CSV_PATH, STATE_PATH):
        if not path.exists():
            raise RegistrationSourceError("missing_file", f"{path} does not exist")
    csv_bytes = CSV_PATH.read_bytes()
    state = parse_state(STATE_PATH.read_bytes(), name=str(STATE_PATH))
    check_snapshot(state, csv_bytes)
    base_state = _read_git_file(base_ref, STATE_PATH) if base_ref else None
    if base_ref and base_state is not None:
        base = parse_state(base_state, name=f"{base_ref}:{STATE_PATH}")
        check_succession(state, csv_bytes, base, _read_git_file(base_ref, CSV_PATH))
    source, generation = source_of(state)
    return f"{source} snapshot {generation}, {state['team_count']} teams, blob {state['csv_git_blob_sha']}"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-ref", help="Git ref with the list that this one must be able to follow")
    try:
        print(f"registration snapshot OK: {_check(parser.parse_args().base_ref)}")
    except RegistrationSourceError as exc:
        print(f"ERROR [{exc.code}]: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
