"""Exact MCP input contracts; domain validation remains in OperatorIntent."""
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from tournament_scheduler.application.canonical_season.move_search import MAX_SCOPE_TOURNAMENTS
from tournament_scheduler.local_api.contracts import DURABLE_ID, REQUEST_ID, SEASON_ID

SeasonId = Annotated[str, StringConstraints(pattern=SEASON_ID.pattern, max_length=40)]
TournamentId = Annotated[str, StringConstraints(pattern=DURABLE_ID.pattern, max_length=96)]
RequestId = Annotated[str, StringConstraints(pattern=REQUEST_ID.pattern, max_length=64)]

Text = Annotated[str, StringConstraints(min_length=1, max_length=100)]
Day = Annotated[str, StringConstraints(pattern=r"^\d{4}-\d{2}-\d{2}$")]


class ToolInput(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class SeasonInput(ToolInput):
    season: SeasonId


class TournamentInput(SeasonInput):
    tournament_id: TournamentId


class MoveInput(TournamentInput):
    request_id: RequestId
    expected_revision: Annotated[str, StringConstraints(min_length=1, max_length=128)]
    dimension: Literal["date", "start_time", "arena", "host_club"]
    value: Annotated[str, StringConstraints(min_length=1, max_length=64)]
    timezone: Annotated[str, StringConstraints(max_length=64)] | None = None


class ConstraintsInput(SeasonInput):
    team: Text | None = None
    tournament_id: TournamentId | None = None
    date: Day | None = None


class BookingStatusInput(SeasonInput):
    host_club: Text | None = None


class MoveCandidatesInput(SeasonInput):
    tournament_ids: Annotated[list[TournamentId], Field(min_length=1, max_length=MAX_SCOPE_TOURNAMENTS)]


class ReplacementCandidatesInput(TournamentInput):
    replace_team_label: Text
    legal_only: bool = True


INPUTS = {
    "season_summary": SeasonInput,
    "tournament_inspection": TournamentInput,
    "ice_time_sources": ToolInput,
    "move_preview": MoveInput,
    "constraints": ConstraintsInput,
    "booking_status": BookingStatusInput,
    "move_candidates": MoveCandidatesInput,
    "replacement_candidates": ReplacementCandidatesInput,
}
DESCRIPTIONS = {
    "season_summary": "Inspect canonical season revision, lifecycle and tournaments.",
    "tournament_inspection": "Inspect one canonical tournament by durable id.",
    "ice_time_sources": "Inspect local ice-time source evidence; never fetch sources.",
    "move_preview": "Preview a revision-bound move without writing; apply is unavailable.",
    "constraints": "Show the accepted requests and rules for a team, a tournament or a date.",
    "booking_status": "Show which tournaments have booked ice, for one host club or the season.",
    "move_candidates": "Find dates with verified free ice at the same host, with consequences; never moves.",
    "replacement_candidates": "Find the best teams to take one team's place in a tournament; never changes a roster.",
}
