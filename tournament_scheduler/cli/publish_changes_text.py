"""Render the overview of what a publish changes, as plain text tables."""

from __future__ import annotations

from typing import Any, Iterable, Mapping

from tournament_scheduler.publication.baseline import participant_parts

_CELL_LIMIT = 48
_FACTS = {
    "date": "Dato",
    "start_time": "Start",
    "end_time": "Slutt",
    "duration_minutes": "Varighet (min)",
    "arena": "Arena",
    "host_club": "Vertsklubb",
    "age_group": "Aldersgruppe",
    "participants": "Lag",
    "guest_slots": "Gjesteplasser",
    "cancelled": "Avlyst",
    "cancellation_reason": "Avlysningsårsak",
}
_BOOKINGS = {
    "associated": "booket i kalenderen",
    "competing_candidates": "flere mulige bookinger",
    "manually_asserted": "bekreftet manuelt",
    "proposed_unchanged": "mulig booking på samme tid",
    "proposed_changed_slot": "mulig booking på en annen tid",
    "ambiguous": "uklar",
    "unmatched": "ikke funnet i kalenderen",
    "not_checkable": "kan ikke kontrolleres",
    "presumed_unscheduled": "trolig ikke booket",
}
_PAGES = {
    "added": "ny fil",
    "removed": "fjernes",
    "appearance": "bare utseende eller kode",
    "metadata": "bare tidspunkt, revisjon eller andre metadata",
}


def _text(value: Any) -> str:
    if value is None or value == "":
        return "–"
    if isinstance(value, bool):
        return "ja" if value else "nei"
    text = " ".join(str(value).split())
    return text if len(text) <= _CELL_LIMIT else f"{text[: _CELL_LIMIT - 1]}…"


def _teams(value: Any) -> set[str]:
    return {participant_parts(str(key))[1] or str(key) for key in value or []}


def _before_after(row: Mapping[str, Any]) -> tuple[str, str]:
    before, after = row.get("before"), row.get("after")
    if row["change"] == "participants":
        old, new = _teams(before), _teams(after)
        if old != new:
            return ", ".join(f"-{team}" for team in sorted(old - new)) or "–", ", ".join(
                f"+{team}" for team in sorted(new - old)
            ) or "–"
    if isinstance(before, list) or isinstance(after, list):
        return f"{len(before or [])} stk.", f"{len(after or [])} stk. (endret)"
    return _text(before), _text(after)


def _table(headings: Iterable[str], rows: list[list[str]]) -> list[str]:
    table = [list(headings), *rows]
    widths = [max(len(row[column]) for row in table) for column in range(len(table[0]))]
    lines = ["  " + "  ".join(text.ljust(width) for text, width in zip(row, widths)).rstrip() for row in table]
    lines.insert(1, "  " + "  ".join("-" * width for width in widths))
    return lines


def _tournament_lines(tournaments: Mapping[str, Any]) -> list[str]:
    summary = tournaments.get("summary")
    if tournaments["status"] == "not_determinable":
        lines = [
            "Turneringer: KAN IKKE BEKREFTES mot den publiserte eksporten",
            f"  Årsak: {tournaments.get('reason') or 'ukjent'}",
        ]
        if tournaments["rows"]:
            lines.append("  Dette er forskjellene i dataene på sesongsiden:")
    elif summary:
        lines = [
            f"Turneringer: {summary['changed']} endret, {summary['added']} lagt til, "
            f"{summary['removed']} fjernet, {summary['unchanged']} uendret"
        ]
    else:
        lines = ["Turneringer: ingen endringer"]
    rows = []
    for row in tournaments["rows"]:
        known = [row["id"], _text(row.get("date")), _text(row.get("age_group")), _text(row.get("host_club"))]
        if row["change"] in ("added", "removed"):
            rows.append([*known, "Lagt til" if row["change"] == "added" else "Fjernet", "", ""])
        else:
            rows.append([*known, _FACTS.get(row["change"], row["change"]), *_before_after(row)])
    if rows:
        lines += _table(("Turnering", "Dato", "Gruppe", "Vert", "Endring", "Publisert", "Ny"), rows)
    return lines


def _page_text(entry: Mapping[str, Any]) -> str:
    if entry["change"] != "content":
        return _PAGES[entry["change"]]
    parts = [f"{entry['values']} verdier"] if entry["values"] else []
    if entry["lines_added"] or entry["lines_removed"]:
        parts.append(f"tekst: {entry['lines_added']} linjer inn, {entry['lines_removed']} ut")
    if entry["appearance_differs"]:
        parts.append("utseende eller kode")
    return "innhold endret" + (f" ({'; '.join(parts)})" if parts else "")


def render_changes(changes: Mapping[str, Any]) -> str:
    lines = ["Endringer fra publisert versjon"]
    if changes["first_publication"]:
        lines.append("Ingenting er publisert fra før, så alt er nytt.")
    else:
        lines.append(f"Publisert: {changes.get('published_run_id') or 'ukjent'}   Ny eksport: {changes['export']}")
        lines += ["", *_tournament_lines(changes["tournaments"])]
    if changes["bookings"]:
        rows = [
            [row["id"], *(_BOOKINGS.get(row[side], _text(row[side])) for side in ("before", "after"))]
            for row in changes["bookings"]
        ]
        lines += ["", f"Bookingstatus: {len(rows)} endret", *_table(("Turnering", "Publisert", "Ny"), rows)]
    pages = changes["pages"]
    lines += ["", f"Offentlige filer: {len(pages)} endret" if pages else "Offentlige filer: ingen endringer"]
    if pages:
        lines += _table(("Fil", "Endring"), [[entry["path"], _page_text(entry)] for entry in pages])
    return "\n".join([*lines, "", f"Bekreftelseskode: {changes['code']}", ""])


__all__ = ["render_changes"]
