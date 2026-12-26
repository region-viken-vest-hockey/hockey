"""The message each club gets about one publication: who is told, and what it says."""

from __future__ import annotations

import pytest

from tests.test_publication_change_pages import _changes, _entry
from tournament_scheduler.pipeline.activity_publication import public_text_findings
from tournament_scheduler.pipeline.club_messages import club_messages, render_section
from tournament_scheduler.pipeline.publication_change_pages import _render
from tournament_scheduler.publication.club_changes import changes_by_club
from tournament_scheduler.publication.evidence import build_republish_delta

PUBLISHED_AT = "2026-12-20T22:32:10+00:00"


def _messages(before: dict | None, after: dict | None, **kwargs) -> dict[str, str]:
    old, new = ([entry] if entry else [] for entry in (before, after))
    clubs = changes_by_club(
        _changes(old, new, **kwargs),
        before={entry["id"]: entry for entry in old},
        after={entry["id"]: entry for entry in new},
    )
    return club_messages(clubs, published_at=PUBLISHED_AT)


@pytest.mark.parametrize(("after", "word"), [(_entry(cancelled=True), "AVLYST"), (None, "FJERNET")])
def test_called_off_tournament_tells_the_host_and_every_playing_club(after, word):
    messages = _messages(_entry(), after)

    assert set(messages) == {"Frisk Asker", "Jar", "Skien"}
    assert messages["Jar"] == (
        "Endringer i sesongplanen for Jar, publisert 20. desember 2026 kl. 23:32:\n\n"
        f"- {word}: U10, Askerhallen, lørdag 16. januar 2027 kl. 10:00–12:00. "
        "Gjaldt: Jar Rød. Slett den i Spond."
    )
    assert "Dere var vertskap. Slett den i Spond." in messages["Frisk Asker"]


def test_cancellation_names_the_slot_people_already_have():
    text = _messages(_entry(), _entry(cancelled=True, start_time="14:00", end_time="16:00"))["Jar"]

    assert "kl. 10:00–12:00" in text and "14:00" not in text


def test_move_shows_new_and_old_date_time_and_arena():
    text = _messages(_entry(), _entry(date="2027-01-17", start_time="11:00", end_time="13:00", arena="Skien ishall"))["Skien"]

    assert "Ny dato: søndag 17. januar 2027 (var lørdag 16. januar 2027)." in text
    assert "Ny tid: 11:00–13:00 (var 10:00–12:00)." in text
    assert "Ny arena: Skien ishall (var Askerhallen)." in text


def test_replaced_team_tells_the_club_that_left_and_the_club_that_joined():
    messages = _messages(_entry(), _entry(participants=["Holmen\x1fHolmen Blå\x1fU10", "Skien\x1fSkien\x1fU10"]))

    assert "Deltar ikke lenger fra dere: Jar Rød." in messages["Jar"]
    assert "Nye lag fra dere: Holmen Blå." in messages["Holmen"]
    assert "Andre deltakende lag er endret." in messages["Skien"]


def test_restored_and_added_tournaments_ask_for_an_update_not_a_deletion():
    for messages, word in (
        (_messages(_entry(cancelled=True), _entry()), "SPILLES LIKEVEL"),
        (_messages(None, _entry()), "NY"),
    ):
        assert f"- {word}: U10" in messages["Jar"]
        assert messages["Jar"].endswith("Lag: Jar Rød. Oppdater Spond.")


@pytest.mark.parametrize(
    ("before", "after"),
    [
        (_entry(), _entry()),
        # Already played when this was published.
        (_entry(date="2026-12-19"), _entry(date="2026-12-19", start_time="11:00")),
        # Was cancelled before and still is.
        (_entry(cancelled=True), _entry(cancelled=True, start_time="11:00")),
        (_entry(cancelled=True), None),
        # Guest places are the host's own bookkeeping.
        (_entry(), _entry(guest_slots=[{"id": "g1", "status": "open", "external_team": None}])),
    ],
)
def test_nothing_to_act_on_sends_no_message(before, after):
    assert _messages(before, after) == {}
    assert render_section({}) == ""


def test_private_text_and_markup_never_reach_the_section():
    messages = _messages(
        _entry(), _entry(cancelled=True, cancellation_reason="Ring Kari", participants=["Jar\x1f<b>Lag\x1fU10"])
    )
    section = render_section(messages)

    assert "Ring Kari" not in section
    assert "<b>Lag" not in section and "&lt;b&gt;Lag" in section
    assert public_text_findings(section) == []


def test_the_change_page_carries_the_messages():
    before, after = {"t1": _entry()}, {"t1": _entry(cancelled=True)}
    page = _render(
        {
            "previous_publication": {"published_at": "2026-12-01T10:00:00+00:00"},
            "republish_delta": build_republish_delta(before, after),
            "decision_changes": None,
            "before": before,
            "after": after,
            "protections": [],
            "playing_time_findings": [],
        },
        PUBLISHED_AT,
    )

    assert page is not None and "Melding til hver klubb (3)" in page
    assert "Slett den i Spond." in page
