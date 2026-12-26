"""Ready-to-send messages that tell each club what one publication changed for it.

The text is generated from the public change list alone, so it can never say
anything that the change page does not. This module owns the wording and the HTML
section; :mod:`tournament_scheduler.publication.club_changes` owns who is told.
"""

from __future__ import annotations

import html as _html
import re
from typing import Any, Mapping

from tournament_scheduler.publication.club_changes import OVER_FOR_CLUB

from .change_labels import UNKNOWN, date_label, interval_label, local_publication_time, time_label

_EVENT_ORDER = ("cancelled", "removed", "left", "changed", "added", "restored")
_EVENT_TITLES = {
    "cancelled": "AVLYST – spilles ikke",
    "removed": "FJERNET – spilles ikke",
    "left": "DERE SKAL IKKE SPILLE DENNE TURNERINGEN LENGER",
    "changed": "ENDRET",
    "added": "NY TURNERING",
    "restored": "SPILLES LIKEVEL – var avlyst",
}
_EVENT_ACTIONS = {
    "cancelled": "Slett turneringen i Spond.",
    "removed": "Slett turneringen i Spond.",
    "left": "Slett turneringen i Spond.",
    "changed": "Rett turneringen i Spond.",
    "added": "Legg turneringen inn i Spond.",
    "restored": "Sjekk at turneringen ligger i Spond.",
}
_OLD_FACT_LABELS = {"arena": "Gammel arena", "host_club": "Gammel vertsklubb", "age_group": "Gammel aldersgruppe"}
_PLACEMENT_FACTS = frozenset({"date", "start_time", "end_time", "arena", "age_group"})

# The part of the change page that is only true until the next publication.
_START, _END = "<!-- club-messages -->", "<!-- /club-messages -->"
_SECTION_RE = re.compile(f"{re.escape(_START)}.*?{re.escape(_END)}", re.DOTALL)
_EXPIRED = (
    '<section class="report-section"><p>Dette er en gammel publisering. '
    '<a href="../../../latest/">Se sesongplanen som gjelder nå</a>.</p></section>'
)


def _old_facts(item: Mapping[str, Any]) -> list[str]:
    """What the changed facts used to be. The lines above these show the new ones."""

    before = item["before"]
    changed = set(item.get("changed_facts") or [])
    lines: list[str] = []
    if "date" in changed:
        lines.append(f"Gammel dato: {date_label(before['date'])}")
    if changed & {"start_time", "end_time"}:
        lines.append(f"Gammel tid: kl. {interval_label(before)}")
    return lines + [
        f"{label}: {before[field] or UNKNOWN}" for field, label in _OLD_FACT_LABELS.items() if field in changed
    ]


def _title(entry: Mapping[str, Any]) -> str:
    if entry["event"] == "left" and not entry["teams"]:
        return "DERE ER IKKE VERTSKAP LENGER"
    return _EVENT_TITLES[entry["event"]]


def _action(entry: Mapping[str, Any]) -> str:
    """What to do in Spond, which holds one event per team."""

    event = entry["event"]
    moved = bool(_PLACEMENT_FACTS & set(entry["item"].get("changed_facts") or []))
    if event == "restored" and moved:
        return "Sjekk at turneringen ligger i Spond med denne datoen, tiden og arenaen."
    if event != "changed":
        return _EVENT_ACTIONS[event]
    staying = [team for team in entry["teams"] if team not in entry["joined"]]
    steps: list[str] = []
    if entry["left"]:
        steps.append(f"Slett turneringen i Spond for {', '.join(entry['left'])}.")
    if entry["joined"]:
        steps.append(f"Legg turneringen inn i Spond for {', '.join(entry['joined'])}.")
    if moved and staying:
        steps.append(f"Rett turneringen i Spond for {', '.join(staying)}.")
    elif moved and not steps:
        steps.append(_EVENT_ACTIONS[event])
    if steps:
        return " ".join(steps)
    what = "vertsklubben" if "host_club" in entry["item"]["changed_facts"] else "hvilke lag som er med"
    return f"Ingenting i Spond. Dato, tid og arena er som før. Bare {what} er endret."


def _block(entry: Mapping[str, Any]) -> str:
    item = entry["item"]
    event = entry["event"]
    over = event in OVER_FOR_CLUB
    # When it is over for the club, name the slot people have in their calendars.
    facts = item["before"] if over else item["after"]
    lines = [
        _title(entry),
        f"Gjør dette: {_action(entry)}",
        f"{facts.get('age_group') or UNKNOWN} i {facts.get('arena') or UNKNOWN}",
        f"{date_label(facts.get('date')).capitalize()} kl. {interval_label(facts)}",
    ]
    if event == "changed":
        lines += _old_facts(item)
    if entry["teams"]:
        lines.append(f"Deres lag: {', '.join(entry['teams'])}")
    if over:
        if entry["was_host"] and (event != "left" or entry["teams"]):
            lines.append("Dere skulle vært vertskap.")
    elif entry["host"]:
        lines.append("Dere er vertskap.")
    elif entry["was_host"]:
        lines.append("Dere er ikke vertskap lenger.")
    return "\n".join(lines)


def _is_upcoming(item: Mapping[str, Any], published_day: str) -> bool:
    days = [side["date"] for side in (item["before"], item["after"]) if side and side.get("date")]
    return not days or max(days) >= published_day


def club_messages(clubs: Mapping[str, list[dict[str, Any]]], *, published_at: str) -> dict[str, str]:
    """Return one plain-text message per club that has an upcoming change."""

    published = local_publication_time(published_at)
    published_day = published.date().isoformat() if published else ""
    messages: dict[str, str] = {}
    for club, entries in clubs.items():
        upcoming = [entry for entry in entries if _is_upcoming(entry["item"], published_day)]
        if not upcoming:
            continue
        upcoming.sort(key=lambda entry: _EVENT_ORDER.index(entry["event"]))
        when = time_label(published_at)
        heading = f"Endringer i sesongplanen for {club}" + (f", publisert {when}" if when else "")
        messages[club] = "\n\n".join([heading, *(_block(entry) for entry in upcoming)])
    return messages


def render_section(messages: Mapping[str, str]) -> str:
    """Render the messages as one collapsed block per club, inside expiry markers."""

    if not messages:
        return _START + _END
    blocks = "".join(
        f'<details class="club-message"><summary>{_html.escape(club)}</summary>'
        f"<pre>{_html.escape(text)}</pre>"
        '<button type="button" class="club-message-copy">Kopier teksten</button></details>'
        for club, text in messages.items()
    )
    return (
        f'{_START}<section class="report-section" id="club-messages"><div class="section-head">'
        "<h2>Hva betyr dette for din klubb?</h2></div>"
        '<p class="change-meta">Trykk på klubben din for å se hva dere må gjøre.</p>'
        f'<div class="change-list">{blocks}</div></section>{_END}'
    )


def expire_section(page: str) -> str:
    """Replace the messages in an older change page with a link to the current plan.

    Later publications may have changed the same tournaments again, so instructions
    from an older one can be wrong.
    """

    return _SECTION_RE.sub(lambda _match: _EXPIRED, page)


__all__ = ["club_messages", "expire_section", "render_section"]
