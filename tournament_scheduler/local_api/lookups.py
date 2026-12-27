"""Read-only season lookups offered to ``operate``, each one an existing canonical query.

They answer "what applies, what is booked, what could we do instead". None of them writes,
ranks by a rule of its own or needs a writable season, so they also work on a sealed one.
"""

from __future__ import annotations

from datetime import date as _date
from typing import Any, Callable

from tournament_scheduler.application.canonical_season.change_history import change_history
from tournament_scheduler.application.canonical_season.move_search import search_tournament_moves
from tournament_scheduler.application.canonical_season.request_preview import preview_request
from tournament_scheduler.application.canonical_season.shortage_search import search_shortage_changes
from tournament_scheduler.application.canonical_season_service import CanonicalSeasonService
from tournament_scheduler.booking.completed_follow_up import without_completed_follow_up

from .contracts import ApiError, ErrorCode
from .usecases import season_error

#: The answer per tournament. The full evidence for one tournament is in ``tournament_inspection``.
_BOOKING_FIELDS = (
    "tournament_id", "date", "start_time", "arena", "host_club", "age_group", "status", "needs_attention",
    "conflict", "stale_reasons", "follow_up_reasons",
)
MAX_REPLACEMENTS = 5


class SeasonLookups:
    def __init__(self, service: CanonicalSeasonService) -> None:
        self._service = service

    @staticmethod
    def _read(query: Callable[[], dict[str, Any]]) -> dict[str, Any]:
        try:
            return query()
        except ValueError as exc:  # an unknown id or an out-of-bounds scope
            raise ApiError(400, ErrorCode.BAD_REQUEST, str(exc)) from exc
        except Exception as exc:
            raise season_error(exc) from exc

    def constraints(self, season: str, team: str | None = None, tournament_id: str | None = None,
                    date: str | None = None) -> dict[str, Any]:
        return self._read(lambda: self._service.constraint_inspection(
            season=season, team=team, tournament_id=tournament_id, date=date))

    def booking_status(self, season: str, host_club: str | None = None) -> dict[str, Any]:
        report = self._read(lambda: without_completed_follow_up(
            self._service.booking_status_report(season=season, host_club=host_club), _date.today()) or {})
        return {
            "season": season, "canonical_state_revision": report["canonical_state_revision"], "host_club": host_club,
            "counts": report["counts"],
            "tournaments": [{field: row.get(field) for field in _BOOKING_FIELDS} for row in report["tournaments"]],
        }

    def change_history(self, season: str, team: str | None = None, tournament_id: str | None = None,
                       open_only: bool = False, limit: int = 20) -> dict[str, Any]:
        return self._read(lambda: change_history(
            self._service, season=season, team=team, tournament_id=tournament_id, open_only=open_only, limit=limit))

    def move_candidates(self, season: str, tournament_ids: list[str]) -> dict[str, Any]:
        return self._read(lambda: search_tournament_moves(
            self._service, season=season, tournament_ids=tournament_ids, as_of=_date.today()))

    def replacement_candidates(self, season: str, tournament_id: str, replace_team_label: str,
                               legal_only: bool = True) -> dict[str, Any]:
        return self._read(lambda: self._service.replacement_candidates(
            season=season, tournament_id=tournament_id, replace_team_label=replace_team_label, legal_only=legal_only,
            limit=MAX_REPLACEMENTS))

    def shortage_candidates(self, season: str, club: str | None = None, age_group: str | None = None,
                            skip_tournament_ids: list[str] | None = None) -> dict[str, Any]:
        return self._read(lambda: search_shortage_changes(
            self._service, season=season, club=club, age_group=age_group,
            skip_tournament_ids=skip_tournament_ids or ()))

    def request_preview(self, season: str, type: str, teams: list[dict[str, Any]] | None = None,
                        date_from: str | None = None, date_to: str | None = None, min_days: int | None = None,
                        arena: str | None = None) -> dict[str, Any]:
        return self._read(lambda: preview_request(
            self._service, season=season, type=type, teams=teams or (), date_from=date_from, date_to=date_to,
            min_days=min_days, arena=arena))
