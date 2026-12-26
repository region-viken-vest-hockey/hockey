"""The one lookup from a configured calendar source to how the code handles it.

``input.xlsx`` (sheet ``Kilder``) owns the mutable facts: name, type and URL. The
club registry owns club identity, arena, trust and event rules, and
``scraper_strategies`` owns the engine and its navigation. Neither repeats a URL.
Every caller that starts from a source name goes through
:func:`resolve_source_capability`, so aliases resolve the same way everywhere.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from ..clubs.registry import CLUB_REGISTRY, ClubCalendarSource, arena_for_source_name, club_for_source_name
from .scraper_constants import _BROWSER_SOURCE_TYPES, _ICAL_SOURCE_TYPES, SOURCE_FIXED_ALLOCATION, SOURCE_ICAL
from .scraper_strategies import (
    STRATEGIES,
    ScraperStrategy,
    get_deterministic_scraper_type,
    needs_llm_agent,
    requires_credentials,
)

#: Generic page scraper for browser sources without a specific engine.
SCRAPER_BROWSER = "browser"


@dataclass(frozen=True)
class SourceCapability:
    """Code-owned facts for one source name. Unknown names have neither club nor strategy."""

    source_name: str
    club: str | None
    arena: str | None
    club_entry: ClubCalendarSource | None
    strategy: ScraperStrategy | None

    @property
    def is_known(self) -> bool:
        return self.club_entry is not None or self.strategy is not None

    @property
    def requires_credentials(self) -> bool:
        return self.strategy is not None and requires_credentials(self.strategy)

    @property
    def credential_env_vars(self) -> list[str]:
        return list(self.strategy.credential_env_vars) if self.strategy else []

    @property
    def needs_llm_agent(self) -> bool:
        return self.strategy is not None and needs_llm_agent(self.strategy)

    @property
    def source_family(self) -> str:
        """``ical`` for feeds, ``outlook`` for everything read from a page or an allocation.

        Promoted source policies record this value, so it must stay stable.
        """
        feed = self.strategy is not None and get_deterministic_scraper_type(self.strategy) == SOURCE_ICAL
        return "ical" if feed else "outlook"

    def scraper_type(self, source_type: str) -> str | None:
        """Return the deterministic scraper for a workbook row of *source_type*, or None."""
        kind = source_type.lower()
        if kind == SOURCE_FIXED_ALLOCATION:
            return SOURCE_FIXED_ALLOCATION
        if kind in _ICAL_SOURCE_TYPES:
            return SOURCE_ICAL
        engine = get_deterministic_scraper_type(self.strategy) if self.strategy else None
        if engine not in (None, SOURCE_ICAL, SCRAPER_BROWSER):
            return engine
        # A feed engine cannot read a page: the row's own type decides.
        return SCRAPER_BROWSER if kind in _BROWSER_SOURCE_TYPES else None

    def recovery_strategy(self, url: str) -> dict[str, Any]:
        """Describe how a browser-capable harness reads the page at the configured *url*."""
        strategy = self.strategy
        if strategy is None:
            return {}
        return {
            "engine": strategy.engine.value,
            "url": url,
            "initial_navigation": [
                {**step, "url": url} if step.get("cmd") == "goto" else dict(step)
                for step in strategy.initial_navigation
            ],
            "credential_env_vars": strategy.credential_env_vars,
            "month_selector": strategy.month_selector,
            "event_pattern": strategy.event_pattern,
        }


def resolve_source_capability(source_name: str) -> SourceCapability:
    """Resolve a ``Kilder`` name, club name or legacy hall name."""
    name = str(source_name or "").strip()
    club = club_for_source_name(name) if name else None
    return SourceCapability(
        source_name=name,
        club=club,
        arena=arena_for_source_name(name),
        club_entry=CLUB_REGISTRY.get(club) if club else None,
        strategy=STRATEGIES.get(name) or (STRATEGIES.get(club) if club else None),
    )


__all__ = ["SCRAPER_BROWSER", "SourceCapability", "resolve_source_capability"]
