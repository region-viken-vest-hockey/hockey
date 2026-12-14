"""Exact MCP input contracts; domain validation remains in OperatorIntent."""
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, StringConstraints

from tournament_scheduler.local_api.contracts import DURABLE_ID, REQUEST_ID, SEASON_ID

SeasonId = Annotated[str, StringConstraints(pattern=SEASON_ID.pattern, max_length=40)]
TournamentId = Annotated[str, StringConstraints(pattern=DURABLE_ID.pattern, max_length=96)]
RequestId = Annotated[str, StringConstraints(pattern=REQUEST_ID.pattern, max_length=64)]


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


INPUTS = {
    "season_summary": SeasonInput,
    "tournament_inspection": TournamentInput,
    "ice_time_sources": ToolInput,
    "move_preview": MoveInput,
}
DESCRIPTIONS = {
    "season_summary": "Inspect canonical season revision, lifecycle and tournaments.",
    "tournament_inspection": "Inspect one canonical tournament by durable id.",
    "ice_time_sources": "Inspect local ice-time source evidence; never fetch sources.",
    "move_preview": "Preview a revision-bound move without writing; apply is unavailable.",
}
