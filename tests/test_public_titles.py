"""Stored calendar evidence and exports carry no words that could name a private person.

Every person in this file is made up.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from tournament_scheduler.booking.calendar_availability import classify_club_event_detailed
from tournament_scheduler.booking.interval_facts import event_fingerprint
from tournament_scheduler.booking.public_titles import HIDDEN, public_sources, public_title, with_public_titles
from tournament_scheduler.booking.tournament_event_signals import event_relevance
from tournament_scheduler.clubs.registry import CLUB_REGISTRY
from tournament_scheduler.pipeline.calendar_viewer import generate_html
from tournament_scheduler.pipeline.stage3_helpers import _build_club_busy_intervals

PRIVATE_TITLES = {
    "Bursdag Testine Eksempelsen": f"Bursdag {HIDDEN}",
    "Booking - Prøve Navnesen": f"Booking - {HIDDEN}",
    "Junior (Testulf Eksempelsen) - Bandy": f"Junior ({HIDDEN}) - Bandy",
    "Testine kunstløp": f"{HIDDEN} kunstløp",
    "Testine og Testulf": f"{HIDDEN} og {HIDDEN}",
    "Testulf": HIDDEN,
    "Leie testine.eksempelsen@example.com": HIDDEN,
    "Booking 99 88 77 66": f"Booking {HIDDEN}",
    "Booking 99887766": f"Booking {HIDDEN}",
}
HOCKEY_TITLES = (
    "Booking - Serieturnering U11",
    "JU12 Serierunde",
    "U12 (2015)",
    "KIF ishockey - Miniputt (U12)",
    "Turnering U10 RVV",
    "Kamp U13 Jutul - Gjøvik 12:00-14:20",
    "Åpen Ishall (UTEN PUCK OG KØLLE)",
    "Sandefjord Penguins fast istid (opptatt utenom tildelt helgevindu)",
    "Skien Ishockeyklubb - JU8: Frisk Asker, Jar, Jutul Kittens, Skien 11:45-14:20",
)


@pytest.mark.parametrize(("title", "expected"), PRIVATE_TITLES.items())
def test_a_word_that_is_not_known_is_hidden(title: str, expected: str) -> None:
    assert public_title(title) == expected
    assert public_title(expected) == expected


@pytest.mark.parametrize("title", HOCKEY_TITLES)
def test_a_title_about_the_season_is_unchanged(title: str) -> None:
    assert public_title(title) == title


@pytest.mark.parametrize("club", sorted(CLUB_REGISTRY))
def test_configured_club_names_are_never_hidden(club: str) -> None:
    assert public_title(club) == club


@pytest.mark.parametrize(
    "title",
    [*PRIVATE_TITLES, *HOCKEY_TITLES, "Ukjentcup", "Ukjentturnering U10", "Ukjent kunstløpsstevne", "Ukjentbandyen"],
)
def test_the_public_title_reads_the_same_as_the_original(title: str) -> None:
    ice_time = {"U10": 100, "U12": 110, "JU12": 110}
    for club in CLUB_REGISTRY:
        assert classify_club_event_detailed(club, title) == classify_club_event_detailed(club, public_title(title))
        for day, end in (("2026-11-14", "12:00"), ("2026-11-12", "11:00")):
            event = {"club": club, "date": day, "start": "10:00", "end": end}
            assert event_relevance({**event, "title": title}, ice_time_minutes=ice_time) == event_relevance(
                {**event, "title": public_title(title)}, ice_time_minutes=ice_time
            )


def test_an_event_keeps_its_identity_when_its_title_becomes_public() -> None:
    event = {"club": "Jar", "date": "2026-11-14", "start": "10:00", "end": "12:00", "calendar_event": "Bursdag Testine"}
    assert event_fingerprint(event) == event_fingerprint({**event, "calendar_event": public_title("Bursdag Testine")})


def test_scraped_events_are_stored_with_public_titles() -> None:
    scrape = {
        "events_by_club": {
            "Jar": [
                {"name": name, "date": "14.11.2026", "datetime": "2026-11-14T10:00:00", "duration_hours": 2}
                for name in ("Bursdag Testine Eksempelsen", "Booking - Serieturnering U11")
            ]
        }
    }
    titles = {row["calendar_event"] for row in _build_club_busy_intervals(scrape)["Jar"]}
    assert titles == {f"Bursdag {HIDDEN}", "Booking - Serieturnering U11"}


def test_evidence_stored_before_titles_were_cleaned_is_read_with_public_titles() -> None:
    row = {"date": "2026-11-14", "start": "10:00", "end": "12:00", "calendar_event": "Bursdag Testine"}
    stored = {"club_busy_intervals": {"Jar": [row], "Holmen": "malformed"}, "unclassified_calendar_events": [row]}
    public = with_public_titles(stored)
    assert "Testine" not in json.dumps(public)
    assert public["club_busy_intervals"]["Holmen"] == "malformed"
    assert row["calendar_event"] == "Bursdag Testine", "the stored evidence itself is not changed by reading it"


def test_the_calendar_page_shows_no_private_words(tmp_path: Path) -> None:
    events = [
        {
            "name": "Bursdag Testine",
            "location": "Hos Testulf",
            "date": "14.11.2026",
            "datetime": "2026-11-14T10:00:00",
            "duration_hours": 2,
        }
    ]
    sources = {"Jar": {"events": events, "url": "https://example.com", "event_count": 1}}
    page = Path(generate_html(export_dir=str(tmp_path), data={"sources": sources})).read_text(encoding="utf-8")
    assert f"Bursdag {HIDDEN}" in page
    for text in (page, json.dumps(public_sources(sources))):
        assert "Testine" not in text and "Testulf" not in text
