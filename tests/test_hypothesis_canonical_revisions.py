"""Revision-bound properties at the public booking and export-freshness owners."""

from __future__ import annotations

import tempfile
from pathlib import Path

import pytest
from hypothesis import given, settings, strategies as st

from tournament_scheduler.application.canonical_season.store_facade import (
    SeasonStateError,
    add_banned_date,
    calendar_booking_candidates,
    calendar_booking_findings,
    canonical_state_revision,
    confirm_calendar_booking,
    load_decisions,
    load_schedule,
    mark_export_fresh,
)
from tournament_scheduler.application.canonical_season_service import CanonicalSeasonService
from tests.hypothesis_canonical_fixtures import _host_a_problem, _promote, _tournament

SEASON = "2026-2027"


def _snapshot(root):
    return load_schedule(SEASON, root=root), load_decisions(SEASON, root=root)


@given(attempt_type=st.sampled_from(["wrong_tournament", "stale_association"]))
@settings(max_examples=10, deadline=None, derandomize=True)
def test_rejected_mutations_leave_state_unchanged(attempt_type):
    """Rejection preserves active state/revision, separately retaining evidence.

    A hard-check refusal may append rejected evidence and audit history (ADR
    0005), but neither changes the effective canonical revision. An unknown
    stale event is rejected before that evidence-writing boundary and must be
    a complete no-op, including persisted freshness and association records.
    """
    with tempfile.TemporaryDirectory(prefix="hypothesis_mutation_") as tmp_dir:
        root = _promote(Path(tmp_dir), [
            _tournament("t1"),
            _tournament("t2", date_str="2026-09-19", arena="Arena B"),
        ])
        event = {"date": "2026-09-12", "start": "10:00", "end": "12:00",
                 "availability": "fixed_busy", "calendar_event": "Miniputt U10"}
        problem = _host_a_problem([event])
        candidates = calendar_booking_candidates(season=SEASON, root=root, club="A", problem=problem)
        event_fp = candidates["booking_candidates"][0]["calendar_event"]["fingerprint"]

        if attempt_type == "stale_association":
            confirm_calendar_booking(
                season=SEASON, root=root, event_fingerprint=event_fp,
                tournament_id="t1", problem=problem, note="Valid confirmation",
            )
            # The calendar no longer contains the associated event. This makes
            # the association genuinely stale without manually rewriting a
            # schedule/revision or reconstructing the owner's fingerprint.
            problem = _host_a_problem([{**event, "date": "2026-09-20"}])
            findings = calendar_booking_findings(season=SEASON, root=root, problem=problem)
            assert any(
                finding["tournament_id"] == "t1" and "event_missing" in finding["reasons"]
                for finding in findings["findings"]
            )
            tournament_id = "t1"
            error = "Unknown calendar event fingerprint"
        else:
            tournament_id = "t2"
            error = "Refusing to confirm booking for t2"

        # Capture AFTER making the association stale, immediately before the
        # real rejected facade call; setup writes are not rejection side effects.
        before_schedule, before_decisions = _snapshot(root)
        before_revision = canonical_state_revision(before_schedule, before_decisions)
        with pytest.raises(SeasonStateError, match=error):
            confirm_calendar_booking(
                season=SEASON, root=root, event_fingerprint=event_fp,
                tournament_id=tournament_id, problem=problem,
            )
        after_schedule, after_decisions = _snapshot(root)
        assert after_schedule == before_schedule
        assert canonical_state_revision(after_schedule, after_decisions) == before_revision

        if attempt_type == "stale_association":
            assert after_decisions == before_decisions
        else:
            # Assert the complete allowed difference, rather than ignoring
            # arbitrary decision changes or reimplementing revision projection.
            evidence_key = "rejected_booking_evidence"
            before_evidence = before_decisions.get(evidence_key, [])
            after_evidence = after_decisions[evidence_key]
            assert after_evidence[:-1] == before_evidence
            assert len(after_evidence) == len(before_evidence) + 1
            rejected = after_evidence[-1]
            assert rejected["tournament_id"] == "t2"
            assert rejected["canonical_state_revision"] == before_revision
            assert rejected["source_evidence_id"] == event_fp
            assert rejected["conflicts"]
            assert after_decisions["history"][:-1] == before_decisions.get("history", [])
            assert after_decisions["history"][-1]["event"] == "reject_booking_evidence"
            allowed = {evidence_key, "history", "updated_at"}
            assert {k: v for k, v in after_decisions.items() if k not in allowed} == {
                k: v for k, v in before_decisions.items() if k not in allowed
            }


@given(advance_state=st.booleans(), use_stale_revision=st.booleans())
@settings(max_examples=15, deadline=None, derandomize=True)
def test_export_freshness_revision_bound(advance_state, use_stale_revision):
    """Only the current export revision clears the persisted freshness latch."""
    with tempfile.TemporaryDirectory(prefix="hypothesis_export_") as tmp_dir:
        root = _promote(Path(tmp_dir), [_tournament("t1")])
        initial_revision = canonical_state_revision(*_snapshot(root))
        if advance_state:
            add_banned_date(
                season=SEASON, date="2027-01-15", request_id="test-advance",
                root=root, note="advance state",
            )
        current_revision = canonical_state_revision(*_snapshot(root))
        if advance_state:
            assert current_revision != initial_revision

        # Arm the latch as controlled fixture state via the canonical store,
        # not a test implementation of freshness policy. The operation under
        # test below always goes through the public facade and real owner.
        service = CanonicalSeasonService(root=root)
        snapshot = service.load(SEASON)
        decisions = dict(snapshot.decisions)
        decisions["export_state"] = {
            "status": "stale", "requires_fresh_export": True,
            "requires_fresh_audit": True,
        }
        service._commit(snapshot.with_decisions(decisions))
        before = _snapshot(root)
        assert canonical_state_revision(*before) == current_revision
        # Use a real earlier revision when available, otherwise a deliberately
        # mismatching token. Both boolean dimensions always affect the case.
        stale_revision = initial_revision if advance_state else "not-the-current-revision"
        expected_revision = stale_revision if use_stale_revision else current_revision
        result = mark_export_fresh(
            season=SEASON, root=root, expected_revision=expected_revision,
            actor="tester", note="revision-bound property",
        )
        after = _snapshot(root)
        assert result["canonical_state_revision"] == current_revision
        assert canonical_state_revision(*after) == current_revision
        if use_stale_revision:
            assert result["cleared"] is False
            assert result["reason"] == "canonical_state_advanced_after_export"
            assert after == before
            assert after[1]["export_state"]["requires_fresh_export"] is True
            # A stale attempt must not poison the subsequent current export.
            result = mark_export_fresh(
                season=SEASON, root=root, expected_revision=current_revision,
                actor="tester", note="current export after stale attempt",
            )
            after = _snapshot(root)

        assert result["cleared"] is True
        assert result["canonical_state_revision"] == current_revision
        assert result["committed_canonical_state_revision"] == current_revision
        assert canonical_state_revision(*after) == current_revision
        assert after[0]["plan"] == before[0]["plan"]
        assert after[1]["decisions"] == before[1]["decisions"]
        assert after[1]["export_state"]["status"] == "fresh"
        assert after[1]["export_state"]["requires_fresh_export"] is False
        assert after[1]["export_state"]["fresh_canonical_revision"] == current_revision
        assert after[1]["export_state"]["requires_fresh_audit"] is True
