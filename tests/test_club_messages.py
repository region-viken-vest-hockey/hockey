"""The message each club gets about one publication: who is told, and what it says."""

from __future__ import annotations

import pytest

from tests.test_publication_change_pages import _changes, _entry
from tournament_scheduler.pipeline.activity_publication import public_text_findings
from tournament_scheduler.pipeline.club_messages import club_messages, render_section
from tournament_scheduler.pipeline.publication_change_pages import _render, change_page_slug, write_change_pages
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
        "Endringer i sesongplanen for Jar, publisert 20. desember 2026 kl. 23:32\n\n"
        f"{word} – spilles ikke\n"
        "Gjør dette: Slett turneringen i Spond.\n"
        "U10 i Askerhallen\n"
        "Lørdag 16. januar 2027 kl. 10:00–12:00\n"
        "Deres lag: Jar Rød"
    )
    assert messages["Frisk Asker"].endswith("Dere skulle vært vertskap.")


def test_cancellation_names_the_slot_people_already_have():
    text = _messages(_entry(), _entry(cancelled=True, start_time="14:00", end_time="16:00"))["Jar"]

    assert "kl. 10:00–12:00" in text and "14:00" not in text


def test_move_shows_new_and_old_date_time_and_arena():
    text = _messages(_entry(), _entry(date="2027-01-17", start_time="11:00", end_time="13:00", arena="Skien ishall"))["Skien"]

    assert (
        "ENDRET\nGjør dette: Rett turneringen i Spond for Skien.\nU10 i Skien ishall\nSøndag 17. januar 2027 kl. 11:00–13:00\n"
        "Gammel dato: lørdag 16. januar 2027\nGammel tid: kl. 10:00–12:00\nGammel arena: Askerhallen\n"
    ) in text


JAR, SKIEN, HOLMEN = "Jar\x1fJar Rød\x1fU10", "Skien\x1fSkien\x1fU10", "Holmen\x1fHolmen Blå\x1fU10"


def test_club_whose_last_team_left_is_told_to_delete_the_slot_it_had():
    after = _entry(participants=[HOLMEN, SKIEN], date="2027-01-17", start_time="11:00", end_time="13:00", arena="Skien ishall")
    text = _messages(_entry(), after)["Jar"]

    assert "DERE SKAL IKKE SPILLE DENNE TURNERINGEN LENGER\nGjør dette: Slett turneringen i Spond.\n" in text
    assert "U10 i Askerhallen\nLørdag 16. januar 2027 kl. 10:00–12:00\nDeres lag: Jar Rød" in text
    assert "Skien ishall" not in text and "17. januar" not in text


def test_joining_club_sees_a_new_tournament_and_the_others_see_a_changed_one():
    messages = _messages(_entry(), _entry(participants=[HOLMEN, SKIEN]))

    assert "NY TURNERING\nGjør dette: Legg turneringen inn i Spond.\n" in messages["Holmen"]
    assert "Gammel" not in messages["Holmen"]
    assert (
        "Gjør dette: Ingenting i Spond. Dato, tid og arena er som før. Bare hvilke lag som er med er endret."
    ) in messages["Skien"]


def test_each_team_of_a_club_that_stays_gets_its_own_step_in_spond():
    stays, leaves, joins = "Jar\x1fJar Hvit\x1fU10", JAR, "Jar\x1fJar Blå\x1fU10"
    swapped = "Slett turneringen i Spond for Jar Rød. Legg turneringen inn i Spond for Jar Blå."
    before = _entry(participants=[stays, leaves, SKIEN])

    text = _messages(before, _entry(participants=[stays, joins, SKIEN]))["Jar"]
    assert f"ENDRET\nGjør dette: {swapped}\n" in text and "Rett" not in text

    text = _messages(before, _entry(participants=[stays, joins, SKIEN], start_time="11:00", end_time="13:00"))["Jar"]
    assert f"Gjør dette: {swapped} Rett turneringen i Spond for Jar Hvit.\n" in text


def test_host_change_tells_old_and_new_host_the_truth():
    messages = _messages(_entry(host_club="Jar"), _entry(host_club="Holmen"))

    assert "ENDRET" in messages["Jar"] and "Dere er ikke vertskap lenger." in messages["Jar"]
    assert "NY TURNERING" in messages["Holmen"] and "Dere er vertskap." in messages["Holmen"]
    assert "vertskap" not in messages["Skien"]

    # An old host without a team left has nothing to do with the tournament.
    text = _messages(_entry(), _entry(host_club="Skien"))["Frisk Asker"]
    assert "DERE ER IKKE VERTSKAP LENGER\nGjør dette: Slett turneringen i Spond." in text
    assert "SPILLE" not in text and "Deres lag" not in text


def test_restored_tournament_tells_only_the_clubs_that_play_now():
    messages = _messages(_entry(cancelled=True), _entry(participants=[HOLMEN, SKIEN]))

    assert "Jar" not in messages
    assert "SPILLES LIKEVEL" in messages["Skien"]
    assert "NY TURNERING" in messages["Holmen"]


def test_restored_tournament_that_also_moved_says_what_to_check():
    text = _messages(_entry(cancelled=True), _entry(date="2027-01-17"))["Jar"]

    assert "Sjekk at turneringen ligger i Spond med denne datoen, tiden og arenaen." in text
    assert "Søndag 17. januar 2027" in text


def test_cancelled_tournament_does_not_reach_a_club_that_was_never_in_it():
    messages = _messages(_entry(), _entry(cancelled=True, participants=[HOLMEN, SKIEN]))

    assert "Holmen" not in messages and "AVLYST" in messages["Jar"]


def test_restored_and_added_tournaments_ask_for_an_update_not_a_deletion():
    for messages, title, action in (
        (_messages(_entry(cancelled=True), _entry()), "SPILLES LIKEVEL – var avlyst", "Sjekk at turneringen ligger i Spond."),
        (_messages(None, _entry()), "NY TURNERING", "Legg turneringen inn i Spond."),
    ):
        assert f"\n\n{title}\nGjør dette: {action}\nU10 i Askerhallen\n" in messages["Jar"]
        assert messages["Jar"].endswith("Deres lag: Jar Rød")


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
    assert "<section" not in render_section({})


def test_private_text_and_markup_never_reach_the_section():
    messages = _messages(
        _entry(participants=["Jar\x1f<b>Lag\x1fU10"]),
        _entry(cancelled=True, cancellation_reason="Ring Kari", participants=["Jar\x1f<b>Lag\x1fU10"]),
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

    assert page is not None and "Hva betyr dette for din klubb?" in page
    assert "Slett turneringen i Spond." in page


def test_an_older_page_loses_its_messages_even_without_evidence_to_render_it_again(tmp_path):
    changes = tmp_path / "changes"
    old, current = "2026-12-01T10:00:00+00:00", PUBLISHED_AT
    for published_at in (old, current):
        page = changes / change_page_slug(published_at) / "index.html"
        page.parent.mkdir(parents=True)
        page.write_text(f"<h1>{published_at}</h1>{render_section({'Jar': 'Slett turneringen i Spond.'})}<p>rest</p>")

    write_change_pages(tmp_path, season_root=None, commit_times=dict, current_time=current)

    expired = (changes / change_page_slug(old) / "index.html").read_text()
    assert "Slett" not in expired and "Hva betyr dette" not in expired
    assert "Dette er en gammel publisering." in expired and 'href="../../../latest/"' in expired
    assert "<h1>" in expired and "<p>rest</p>" in expired
    assert "Slett turneringen i Spond." in (changes / change_page_slug(current) / "index.html").read_text()
