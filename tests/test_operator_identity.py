"""Who made a change is stored in a public repository, so it is never an email address."""

from __future__ import annotations


import pytest

from tournament_scheduler.application.canonical_season.shared import _append_decision_history
from tournament_scheduler.season.operator_identity import operator_identity, public_guest_slot


@pytest.fixture(autouse=True)
def _no_operator(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("RVV_OPERATOR", "USER", "USERNAME"):
        monkeypatch.delenv(name, raising=False)


def test_a_user_name_is_kept_and_an_address_is_not(monkeypatch: pytest.MonkeyPatch) -> None:
    assert operator_identity("testine") == "testine"
    assert operator_identity("testine@example.com") == "operator"
    assert operator_identity(None) == "operator"
    monkeypatch.setenv("RVV_OPERATOR", "testine@example.com")
    assert operator_identity(None) == "operator"


def test_the_decision_history_stores_no_address() -> None:
    decisions: dict = {}
    _append_decision_history(decisions, event="approve", tournament_id="rvv-1", actor="testine@example.com", now="now")
    assert decisions["history"][0]["actor"] == "operator"


def test_a_guest_reservation_is_exported_without_the_address_of_who_made_it() -> None:
    record = {"id": "guest:rvv-1:1", "status": "open", "reserved_by": "testine@example.com", "filled_by": None}
    assert public_guest_slot(record) == {**record, "reserved_by": "operator"}


def test_the_audit_evidence_holds_no_address() -> None:
    from tournament_scheduler.pipeline.audit_context import _collect_plan_audit_facts

    slot = {"id": "guest:rvv-1:1", "status": "open", "reserved_by": "testine@example.com"}
    tournament = {"id": "rvv-1", "date": "2026-11-14", "age_group": "U10", "teams": [], "guest_slots": [slot]}
    plan = {"tournaments": [tournament]}
    facts = _collect_plan_audit_facts(plan_dict=plan, config_checkpoint=None, verification_problem=None)
    assert facts["guest_reservations"][0]["slots"] == [{**slot, "reserved_by": "operator"}]
