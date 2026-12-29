"""A small promoted U10 season where every team should play once and Kongsberg and X play twice."""

from __future__ import annotations

from pathlib import Path

from tests.test_canonical_batch_maintenance import _candidate, _promote
from tournament_scheduler.application.canonical_season_service import CanonicalSeasonService
from tournament_scheduler.infrastructure.canonical_season_store import CanonicalSeasonStore
from tournament_scheduler.season.state import canonical_state_revision, schedule_fingerprint
from tournament_scheduler.testing.reviewed_export import build_problem_from_candidate

SEASON = "2026-2027"
FIRST, SECOND, THIRD = "u10-a-20260912", "u10-b-20260920", "u10-c-20261018"


def make_season(tmp_path: Path, *waiting: str | dict) -> CanonicalSeasonService:
    """``waiting`` clubs (or full team records) have one registered team each, without a tournament."""
    candidate = _candidate()
    problem = build_problem_from_candidate(candidate)
    problem["parallel_games"] = {"U10": 2}
    problem["participation_targets_by_age_group"] = {"U10": {"before_christmas": 1, "after_christmas": 0}}
    problem["teams"].extend(
        item if isinstance(item, dict) else {"club": item, "label": f"{item}1", "age_group": "U10"} for item in waiting)
    _, root = _promote(tmp_path, candidate=candidate, problem=problem)
    return CanonicalSeasonService(root=root)


def leave_open_place(service: CanonicalSeasonService, tournament_id: str, label: str) -> None:
    """Take one team out of the stored plan, as in a season with an open place."""
    snapshot = service.load(SEASON)
    target = next(t for t in snapshot.schedule["plan"]["tournaments"] if t["id"] == tournament_id)
    target["teams"] = [team for team in target["teams"] if team["label"] != label]
    target["games"] = [game for game in target["games"] if label not in (game["home"], game["away"])]
    _store(service, snapshot)


def add_fifth_team(service: CanonicalSeasonService, tournament_id: str, club: str) -> None:
    """Put one more team in the stored plan, so that a team can leave a full tournament behind."""
    snapshot = service.load(SEASON)
    target = next(t for t in snapshot.schedule["plan"]["tournaments"] if t["id"] == tournament_id)
    target["teams"].append({"club": club, "label": f"{club}1", "age_group": "U10"})
    _store(service, snapshot)


def _store(service: CanonicalSeasonService, snapshot) -> None:
    schedule, decisions = snapshot.schedule, snapshot.decisions
    schedule["fingerprint"] = schedule["revision"] = schedule_fingerprint(schedule["plan"])
    decisions["schedule_fingerprint"] = schedule["fingerprint"]
    decisions["canonical_state_revision"] = canonical_state_revision(schedule, decisions)
    CanonicalSeasonStore(service.store.root).write(snapshot)


def files(service: CanonicalSeasonService) -> dict[Path, bytes]:
    folder = Path(service.store.root) / SEASON
    return {path: path.read_bytes() for path in sorted(folder.rglob("*")) if path.is_file()}
