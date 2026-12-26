#!/usr/bin/env python3
"""Type-check tournament_scheduler/ with a per-file error ratchet.

Calling something that does not exist, or reading an argument the parser never
sets, only fails when an operator runs that command. Pyright finds it here.

The errors that existed when this check was introduced are recorded per file in
scripts/type-error-baseline.txt. A file may never have more errors than its
recorded count, and a file that is not listed must have none.

Usage: scripts/check_types.py [--lower-baseline]
--lower-baseline records counts that have gone down; it never raises one.
Exit status is non-zero if any file has more errors than allowed.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from collections import defaultdict
from pathlib import Path

PYRIGHT = "pyright@1.1.414"
ROOT = Path(__file__).resolve().parent.parent
TARGET = "tournament_scheduler"
BASELINE_PATH = ROOT / "scripts" / "type-error-baseline.txt"


def run_pyright() -> dict[str, list[str]]:
    """Return ``{relative path: ["line: message", ...]}`` for every type error."""
    # Platform and version are pinned so the counts are the same on a laptop and in CI.
    command = [
        "npx", "--yes", PYRIGHT, "--pythonpath", sys.executable,
        "--pythonplatform", "Linux", "--pythonversion", "3.12", "--outputjson", TARGET,
    ]
    completed = subprocess.run(command, cwd=ROOT, capture_output=True, text=True, check=False)
    # 0 is clean and 1 is "errors reported"; anything else means it did not finish.
    if completed.returncode not in (0, 1):
        raise RuntimeError(f"pyright failed ({completed.returncode}): {completed.stderr or completed.stdout}")
    try:
        report = json.loads(completed.stdout)
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"pyright gave no report: {completed.stderr or completed.stdout}") from exc
    if not report["summary"]["filesAnalyzed"]:
        raise RuntimeError("pyright analyzed no files")

    errors: dict[str, list[str]] = defaultdict(list)
    for item in report["generalDiagnostics"]:
        if item["severity"] != "error":
            continue
        relative = Path(item["file"]).resolve().relative_to(ROOT).as_posix()
        line = item.get("range", {}).get("start", {}).get("line", 0) + 1
        errors[relative].append(f"{line}: {item['message'].splitlines()[0]}")
    return dict(errors)


def load_baseline() -> dict[str, int]:
    baseline: dict[str, int] = {}
    for line in BASELINE_PATH.read_text(encoding="utf-8").splitlines():
        if line.strip() and not line.startswith("#"):
            path, _, count = line.partition("\t")
            baseline[path] = int(count)
    return baseline


def lower_baseline(baseline: dict[str, int], errors: dict[str, list[str]]) -> None:
    header = [line for line in BASELINE_PATH.read_text(encoding="utf-8").splitlines() if line.startswith("#")]
    lowered = {path: min(allowed, len(errors.get(path, []))) for path, allowed in baseline.items()}
    rows = [f"{path}\t{count}" for path, count in sorted(lowered.items()) if count]
    BASELINE_PATH.write_text("\n".join([*header, *rows]) + "\n", encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Type-check with a per-file error ratchet.")
    parser.add_argument("--lower-baseline", action="store_true", help="record counts that have gone down")
    args = parser.parse_args(argv)

    baseline = load_baseline()
    try:
        errors = run_pyright()
    except (OSError, RuntimeError) as exc:
        print(f"Type check could not run: {exc}", file=sys.stderr)
        return 2

    worse = {path: found for path, found in sorted(errors.items()) if len(found) > baseline.get(path, 0)}
    improved = [path for path, allowed in baseline.items() if len(errors.get(path, [])) < allowed]
    if args.lower_baseline:
        lower_baseline(baseline, errors)
    elif improved:
        print(f"Notice: {len(improved)} file(s) have fewer type errors than recorded.")
        print("Run scripts/check_types.py --lower-baseline to keep the improvement.\n")

    if worse:
        print(f"Type check failed ({len(worse)} file(s) with new errors):")
        for path, found in worse.items():
            print(f"  {path}: {len(found)} error(s), {baseline.get(path, 0)} allowed")
            for message in found:
                print(f"    {message}")
        return 1

    total = sum(len(found) for found in errors.values())
    print(f"Type check passed ({total} recorded error(s) left to fix).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
