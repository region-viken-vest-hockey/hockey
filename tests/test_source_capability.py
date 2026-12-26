"""One lookup answers how a calendar source is handled; only the workbook owns its URL."""

from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest

from tournament_scheduler.clubs.registry import CLUB_REGISTRY
from tournament_scheduler.pipeline import stage2_scraping
from tournament_scheduler.pipeline.input_workbook import load_workbook_config
from tournament_scheduler.pipeline.scraper_strategies import STRATEGIES
from tournament_scheduler.pipeline.styledcalendar_widget import StyledCalendarPayloadError, styled_calendar_id
from tournament_scheduler.pipeline.source_capability import resolve_source_capability

ROOT = Path(__file__).resolve().parents[1]
WINDOW = {"start_date": datetime(2026, 10, 1), "end_date": datetime(2026, 10, 31)}

SCRAPERS = {
    "Kongsberg": "browser",
    "Skien": "brp_exigo",
    "Ringerike": "ical",
    "Frisk Asker": "ical",
    "Jutul": "styledcalendar",
    "Jar": "forumbooking",
    "Holmen": "sportello",
    "Tønsberg": "bookup",
    "Sandefjord Penguins": "fixed_allocation",
}


def test_every_configured_source_resolves_to_one_club_and_scraper() -> None:
    sources = load_workbook_config(ROOT / "input.xlsx")["sources"]
    resolved = {row["name"]: resolve_source_capability(row["name"]) for row in sources}

    assert {name: item.club for name, item in resolved.items()} == {name: name for name in CLUB_REGISTRY}
    assert {row["name"]: resolved[row["name"]].scraper_type(row["type"]) for row in sources} == SCRAPERS


@pytest.mark.parametrize(
    ("alias", "club"),
    [("Skien ishall", "Skien"), ("skien", "Skien"), ("Tonsberg", "Tønsberg"), ("Kongsberg ishall", "Kongsberg")],
)
def test_older_names_resolve_to_the_same_capability(alias: str, club: str) -> None:
    by_alias, by_name = resolve_source_capability(alias), resolve_source_capability(club)
    assert by_alias.club == club
    assert by_alias.strategy is by_name.strategy
    assert by_alias.arena == by_name.arena == CLUB_REGISTRY[club].arena


@pytest.mark.parametrize("other_hall", ["Kongsberg ballhall", "Frisk Asker Varner", "Varner Arena"])
def test_another_hall_is_never_evidence_about_the_clubs_ice(other_hall: str) -> None:
    assert resolve_source_capability(other_hall).arena is None


def test_unknown_source_has_no_capability() -> None:
    capability = resolve_source_capability("Drammen")
    assert not capability.is_known
    assert capability.scraper_type("outlook") == "browser"
    assert capability.scraper_type("carrier-pigeon") is None


def test_public_booking_page_needs_no_login() -> None:
    capability = resolve_source_capability("Tønsberg")
    assert not capability.requires_credentials
    assert not capability.needs_llm_agent
    assert capability.credential_env_vars == []


@pytest.mark.parametrize(
    ("name", "runner"),
    [
        ("Skien ishall", "_run_brp_exigo_scraper"),
        ("Jutul", "_run_styledcalendar_scraper"),
        ("Tønsberg", "_run_bookup_scraper"),
        ("Holmen", "_run_sportello_scraper"),
        ("Jar", "_run_forumbooking_scraper"),
        ("Kongsberg", "_run_outlook_scraper"),
    ],
)
def test_stage2_reads_the_workbook_url(monkeypatch, name: str, runner: str) -> None:
    seen: list[str] = []

    def scrape(url: str, *_: Any, **__: Any) -> tuple[list[Any], str]:
        seen.append(url)
        return [], ""

    monkeypatch.setattr(stage2_scraping, runner, scrape)
    url = "https://moved.example.no/calendar"
    result = stage2_scraping._scrape_source({"name": name, "type": "outlook", "url": url}, **WINDOW)

    assert seen == [url]
    assert result.get("llm_strategy", {}).get("url", url) == url


def test_recovery_navigation_opens_the_configured_url() -> None:
    strategy = resolve_source_capability("Tønsberg").recovery_strategy("https://moved.example.no/")
    assert strategy["url"] == "https://moved.example.no/"
    assert [step["url"] for step in strategy["initial_navigation"] if step["cmd"] == "goto"] == [strategy["url"]]


def test_fixed_allocation_needs_no_url() -> None:
    result = stage2_scraping._scrape_source({"name": "Sandefjord Penguins", "type": "fixed_allocation"}, **WINDOW)
    assert result["event_count"] > 0
    assert not result["blocked"]
    assert "Sandefjord Penguins" not in STRATEGIES


def test_no_calendar_url_is_repeated_in_the_code_tables() -> None:
    for module in ("clubs/registry.py", "pipeline/scraper_strategies.py", "pipeline/source_capability.py"):
        text = (ROOT / "tournament_scheduler" / module).read_text(encoding="utf-8")
        assert re.findall(r"https?://\S+", text) == [], module


def test_widget_calendar_follows_the_configured_page_or_refuses() -> None:
    known = styled_calendar_id("https://www.baerumishall.no/kalender/")
    assert known and known == styled_calendar_id("https://baerumishall.no/ny-side/")
    assert styled_calendar_id("https://embed.styledcalendar.com/#abc123") == "abc123"
    with pytest.raises(StyledCalendarPayloadError, match="embed link"):
        styled_calendar_id("https://other-hall.no/kalender/")


def test_promoted_source_policy_is_unchanged_for_the_current_season() -> None:
    """A refactor must not look like source drift, which would refuse the next refresh."""
    from tournament_scheduler.application.canonical_season.calendars.source_policy import (
        _source_policy_changes,
        _source_policy_snapshot,
    )
    from tournament_scheduler.infrastructure.canonical_season_store import load_schedule

    schedule = load_schedule("2026-2027", root=ROOT / "season")
    promoted = schedule["verification_context"]["calendar_evidence"]["source_policy"]
    rows = [{key: row[key] for key in ("name", "type", "url")} for row in promoted["sources"]]
    config = {**promoted, "sources": rows}
    assert _source_policy_changes(promoted, _source_policy_snapshot(config)) == []
