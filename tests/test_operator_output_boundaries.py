"""Operator-facing outputs that were silently lost at a type boundary.

Each case passed a value of the wrong shape into code that swallows errors, so
the run looked fine while its review text, debug copy or export file was missing.
"""

from __future__ import annotations

import json
from datetime import date

import pytest

from tournament_scheduler.application.destinations.local_destination import LocalDestination
from tournament_scheduler.cli import plan_critic
from tournament_scheduler.cli.pipeline_orchestrator.judgment import _decoded_plan
from tournament_scheduler.cli.pipeline_orchestrator.stage3_optimize_core import _build_mid_planning_critic_hints
from tournament_scheduler.cli.pipeline_orchestrator.run_command_interactive import _render_decision_payload
from tournament_scheduler.models import SeasonPlan, Team, Tournament
from tournament_scheduler.pipeline.state import PipelineState, StageName
from tournament_scheduler.pipeline.verdict_workflow import VerdictWorkflow
from tournament_scheduler.serialization.season_plan import season_plan_to_dict


def _plan() -> SeasonPlan:
    tournament = Tournament(
        id="t1",
        date=date(2026, 10, 3),
        arena="Jarhallen",
        age_group="U10",
        teams=[Team("Jar", "Jar 1", "U10")],
        games=[],
        host_club="Jar",
    )
    return SeasonPlan(tournaments=[tournament], start_date=date(2026, 9, 1), end_date=date(2027, 4, 1))


def test_plan_critic_reads_the_serialized_plan_of_a_checkpoint(monkeypatch) -> None:
    seen: list[object] = []

    def critic(plan: object) -> list[str]:
        seen.append(plan)
        return ["for få kamper"]

    monkeypatch.setattr(plan_critic, "generate_critic_summary", critic)
    hints = _build_mid_planning_critic_hints({"plan": season_plan_to_dict(_plan())}, 1, lambda _message: None)

    assert hints["issues"] == ["for få kamper"]
    assert isinstance(seen[0], SeasonPlan)
    assert [t.id for t in seen[0].tournaments] == ["t1"]


def test_an_already_decoded_plan_is_reviewed_as_is() -> None:
    plan = _plan()
    assert _decoded_plan(plan) is plan


def test_pending_decision_is_copied_beside_the_run_logs(tmp_path, capsys) -> None:
    assert _render_decision_payload({"capability": "adoption"}, str(tmp_path)) == 2

    copies = list(tmp_path.rglob("decision_context.json"))
    assert [json.loads(path.read_text(encoding="utf-8")) for path in copies] == [{"capability": "adoption"}]
    assert json.loads(capsys.readouterr().out) == {"capability": "adoption"}


@pytest.mark.parametrize("name", ["plan.csv", "plan.html", "plan.ics", "plan.xlsx"])
def test_local_export_writes_text_and_binary_files_unchanged(tmp_path, name) -> None:
    content = "Tønsberg;Jar\n".encode()
    result = LocalDestination(tmp_path).write_export_bundle({name: content}, tmp_path)

    assert result.failed_artifacts == ()
    assert (tmp_path / name).read_bytes() == content


def test_writing_a_plan_with_a_log_entry_keeps_the_plan(tmp_path) -> None:
    state = PipelineState(str(tmp_path))
    workflow = VerdictWorkflow(state)
    workflow.write_plan(_plan(), log_entry="flyttet t1")

    assert [t.id for t in workflow.load_plan().tournaments] == ["t1"]
    assert (state.read_stage(StageName.PLANNING) or {})["log"] == "flyttet t1"
