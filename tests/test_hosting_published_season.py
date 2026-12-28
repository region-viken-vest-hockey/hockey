"""A team that joins or retires after publication does not turn the booked hosts into errors."""

from __future__ import annotations

import pytest

from tournament_scheduler.hosting.published_season import mark_settled_hosting
from tournament_scheduler.participation.targets import LATE_ENTRY_KEY
from tournament_scheduler.publication.baseline import SEASON_LIFECYCLE_KEY, STATE_PROMOTED, STATE_PUBLISHED_SEALED
from tournament_scheduler.repair.adoption_guard import season_wide_audit
from tournament_scheduler.rules.catalog import annotate_findings
from tournament_scheduler.season.audit_owners import _audit_owner_evidence
from tournament_scheduler.season.finding_resolution import annotate_resolutions

RULES = ("hosting_age_group_coverage", "hosting_responsibility")


def _team(club: str, label: str = "", **extra) -> dict:
    return {"club": club, "label": label or club, "age_group": "U7", **extra}


def _late(club: str, label: str = "") -> dict:
    return _team(club, label, **{LATE_ENTRY_KEY: "2026-12-28"})


def _tournaments(*hosts: str) -> list[dict]:
    return [
        {"id": f"t{number}", "tournament_id": f"t{number}", "age_group": "U7", "host_club": host,
         "date": f"2027-01-{number + 10}", "teams": [], "games": []}
        for number, host in enumerate(hosts)
    ]


def _statuses(teams, hosts, published, state=STATE_PUBLISHED_SEALED) -> dict[str, str]:
    lifecycle = {"state": state, "published_baseline": {"tournaments": _tournaments(*published)}}
    decisions = {SEASON_LIFECYCLE_KEY: lifecycle}
    rows = hosts if isinstance(hosts[0], dict) else _tournaments(*hosts)
    plan, problem = {"tournaments": rows}, {"teams": teams, "age_groups": ["U7"]}
    _violations, findings, covered, _incomplete = _audit_owner_evidence(plan, problem, decisions)
    annotate_findings(findings)
    annotate_resolutions(findings)
    audit = season_wide_audit(
        plan=plan, findings=findings, verification={"ok": True, "violations": []}, reconciliation={"ok": True},
        covered_verifier_owners=covered,
    )
    return {row["rule_id"]: row["status"] for row in audit["checks"] if row["rule_id"] in RULES}


BIG_AND_SMALL = [_team("Jar", "Jar 1"), _team("Jar", "Jar 2"), _team("Jar", "Jar 3"), _team("Holmen")]
WITH_KONGSBERG = [*BIG_AND_SMALL, _late("Kongsberg", "Kongsberg 1"), _late("Kongsberg", "Kongsberg 2")]


def test_a_late_club_and_the_shifted_shares_are_settled():
    # Holmen has one of two tournaments. When two Kongsberg teams join, Holmen's share becomes zero.
    statuses = _statuses(WITH_KONGSBERG, ["Jar", "Holmen"], ["Jar", "Holmen"])
    assert statuses == dict.fromkeys(RULES, "accepted_exception")


def test_an_extra_home_tournament_after_publication_still_fails():
    statuses = _statuses(WITH_KONGSBERG, ["Holmen", "Holmen"], ["Jar", "Holmen"])
    assert statuses == dict.fromkeys(RULES, "finding")


@pytest.mark.parametrize("change", ["cancelled", "moved"])
def test_a_late_club_that_loses_its_published_home_tournament_still_fails(change):
    teams = [_team("Jar"), _late("Kongsberg")]
    hosts = _tournaments("Jar", "Kongsberg" if change == "cancelled" else "Jar")
    hosts[1]["cancelled"] = change == "cancelled"
    assert _statuses(teams, hosts, ["Jar", "Kongsberg"])["hosting_age_group_coverage"] == "finding"


JOINT = [*BIG_AND_SMALL[:3], _team("Kongsberg/Tønsberg"), _late("Holmen")]


def test_a_joint_registration_given_an_extra_home_tournament_still_fails():
    statuses = _statuses(JOINT, ["Kongsberg", "Tønsberg", "Holmen"], ["Kongsberg", "Jar", "Holmen"])
    assert statuses["hosting_responsibility"] == "finding"


def test_a_joint_registration_that_hosts_as_published_is_settled():
    hosts = ["Kongsberg", "Tønsberg", "Holmen"]
    assert _statuses(JOINT, hosts, hosts)["hosting_responsibility"] == "accepted_exception"


def test_a_club_that_was_there_from_the_start_still_needs_a_home_tournament():
    statuses = _statuses([_team("Jar"), _team("Holmen", "Holmen 1"), _late("Holmen", "Holmen 2")], ["Jar"], ["Jar"])
    assert statuses["hosting_age_group_coverage"] == "finding"


def test_hosting_above_the_share_still_fails_when_no_team_joined_or_retired():
    teams = [_team("Jar"), _team("Holmen")]
    assert _statuses(teams, ["Jar", "Jar"], ["Jar", "Jar"])["hosting_responsibility"] == "finding"


def test_nothing_is_settled_before_publication():
    statuses = _statuses(WITH_KONGSBERG, ["Jar", "Holmen"], ["Jar", "Holmen"], STATE_PROMOTED)
    assert statuses == dict.fromkeys(RULES, "finding")


@pytest.mark.parametrize("decisions", [None, {}])
def test_a_season_without_a_recorded_publication_is_left_alone(decisions):
    finding = {"code": "unresolved_hosting_obligation", "club": "Kongsberg", "age_group": "U7"}
    mark_settled_hosting([finding], plan={}, problem={"teams": [_late("Kongsberg")]}, decisions=decisions)
    assert finding == {"code": "unresolved_hosting_obligation", "club": "Kongsberg", "age_group": "U7"}
