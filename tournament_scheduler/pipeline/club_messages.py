"""Ready-to-send messages that tell each club what one publication changed for it.

The text is generated from the public change list alone, so it can never say
anything that the change page does not. This module owns the wording and the HTML
section; :mod:`tournament_scheduler.publication.club_changes` owns who is told.
"""

from __future__ import annotations

import html as _html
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


def _what_changed(entry: Mapping[str, Any]) -> list[str]:
    """The old facts and team changes. The lines above these already show the new facts."""

    item = entry["item"]
    before = item["before"]
    changed = set(item.get("changed_facts") or [])
    lines: list[str] = []
    if "date" in changed:
        lines.append(f"Gammel dato: {date_label(before['date'])}")
    if changed & {"start_time", "end_time"}:
        lines.append(f"Gammel tid: kl. {interval_label(before)}")
    lines += [f"{label}: {before[field] or UNKNOWN}" for field, label in _OLD_FACT_LABELS.items() if field in changed]
    if entry["joined"]:
        lines.append(f"Nye lag fra dere: {', '.join(entry['joined'])}")
    if entry["left"]:
        lines.append(f"Skal ikke spille lenger: {', '.join(entry['left'])}")
    participants = item.get("participants") or {}
    if not (entry["joined"] or entry["left"]) and (participants.get("joined") or participants.get("left")):
        lines.append("Et annet lag i turneringen er byttet ut, lagt til eller tatt ut.")
    return lines


def _block(entry: Mapping[str, Any]) -> str:
    item = entry["item"]
    event = entry["event"]
    over = event in OVER_FOR_CLUB
    # When it is over for the club, name the slot people have in their calendars.
    facts = item["before"] if over else item["after"]
    lines = [
        _EVENT_TITLES[event],
        f"Gjør dette: {_EVENT_ACTIONS[event]}",
        f"{facts.get('age_group') or UNKNOWN} i {facts.get('arena') or UNKNOWN}",
        f"{date_label(facts.get('date')).capitalize()} kl. {interval_label(facts)}",
    ]
    if event == "changed":
        lines += _what_changed(entry)
    if entry["teams"]:
        lines.append(f"Deres lag: {', '.join(entry['teams'])}")
    if over:
        if entry["was_host"]:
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
    """Render the messages as one collapsed block per club, or ``""`` without any."""

    if not messages:
        return ""
    blocks = "".join(
        f'<details class="club-message"><summary>{_html.escape(club)}</summary>'
        f"<pre>{_html.escape(text)}</pre>"
        '<button type="button" class="club-message-copy">Kopier teksten</button></details>'
        for club, text in messages.items()
    )
    return (
        '<section class="report-section" id="club-messages"><div class="section-head">'
        f"<h2>Hva betyr dette for din klubb?</h2></div>"
        '<p class="change-meta">Trykk på klubben din for å se hva dere må gjøre.</p>'
        f'<div class="change-list">{blocks}</div></section>'
    )


__all__ = ["club_messages", "render_section"]
