"""An unplaced tournament from the planning of a published season asks for nothing."""

from __future__ import annotations

import pytest

from tournament_scheduler.models import SeasonPlan
from tournament_scheduler.pipeline.stage4_helpers import build_tournament_placement_entries
from tournament_scheduler.placement.planning_leftovers import (
    PLANNING_LEFTOVER_KEY,
    PLANNING_LEFTOVER_REASON_CODE,
    RECORDED_BY_KEY,
    RECORDED_BY_PLANNER,
    project_season_phase,
)
from tournament_scheduler.planning.derived_state import publication_readiness_with_plan_placements
from tournament_scheduler.publication.baseline import SEASON_LIFECYCLE_KEY, STATE_PROMOTED, STATE_PUBLISHED_SEALED
from tournament_scheduler.repair.adoption_guard import season_wide_audit
from tournament_scheduler.rules.catalog import annotate_findings
from tournament_scheduler.rules.obligations import tournament_placement_rule
from tournament_scheduler.season.finding_resolution import (
    HISTORICAL_PLANNING_DEVIATION,
    annotate_resolutions,
    classify_finding_resolution,
    is_blocking_finding,
)
from tournament_scheduler.season.unplaced_findings import _unplaced_findings

NEVER_PUBLISHED = {
    "id": "unplaced_placement:U11:2027-02-20:1", "age_group": "U11", "date": "2027-02-20",
    "responsible_host": "Jar", "source_tournament_id": "rvv-0148",
}
LOST_ITS_ICE = {
    "id": "unplaced_placement:U10:2027-02-27:1", "age_group": "U10", "date": "2027-02-27",
    "responsible_host": "Jar", "source_tournament_id": "rvv-0200",
}
FROM_THE_PLANNER = {
    "id": "unplaced_placement:U9:2027-03-06:1", "age_group": "U9", "date": "2027-03-06",
    RECORDED_BY_KEY: RECORDED_BY_PLANNER,
}
OF_UNKNOWN_ORIGIN = {"id": "unplaced_placement:U8:2027-03-07:1", "age_group": "U8", "date": "2027-03-07"}
ALL = [NEVER_PUBLISHED, LOST_ITS_ICE, FROM_THE_PLANNER, OF_UNKNOWN_ORIGIN]


def _decisions(state: str = STATE_PUBLISHED_SEALED, **record) -> dict:
    # The tournament was in the first publication only, so the whole history counts.
    first = {"publication_id": "first", "tournaments": [{"tournament_id": "rvv-0200"}]}
    latest = {"publication_id": "latest", "tournaments": [{"tournament_id": "rvv-0001"}]}
    lifecycle = {"state": state, "published_baseline": latest, "publication_history": [first, latest], **record}
    return {SEASON_LIFECYCLE_KEY: lifecycle}


def _marked(decisions: dict, obligations: list[dict] = ALL) -> dict:
    plan = {"unresolved_tournament_placements": [dict(entry) for entry in obligations]}
    project_season_phase(plan, decisions)
    return plan


def _leftover_ids(plan: dict) -> set[str]:
    return {entry["id"] for entry in plan["unresolved_tournament_placements"] if entry.get(PLANNING_LEFTOVER_KEY)}


def test_only_tournaments_that_never_were_published_are_leftovers():
    plan = _marked(_decisions())
    assert _leftover_ids(plan) == {NEVER_PUBLISHED["id"], FROM_THE_PLANNER["id"]}
    # Marked, not removed: hosting shares still count every obligation.
    assert len(plan["unresolved_tournament_placements"]) == len(ALL)


@pytest.mark.parametrize(
    "decisions",
    [
        {},
        _decisions(STATE_PROMOTED),
        _decisions(published_baseline=None, publication_history=[]),
    ],
    ids=["no season", "still planning or reopened", "no recorded publication"],
)
def test_nothing_is_a_leftover_without_a_recorded_publication(decisions):
    assert _leftover_ids(_marked(decisions)) == set()


def test_a_mark_is_worked_out_again_for_every_export():
    plan = _marked(_decisions())
    project_season_phase(plan, _decisions(STATE_PROMOTED))
    assert _leftover_ids(plan) == set()


def test_a_tournament_the_first_publication_left_out_counts_as_published():
    omitted = {"migration": {"publication_omissions": [{"tournament_id": "rvv-0148"}]}}
    plan = _marked(_decisions(published_baseline=omitted), [NEVER_PUBLISHED])
    assert _leftover_ids(plan) == set()


def test_the_manual_page_and_the_rules_report_list_only_open_placements():
    plan = SeasonPlan(unresolved_tournament_placements=_marked(_decisions())["unresolved_tournament_placements"])
    assert {row["finding_id"] for row in build_tournament_placement_entries(plan)} == {
        LOST_ITS_ICE["id"], OF_UNKNOWN_ORIGIN["id"],
    }
    assert tournament_placement_rule(plan)["status"].startswith("2 uløst")


def test_leftovers_do_not_ask_for_review_but_lost_ice_does():
    verified = {"violations": [], "skipped": []}
    readiness = publication_readiness_with_plan_placements(verified, _marked(_decisions(), [NEVER_PUBLISHED]))
    assert readiness["status"] == "PUBLISHABLE"
    assert readiness["informational_reasons"] == [{"code": PLANNING_LEFTOVER_REASON_CODE, "count": 1}]

    readiness = publication_readiness_with_plan_placements(
        verified, _marked(_decisions(), [NEVER_PUBLISHED, LOST_ITS_ICE])
    )
    assert readiness["status"] == "REVIEW_REQUIRED"
    assert readiness["reasons"] == [{"code": "tournament_placement_shortfall", "count": 1}]


def test_season_findings_keep_a_leftover_without_blocking():
    findings = _unplaced_findings(
        {"unresolved_tournament_placements": [NEVER_PUBLISHED, LOST_ITS_ICE]}, decisions=_decisions()
    )
    leftover, lost = findings
    assert classify_finding_resolution(leftover)["status"] == HISTORICAL_PLANNING_DEVIATION
    assert not is_blocking_finding(leftover)
    assert is_blocking_finding(lost)


@pytest.mark.parametrize(("state", "code_is_a_reason"), [(STATE_PROMOTED, True), (STATE_PUBLISHED_SEALED, False)])
def test_planning_quality_asks_for_review_only_until_the_season_is_published(state, code_is_a_reason):
    verified = {
        "violations": [],
        "hosting_balance_imbalances": [{"club": "Jar", "age_group": "U10"}],
        "participation_deviations": [{"direction": "over_target", "team": "Jar 1"}],
    }
    codes = {"hosting_balance_imbalances", "participation_target_deviation"}
    readiness = publication_readiness_with_plan_placements(verified, _marked(_decisions(state), []))
    assert {row["code"] for row in readiness["reasons"]} == (codes if code_is_a_reason else set())
    assert {row["code"] for row in readiness["informational_reasons"]} == (set() if code_is_a_reason else codes)
    assert readiness["publishable"] is not code_is_a_reason


def test_a_published_season_still_asks_for_missing_hosts_and_unconfirmed_ice():
    verified = {
        "violations": [],
        "hosting_balance_imbalances": [{"club": "Jar", "age_group": "U10"}],
        "unresolved_hosting_obligations": [{"club": "Jar", "age_group": "U10"}],
        "manual_calendar_placements": [{"tournament_id": "rvv-0001", "date": "2027-02-20"}],
    }
    readiness = publication_readiness_with_plan_placements(verified, _marked(_decisions(), []))
    assert readiness["status"] == "REVIEW_REQUIRED"
    assert {row["code"] for row in readiness["reasons"]} == {"unresolved_hosting", "manual_calendar_placements"}


def test_a_published_season_with_a_hard_violation_stays_invalid():
    readiness = publication_readiness_with_plan_placements({"violations": [{"code": "x"}]}, _marked(_decisions()))
    assert readiness["status"] == "INVALID"


@pytest.mark.parametrize(
    ("obligations", "status"),
    [([NEVER_PUBLISHED], "accepted_exception"), ([NEVER_PUBLISHED, LOST_ITS_ICE], "finding")],
    ids=["only a leftover", "a leftover and lost ice"],
)
def test_a_leftover_does_not_hide_lost_ice_in_the_season_audit(obligations, status):
    findings = _unplaced_findings({"unresolved_tournament_placements": obligations}, decisions=_decisions())
    annotate_findings(findings)
    annotate_resolutions(findings)
    audit = season_wide_audit(
        plan={"tournaments": []}, findings=findings, verification={"ok": True, "violations": []},
        reconciliation={"ok": True},
    )
    (check,) = [row for row in audit["checks"] if row["rule_id"] == "tournament_placement_obligation"]
    assert check["status"] == status
