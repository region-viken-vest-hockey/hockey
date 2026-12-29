"""Exact MCP input contracts; domain validation remains in OperatorIntent."""
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from tournament_scheduler.application.canonical_season.move_search import MAX_SCOPE_TOURNAMENTS
from tournament_scheduler.local_api.change_set import MAX_CHANGES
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


class ShortageCandidatesInput(SeasonInput):
    club: Text | None = None
    age_group: Text | None = None
    skip_tournament_ids: Annotated[list[TournamentId], Field(min_length=1, max_length=50)] | None = None


class ChangeInput(ToolInput):
    """One change. Which fields belong to which ``op`` is checked by the application."""

    op: Literal["move", "swap_participants", "add_participant", "replace_participant", "remove_participant", "cancel",
                "restore"]
    tournament_id: TournamentId | None = None
    date: Day | None = None
    start_time: Text | None = None
    arena: Text | None = None
    host_club: Text | None = None
    tournament_a: TournamentId | None = None
    team_a: Text | None = None
    tournament_b: TournamentId | None = None
    team_b: Text | None = None
    remove_team: Text | None = None
    add_team: Text | None = None
    reason: Text | None = None
    removal_reason: Text | None = None


class ChangePreviewInput(SeasonInput):
    expected_revision: Annotated[str, StringConstraints(min_length=1, max_length=128)]
    changes: Annotated[list[ChangeInput], Field(min_length=1, max_length=MAX_CHANGES)]


class TeamInput(ToolInput):
    club: Text
    label: Text
    age_group: Text | None = None


class RequestPreviewInput(SeasonInput):
    type: Literal["team_unavailable", "minimum_gap", "opponent_avoidance"]
    teams: Annotated[list[TeamInput], Field(min_length=1, max_length=2)]
    date_from: Day | None = None
    date_to: Day | None = None
    min_days: Annotated[int, Field(ge=1, le=365)] | None = None


class ChangeHistoryInput(SeasonInput):
    team: Text | None = None
    tournament_id: Text | None = None
    open_only: bool = False
    limit: Annotated[int, Field(ge=1, le=50)] = 20


INPUTS = {
    "season_summary": SeasonInput,
    "tournament_inspection": TournamentInput,
    "ice_time_sources": ToolInput,
    "move_preview": MoveInput,
    "constraints": ConstraintsInput,
    "booking_status": BookingStatusInput,
    "move_candidates": MoveCandidatesInput,
    "replacement_candidates": ReplacementCandidatesInput,
    "shortage_candidates": ShortageCandidatesInput,
    "change_preview": ChangePreviewInput,
    "request_preview": RequestPreviewInput,
    "change_history": ChangeHistoryInput,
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
    "shortage_candidates": "Find roster changes that give teams the tournaments they are missing, checked together against "
                           "every rule and ready for change_preview, and why each remaining shortage is not solved. "
                           "Never writes.",
    "change_preview": "Preview up to 10 changes together: move, swap_participants (tournament_a, team_a, tournament_b, "
                      "team_b), add_participant (tournament_id, add_team), replace_participant (tournament_id, "
                      "remove_team, add_team), remove_participant, cancel, restore. In a published season each team that leaves "
                      "needs removal_reason: who approved it. Never invent one; ask. Never writes.",
    "request_preview": "Show which tournaments a new request would affect: team_unavailable (one team, dates), "
                       "minimum_gap (one team, min_days), opponent_avoidance (two teams, dates). Never records it.",
    "change_history": "Show what was changed, when, by whom and why, for a team, a tournament or the season; "
                      "open_only lists requests that still need work.",
}
