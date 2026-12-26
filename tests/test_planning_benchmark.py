"""Comparing plans on frozen facts: a stable identity, the canonical judgement, explicit rule changes."""

from __future__ import annotations

import copy
import json

import pytest

from tests.test_season_state import _candidate, _stage_plan
from tournament_scheduler.application import planning_benchmark
from tournament_scheduler.application.evaluator_identity import changed_modules, evaluator_modules
from tournament_scheduler.application.planning_benchmark import (
    BenchmarkError,
    evaluate_benchmark,
    freeze_benchmark,
    load_benchmark,
)
from tournament_scheduler.cli.rvv_cli import main
from tournament_scheduler.pipeline.state import PipelineState, StageName
from tournament_scheduler.planning.contract import extract_candidate, score_candidate, verify_candidate

PROBLEM = {"schema_version": 1, "start_date": "2027-09-01", "end_date": "2028-04-30", "teams": []}
EVIDENCE = {"config": {"age_groups": ["U10"]}, "scraping": {"clubs": {}}}


@pytest.fixture
def benchmark(tmp_path):
    return freeze_benchmark(PROBLEM, EVIDENCE, tmp_path)


def test_new_facts_give_a_new_benchmark_and_never_change_an_old_one(benchmark, tmp_path):
    files = {p: p.read_bytes() for p in benchmark.path.iterdir()}
    assert freeze_benchmark(PROBLEM, EVIDENCE, tmp_path).benchmark_id == benchmark.benchmark_id
    for problem, evidence in (({**PROBLEM, "end_date": "2028-03-31"}, EVIDENCE), (PROBLEM, {**EVIDENCE, "scraping": None})):
        assert freeze_benchmark(problem, evidence, tmp_path).benchmark_id != benchmark.benchmark_id
    assert {p: p.read_bytes() for p in benchmark.path.iterdir()} == files
    assert len(list(tmp_path.iterdir())) == 3


@pytest.mark.parametrize("name", ["planning_problem.json", "source_evidence.json", "benchmark.json"])
def test_edited_facts_are_refused(benchmark, name):
    path = benchmark.path / name
    value = json.loads(path.read_text(encoding="utf-8"))
    value["evaluator_modules" if name == "benchmark.json" else "extra"] = {"changed": "yes"}
    path.write_text(json.dumps(value), encoding="utf-8")
    with pytest.raises(BenchmarkError, match="was changed after the benchmark was frozen"):
        load_benchmark(benchmark.path)


def test_an_interrupted_freeze_is_not_a_benchmark(benchmark):
    (benchmark.path / "benchmark.json").unlink()
    with pytest.raises(BenchmarkError, match="not a complete benchmark"):
        load_benchmark(benchmark.path)


def test_the_judgement_is_the_canonical_one(benchmark):
    candidate = extract_candidate(_candidate())
    result = evaluate_benchmark(benchmark, candidate)
    verdict = verify_candidate(candidate, PROBLEM)
    assert result["candidate"]["ok"] is verdict["ok"]
    assert sum(result["candidate"]["violations"].values()) == len(verdict["violations"])
    assert set(result["candidate"]["violations"]) == {v["code"] for v in verdict["violations"]}
    score = score_candidate(candidate, problem=PROBLEM)
    assert result["candidate"]["quality"]["hosting_spread"] == score["hosting"]["spread"]
    assert result["evaluator"]["same_as_frozen"] is True
    assert "comparison" not in result


def test_a_copy_of_the_reference_is_visible(benchmark):
    reference = extract_candidate(_candidate())
    copied = evaluate_benchmark(benchmark, copy.deepcopy(reference), reference)["comparison"]
    assert copied["identical_tournaments"] == copied["candidate_tournaments"] == len(reference["tournaments"])
    assert copied["regressions"] == []
    moved = copy.deepcopy(reference)
    for tournament in moved["tournaments"]:
        tournament["date"] = "2027-10-10"
    assert evaluate_benchmark(benchmark, moved, reference)["comparison"]["identical_tournaments"] == 0


def test_changed_rules_are_named(benchmark, monkeypatch):
    changed = {**evaluator_modules(), "tournament_scheduler.planning.contract": "another version"}
    monkeypatch.setattr(planning_benchmark, "evaluator_modules", lambda: changed)
    evaluator = evaluate_benchmark(benchmark, _candidate())["evaluator"]
    assert evaluator["same_as_frozen"] is False
    assert evaluator["changed_modules"] == ["tournament_scheduler.planning.contract"]
    assert evaluator["fingerprint"] != evaluator["frozen"]


def test_the_rules_include_late_imports_but_not_reports_or_storage(tmp_path):
    names = set(evaluator_modules())
    assert {"tournament_scheduler.planning.contract", "tournament_scheduler.hosting.coverage",
            "tournament_scheduler.participation.temporal_coverage", "tournament_scheduler.shape.effective_shape"} <= names
    assert not [name for name in names if name.split(".")[1] in ("cli", "html", "infrastructure", "pipeline")]
    assert changed_modules({"a": "1", "b": "1"}, {"a": "2", "c": "1"}) == ["a", "b", "c"]


def test_freeze_and_evaluate_from_the_command_line(tmp_path, capsys):
    work = tmp_path / "work"
    state = PipelineState(work)
    _stage_plan(state)
    if not state.read_stage(StageName.CONFIG):
        state.write_stage(StageName.CONFIG, {"teams": [], "age_groups": {}})
    before = {p: p.read_bytes() for p in work.rglob("*") if p.is_file()}
    window = ["--start-date", "2026-09-01", "--end-date", "2027-04-30"]
    assert main(["plan", "benchmark", "freeze", "--work-dir", str(work), "--output-dir", str(tmp_path / "bm"),
                 "--json", *window]) == 0
    frozen = json.loads(capsys.readouterr().out)
    plan = tmp_path / "candidate.json"
    plan.write_text(json.dumps(_candidate()), encoding="utf-8")
    code = main(["plan", "benchmark", "evaluate", frozen["path"], str(plan), "--reference", str(plan), "--json"])
    result = json.loads(capsys.readouterr().out)
    assert result["benchmark_id"] == frozen["benchmark_id"]
    assert code == (0 if result["candidate"]["ok"] else 1)
    main(["plan", "benchmark", "evaluate", frozen["path"], str(plan), "--reference", str(plan)])
    assert "Like turneringer: " in capsys.readouterr().out
    assert main(["plan", "benchmark", "evaluate", str(tmp_path), str(plan)]) == 1
    assert {p: p.read_bytes() for p in work.rglob("*") if p.is_file()} == before
