"""The public menu and the public cancellation reasons."""

import pytest

from tournament_scheduler.html.cancellation_reasons import public_cancellation_reason
from tournament_scheduler.html.navigation import build_menu

_ALL = {
    "season": "season_plan.html",
    "cancelled": "cancelled_tournaments.html",
    "input": "input.html",
    "report": "season_plan_report.html",
    "changes": "season_changes.html",
    "manual": "manual_schedule.html",
    "calendars": "calendars.html",
    "history": "https://example.org/history/",
}


def test_menu_shows_three_pages_and_keeps_the_rest_for_arrangers():
    public, organizer = build_menu(_ALL, active="season", status_html="9 kilder").split('<details class="nav-more">')

    assert public.count("<a ") == 3
    for label in ("Sesongplan", "Avlyste turneringer", "Påmeldte lag"):
        assert label in public
    assert "For arrangører" in organizer
    assert organizer.count("<a ") == 5
    for key in ("report", "changes", "manual", "calendars", "history"):
        assert f'href="{_ALL[key]}"' in organizer
    assert "9 kilder" in organizer
    assert 'class="nav-more-toggle"' in organizer


def test_menu_marks_the_current_page_and_the_group_it_is_in():
    menu = build_menu(_ALL, active="report")

    assert menu.count('aria-current="page"') == 1
    assert 'href="season_plan_report.html" class="active" aria-current="page"' in menu
    assert 'class="nav-more-toggle active"' in menu


def test_menu_leaves_out_missing_pages_and_escapes_addresses():
    menu = build_menu({"season": 'plan".html', "changes": ""})

    assert 'href="plan&quot;.html"' in menu
    assert "For arrangører" not in menu
    with pytest.raises(ValueError, match="typo"):
        build_menu({"typo": "x.html"})


@pytest.mark.parametrize(
    ("recorded", "shown"),
    [
        ("team_retirement", "Et lag har trukket seg"),
        ("Ringerike JU8 team retiring from the season", "Et lag har trukket seg"),
        ("Regionalt sperret helg 23.-25. oktober 2026", "Ingen turneringer denne helgen"),
        ("Vinterferie 2027 - helgen mellom uke 8 og 9", "Vinterferie"),
        ("No confirmed booking evidence at Jar", "Ingen bekreftet istid"),
        ("Group unavailable; host cannot field a team", "Et lag kan ikke spille denne helgen"),
        # An open question wins over anything else that the note mentions.
        ("Held back pending confirmation; group unavailable", "Venter på avklaring"),
        ("an internal note that no rule knows", ""),
        ("", ""),
        (None, ""),
    ],
)
def test_public_reason_never_repeats_the_recorded_note(recorded, shown):
    assert public_cancellation_reason(recorded) == shown
