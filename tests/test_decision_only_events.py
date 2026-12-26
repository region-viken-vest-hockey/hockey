"""A sealed season must be able to replay every history event that the code records."""

from __future__ import annotations

import ast
from pathlib import Path

from tests.test_follow_calendar import SEASON, _event, _seal, _write
from tournament_scheduler.application.canonical_season.calendars.completeness import calendar_completeness_audit
from tournament_scheduler.application.canonical_season.calendars.event_reviews import review_calendar_event
from tournament_scheduler.application.canonical_season_service import CanonicalSeasonService
from tournament_scheduler.publication.mutation_history import PublishedMutationHistoryError, replay_recorded_mutations

# Refused on a sealed season, so its history never holds one after the seal.
_REFUSED_WHEN_SEALED = {"normalize_placements"}


def _recorded_events() -> set[str]:
    names: set[str] = set()
    for path in (Path(__file__).parents[1] / "tournament_scheduler").rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if not (isinstance(node, ast.Call) and getattr(node.func, "id", "") == "_append_decision_history"):
                continue
            for keyword in node.keywords:
                if keyword.arg != "event":
                    continue
                value = keyword.value
                parts = [value.body, value.orelse] if isinstance(value, ast.IfExp) else [value]
                names |= {part.value for part in parts if isinstance(part, ast.Constant)}
    return names


def test_replay_knows_every_event_that_is_recorded() -> None:
    recorded = _recorded_events()
    assert {"move", "refresh_calendar_evidence", "review_calendar_event", "withdraw_calendar_event_review"} <= recorded
    unknown = set()
    for name in recorded - _REFUSED_WHEN_SEALED:
        try:
            replay_recorded_mutations({}, [{"event": name}])
        except PublishedMutationHistoryError as exc:
            if "unknown canonical history event" in str(exc):
                unknown.add(name)
    assert unknown == set()


def test_a_reviewed_calendar_event_does_not_block_a_sealed_season(tmp_path) -> None:
    root = _write(tmp_path / "season", [_event("16:00", "18:00", "U12 turnering")])
    _seal(root)
    service = CanonicalSeasonService(root=root)
    (event,) = calendar_completeness_audit(service, season=SEASON)["events"]
    for withdraw in (False, True):
        review_calendar_event(
            service, season=SEASON, event_fingerprint=event["event_fingerprint"], reason="Klubbens egen cup",
            actor="tester", withdraw=withdraw,
        )
        service._assert_published_sealed_reconciliation(service.load(SEASON), action="test")
