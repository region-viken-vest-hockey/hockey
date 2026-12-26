"""Compare season plans from different planners on the same frozen facts.

``freeze_benchmark`` stores the planning problem with the source evidence it was built from, in a
directory named by the content. New facts therefore give a new benchmark and never change an old
one. ``evaluate_benchmark`` judges a candidate with the canonical verifier and scorer, and says
when the rules are no longer those the benchmark was frozen with.

This is an experiment beside the season: nothing here plans, repairs, or writes season state.
"""

from __future__ import annotations

import hashlib
import json
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping

from tournament_scheduler.planning.contract import (
    candidate_content_fingerprint,
    extract_candidate,
    score_candidate,
    verify_candidate,
)
from tournament_scheduler.scoring.quality_objectives import (
    compare_quality_scores,
    quality_objective_vector,
    with_unresolved_obligations_count,
)

from .evaluator_identity import changed_modules, evaluator_fingerprint, evaluator_modules

SCHEMA_VERSION = 1
MANIFEST, PROBLEM, EVIDENCE = "benchmark.json", "planning_problem.json", "source_evidence.json"


class BenchmarkError(ValueError):
    """The benchmark cannot be used as it is."""


@dataclass(frozen=True)
class Benchmark:
    path: Path
    manifest: Mapping[str, Any]
    problem: dict[str, Any]

    @property
    def benchmark_id(self) -> str:
        return str(self.manifest["benchmark_id"])


def _fingerprint(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()


def _identity(problem: str, evidence: str, evaluator: str) -> str:
    return "bm-" + _fingerprint([SCHEMA_VERSION, problem, evidence, evaluator])[:16]


def freeze_benchmark(problem: Mapping[str, Any], evidence: Mapping[str, Any], output_dir: str | Path) -> Benchmark:
    """Store the facts under ``output_dir/<benchmark id>``; the same facts give the stored benchmark back."""
    # As JSON, because that is what will be read back and judged.
    documents = {PROBLEM: json.loads(json.dumps(problem)), EVIDENCE: json.loads(json.dumps(evidence))}
    modules = evaluator_modules()
    fingerprints = {name: _fingerprint(value) for name, value in documents.items()}
    evaluator = evaluator_fingerprint(modules)
    benchmark_id = _identity(fingerprints[PROBLEM], fingerprints[EVIDENCE], evaluator)
    target = Path(output_dir) / benchmark_id
    if (target / MANIFEST).exists():
        return load_benchmark(target)
    manifest = {
        "schema_version": SCHEMA_VERSION, "benchmark_id": benchmark_id,
        "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "problem_fingerprint": fingerprints[PROBLEM], "evidence_fingerprint": fingerprints[EVIDENCE],
        "evaluator_fingerprint": evaluator, "evaluator_modules": modules,
    }
    target.mkdir(parents=True, exist_ok=True)
    # The manifest comes last: without it, an interrupted freeze is not a benchmark.
    for name, value in {**documents, MANIFEST: manifest}.items():
        (target / name).write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return load_benchmark(target)


def load_benchmark(path: str | Path) -> Benchmark:
    """Read a benchmark and refuse one whose facts were edited after it was frozen."""
    path = Path(path)
    try:
        manifest, problem, evidence = (
            json.loads((path / name).read_text(encoding="utf-8")) for name in (MANIFEST, PROBLEM, EVIDENCE))
    except (OSError, json.JSONDecodeError) as exc:
        raise BenchmarkError(f"{path} is not a complete benchmark: {exc}") from exc
    if not isinstance(manifest, dict) or manifest.get("schema_version") != SCHEMA_VERSION:
        raise BenchmarkError(f"{path / MANIFEST} has an unsupported format")
    for name, field, value in ((PROBLEM, "problem_fingerprint", problem), (EVIDENCE, "evidence_fingerprint", evidence)):
        if _fingerprint(value) != manifest.get(field):
            raise BenchmarkError(f"{path / name} was changed after the benchmark was frozen; freeze a new benchmark instead")
    modules = manifest.get("evaluator_modules") or {}
    evaluator = evaluator_fingerprint(modules)
    expected = _identity(manifest["problem_fingerprint"], manifest["evidence_fingerprint"], evaluator)
    if evaluator != manifest.get("evaluator_fingerprint") or expected != manifest.get("benchmark_id"):
        raise BenchmarkError(f"{path / MANIFEST} was changed after the benchmark was frozen")
    return Benchmark(path, manifest, problem)


def evaluate_benchmark(benchmark: Benchmark, candidate: Mapping[str, Any],
                       reference: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Judge one candidate, and compare it with ``reference`` (such as the canonical plan) if given."""
    plan = extract_candidate(dict(candidate))
    judged, score = _judge(benchmark, plan)
    current = evaluator_modules()
    changed = changed_modules(benchmark.manifest["evaluator_modules"], current)
    result: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION, "benchmark_id": benchmark.benchmark_id,
        "problem_fingerprint": benchmark.manifest["problem_fingerprint"],
        "evaluator": {
            "fingerprint": evaluator_fingerprint(current), "frozen": benchmark.manifest["evaluator_fingerprint"],
            "same_as_frozen": not changed, "changed_modules": changed,
        },
        "candidate": judged,
    }
    if reference is not None:
        other = extract_candidate(dict(reference))
        other_judged, other_score = _judge(benchmark, other)
        ours, theirs = _placements(plan), _placements(other)
        result["reference"] = other_judged
        result["comparison"] = {
            **compare_quality_scores(other_score, score),
            # A plan that mostly repeats the reference says little about an independent planner.
            "identical_tournaments": sum((ours & theirs).values()), "candidate_tournaments": sum(ours.values()),
        }
    return result


def _judge(benchmark: Benchmark, plan: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    verdict = verify_candidate(plan, benchmark.problem)
    score = with_unresolved_obligations_count(score_candidate(plan, problem=benchmark.problem))
    codes = Counter(str(violation.get("code")) for violation in verdict["violations"])
    return {
        "fingerprint": candidate_content_fingerprint(plan), "ok": bool(verdict["ok"]),
        "violations": dict(sorted(codes.items())), "skipped_checks": verdict["skipped"],
        "quality": quality_objective_vector(score),
    }, score


def _placements(plan: Mapping[str, Any]) -> Counter[tuple[Any, ...]]:
    return Counter(
        (t.get("date"), t.get("start_time"), t.get("arena"), t.get("age_group"),
         frozenset((team.get("club"), team.get("label")) for team in t.get("teams") or []))
        for t in plan.get("tournaments") or [] if not t.get("cancelled"))
