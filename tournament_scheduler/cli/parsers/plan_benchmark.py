"""Plan benchmark commands: freeze the facts, then judge candidates on them."""

from __future__ import annotations

import argparse


def add_plan_benchmark_parsers(plan_sub: argparse._SubParsersAction) -> None:
    benchmark = plan_sub.add_parser(
        "benchmark",
        help="Compare season plans from different planners on the same frozen facts",
    )
    commands = benchmark.add_subparsers(dest="benchmark_command", title="benchmark commands", required=True)

    freeze = commands.add_parser("freeze", help="Store the planning problem and its Stage 1/2 evidence as a new benchmark")
    freeze.add_argument("--work-dir", default=".pipeline", help="Pipeline work directory (default: .pipeline)")
    freeze.add_argument("--start-date", default=None, help="Season start (YYYY-MM-DD); defaults to the Stage 3 plan window")
    freeze.add_argument("--end-date", default=None, help="Season end (YYYY-MM-DD); defaults to the Stage 3 plan window")
    freeze.add_argument("--output-dir", required=True, help="Directory that gets one subdirectory per benchmark")
    freeze.add_argument("--json", action="store_true", help="Print the benchmark identity as JSON")

    evaluate = commands.add_parser("evaluate", help="Verify and score a candidate on a frozen benchmark")
    evaluate.add_argument("benchmark", help="Path to one benchmark directory")
    evaluate.add_argument("candidate", help="Path to a candidate.json, or a Stage 3 checkpoint with a 'plan' key")
    evaluate.add_argument("--reference", default=None, help="Another plan to compare with, such as the canonical planner's")
    evaluate.add_argument("--json", action="store_true", help="Print the result as JSON")
