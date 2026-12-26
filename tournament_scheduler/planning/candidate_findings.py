"""The hard violations found in one candidate, in the order the checks find them."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional


@dataclass
class Findings:
    violations: List[Dict[str, Any]] = field(default_factory=list)

    def violate(
        self,
        code: str,
        message: str,
        tournament_id: Optional[str] = None,
        **extra: Any,
    ) -> None:
        entry: Dict[str, Any] = {"code": code, "message": message}
        if tournament_id is not None:
            entry["tournament_id"] = tournament_id
        entry.update(extra)
        self.violations.append(entry)
