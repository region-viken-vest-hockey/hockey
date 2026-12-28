"""Calendar event titles without the words that could identify a private person.

Club calendars hold bookings by private people, and this repository, its exports and the
public site are all readable by anyone. No rule can recognise every name, so this works the
other way round: a word stays only when it is a known sports, booking or club word, and every
other word is replaced by :data:`HIDDEN`. A word that is missing from the list costs a little
detail; it never publishes a name.

The result depends only on the title and the configured clubs, and applying it twice changes
nothing. Everything that reads meaning from a title (age groups, tournament words, club event
rules) gets the same answer from the public title.

Add a word below only when it cannot be a person's first name or surname.
"""

from __future__ import annotations

import re
from functools import lru_cache
from typing import Any, Mapping

HIDDEN = "[skjult]"

# Kept even inside an unknown compound word, because matching reads meaning from them.
_SIGNAL_STEMS = (
    "turnering", "serierunde", "minipu", "stevne", "kunstløp", "bandy", "kortbane", "skøyteklubb",
    "oldboys", "oldtimers", "veteran", "senior", "kvinner",
)
_SIGNAL = re.compile("|".join(_SIGNAL_STEMS) + "|cup$")

_WORDS = frozenset(
    """
    skjult

    booking booket opptatt reservert reseervert busy ledig utleie kansellert stengt stenger åpen fri is isen
    istid ispass hall hallen ishall ishallen bane banen garderobe garderoben jentegarderoben tribune under alle
    kommunens tid fast fra til på av og med mot for før foran i ikke kun uten utenom inkl start kampstart
    ekstra felles tildelt helgevindu låses senest først brukt full plats deling kommer avslag midtveis
    nasjonalt ingen etter økt lørdager fredager jul julen julaften juledag nyttårsaften nyttårsdag oktober ukentlig vedlikehold
    prepping rigg rigge rigging riggetid kjøre kjøring

    lag laget team elite elitelag bredde div junior jr sr ob old boys timers vet damelag herre menn
    jente jenter jenteturneringen aldersbestemte gruppen gul gult hvit hvitt blå rød rødt grønn grønt grå
    sort svart lilla orange oransje

    trening treningskamp keepertrening målv målvakt målvaktstrening kamp kamper internkamp oppv oppvarming
    pregameskate tr vs omber kval nm nc fc mesterskap finale classic winter turneringen turneringer
    miniput miniputt minipute rvv region regionen regions regionsamling regionssamling regionslag
    regionsstevne regionsturnering samling camp høstcamp julecamp påskecamp vintercamp morgenakademi
    julecup påskecup supercup serieturnering seerieturnering skills academy drop in pay play utvikling eksponering
    lokal ny nytt sen små knøttecup lagtrening kveldstrening

    hockey ishockey hochey hockjey hockeyskole hockeyskolen ishockeyskole hockeytrim skolehockey julehockey
    jentehockeyday jentehockeydag jentehockeyens girlhockey kjelkehockey parahockey pensjonisthockey
    lökkehockey løkkehockey ishockeyklubb ishockeyforbund parahockeyklubb rink rinkbandy skøyte skøyter skøyteskole
    sköyteskole skøytekrets skøytebursdag kølle puck smågutt

    juleavslutning juleshow julsehow julehsow nissedisco fotografering isbilkurs bursdag barnebursdag
    skole skolen barnehage bhg sfo vgs idrett idrettslag idrettskrets sportsklubb ballklubb forening
    fritidspark sykehus toppidrett gymnas ungdomsskole ungdomskole aktivitetsuke sk il if tif tff kf as

    viken vest vestfold telemark buskerud norges grenland drammen larvik bærum oslo sarpsborg
    kristiansand stavanger bergen narvik nidaros trondheim tromsø halden

    asker frisk holmen jar jutul jotul kongsberg ringerike sandefjord penguins skien tønsberg kongsberghallen
    rik kif nbil bsk vif ntg ttg rs dønski kittens
    comet furuset gjøvik grüner hasle løren jordal kongsvinger kråkene lillehammer lørenskog manglerud
    rosenhoff skedsmo ski sparta sarp stjernen storhamar ullensaker vålerenga viking lambertseter
    lamberseter astor bøler moss star ms ung åsane nesøya stabæk skiold øhil norsemen norsewomen panthers seahawks
    """.split()
) | {"ju", "cup", *_SIGNAL_STEMS}

_WORD = re.compile(r"[^\W\d_]+")
_PHONE_NUMBER = re.compile(r"\+?\d{5,}|\+?\d{2,3}(?: \d{2,3}){2,}")
_HIDDEN_RUN = re.compile(rf"{re.escape(HIDDEN)}(?:[\s.,'’@_-]*{re.escape(HIDDEN)})+")


def _configured_words() -> frozenset[str]:
    """Words of the configured clubs, their arenas and their event rules, so another region works too."""

    from tournament_scheduler.clubs.registry import CLUB_REGISTRY  # imports the booking package

    texts = [
        text
        for club, source in CLUB_REGISTRY.items()
        for text in (club, source.arena, *(rule.pattern for rule in source.event_classification_rules))
    ]
    return frozenset(word.casefold() for text in texts for word in _WORD.findall(text or ""))


@lru_cache(maxsize=1)
def _known_words() -> frozenset[str]:
    return _WORDS | _configured_words()


def _public_word(match: re.Match[str]) -> str:
    word = match.group()
    folded = word.casefold()
    if len(word) == 1 or folded in _known_words():  # one letter names an age group or a team: "U14 A"
        return word
    return HIDDEN + "".join(_SIGNAL.findall(folded))


@lru_cache(maxsize=16384)
def public_title(title: str) -> str:
    """Return *title* with every word that is not known to be harmless replaced by :data:`HIDDEN`."""

    without_numbers = _PHONE_NUMBER.sub(HIDDEN, title)
    return _HIDDEN_RUN.sub(HIDDEN, _WORD.sub(_public_word, without_numbers).replace(f"[{HIDDEN}]", HIDDEN))


def public_event(event: Mapping[str, Any], keys: tuple[str, ...] = ("calendar_event",)) -> dict[str, Any]:
    """Copy *event* with its free-text *keys* made public."""

    return {key: public_title(value) if key in keys and isinstance(value, str) else value for key, value in event.items()}


def with_public_titles(calendar: Mapping[str, Any]) -> dict[str, Any]:
    """Copy a planning problem, or the calendar part of one, with public event titles."""

    result = dict(calendar)
    intervals = result.get("club_busy_intervals")
    if isinstance(intervals, Mapping):
        result["club_busy_intervals"] = {club: _public_rows(rows) for club, rows in intervals.items()}
    if "unclassified_calendar_events" in result:
        result["unclassified_calendar_events"] = _public_rows(result["unclassified_calendar_events"])
    return result


def public_sources(sources: Mapping[str, Any]) -> dict[str, Any]:
    """Copy scraped calendar sources with public event names and locations."""

    return {
        name: {**source, "events": [public_event(event, ("name", "location")) for event in source["events"]]}
        if isinstance(source, Mapping) and isinstance(source.get("events"), list)
        else source
        for name, source in sources.items()
    }


def _public_rows(rows: Any) -> Any:
    # Malformed evidence is passed on unchanged: its reader reports it and fails that club closed.
    if not isinstance(rows, list):
        return rows
    return [public_event(row) if isinstance(row, Mapping) else row for row in rows]


__all__ = ["HIDDEN", "public_event", "public_sources", "public_title", "with_public_titles"]
