"""Which use case previews and applies an intent: one move, or several changes together."""

from __future__ import annotations

from typing import Any

from .change_preview import ChangePreview
from .contracts import Gesture, OperatorIntent
from .proposals import Proposal
from .usecases import SeasonUseCases


class IntentCommands:
    def __init__(self, uses: SeasonUseCases) -> None:
        self._uses, self._changes = uses, ChangePreview(uses.service)

    def preview(self, intent: OperatorIntent) -> dict[str, Any]:
        if intent.gesture is Gesture.CHANGE_SET:
            return self._changes.propose(intent)
        return self._uses.preview_move(intent)

    def apply(self, proposal: Proposal, actor: str) -> dict[str, Any]:
        if proposal.intent.gesture is Gesture.CHANGE_SET:
            return self._changes.apply(proposal.intent, expected_revision=proposal.revision, actor=actor,
                                       reviewed_token=str(proposal.preview["reviewed_token"]))
        return self._uses.apply_move(proposal.intent, expected_revision=proposal.revision, actor=actor)
