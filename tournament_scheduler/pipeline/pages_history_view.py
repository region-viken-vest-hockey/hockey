"""Render the public ``/history/`` page from the entries that ``pages_history`` composes."""

from __future__ import annotations

import html
from collections.abc import Iterable, Mapping, Sequence

_KIND_LABELS = {"publish": "Publisert", "rollback": "Tilbakerullet til"}


def _changes_cell(entry: Mapping[str, str]) -> str:
    if entry.get("changes_href"):
        return f'<a href="{html.escape(entry["changes_href"])}">Vis endringer</a>'
    return "Gjelder ikke sesongplanen" if entry.get("scope") == "activities" else "Ingen detaljer lagret"


def published_season_index(entries: Sequence[Mapping[str, str]], season_run_id: str | None) -> int | None:
    """Index of the newest-first entry that put the published season in place, if it is known."""

    return next(
        (
            index
            for index, entry in enumerate(entries)
            if entry.get("scope") == "season" and season_run_id and entry.get("run_id") == season_run_id
        ),
        None,
    )


def render_history_page(entries: Iterable[Mapping[str, str]], season_run_id: str | None = None) -> str:
    """Render the public history page. Two rows carry a current marker.

    The first entry is the current deployment (``data-current``). The newest season
    publication whose run id is *season_run_id* is the published season (``data-season-current``).
    Entries with no scope are unclassified: they are labelled, and no season is assigned to them.
    """
    entries = list(entries)
    season_index = published_season_index(entries, season_run_id)
    rows: list[str] = []
    unclassified = False
    for index, entry in enumerate(entries):
        run_id = html.escape(entry.get("run_id", ""))
        fingerprint = html.escape(entry.get("fingerprint", ""))
        published_at = html.escape(entry.get("date", ""))
        scope = entry.get("scope", "")
        current = "true" if index == 0 else "false"
        season_marker = ' data-season-current="true"' if index == season_index else ""
        label = _KIND_LABELS.get(entry.get("kind", ""), html.escape(entry.get("kind", "")))
        statuses = []
        if index == 0:
            statuses.append("Gjeldende")
        if index == season_index:
            statuses.append("Gjeldende sesong")
        if not scope:
            statuses.append("Uklassifisert")
            unclassified = True
        if not statuses:
            statuses.append("Tidligere")
        rows.append(
            f'<tr data-run-id="{run_id}" data-fingerprint="{fingerprint}" '
            f'data-published-at="{published_at}" data-current="{current}" '
            f'data-scope="{html.escape(scope)}"{season_marker}>'
            f"<td>{html.escape(entry.get('date', ''))}</td>"
            f"<td>{label} <code>{run_id}</code></td>"
            f"<td>{', '.join(statuses)}</td>"
            f"<td>{_changes_cell(entry)}</td>"
            f'<td><a href="../runs/{run_id}/">Vis snapshot</a></td>'
            "</tr>"
        )
    if rows:
        body = (
            '<table><thead><tr><th>Tidspunkt</th><th>Handling</th><th>Status</th><th>Endringer</th><th>Snapshot</th></tr></thead>'
            f"<tbody>{''.join(rows)}</tbody></table>"
        )
    else:
        body = "<p>Ingen publiseringer er registrert ennå.</p>"
    return (
        "<!doctype html>\n"
        '<html lang="no">\n'
        "<head>\n"
        '<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        "<title>Publiseringshistorikk — RVV Miniputt</title>\n"
        "<style>\n"
        "body{font-family:system-ui,sans-serif;margin:16px;color:#1b1b1b}\n"
        "table{border-collapse:collapse;width:100%}\n"
        "th,td{text-align:left;padding:6px 8px;border-bottom:1px solid #ddd}\n"
        "code{font-size:0.9em;overflow-wrap:anywhere}\n"
        "@media (max-width:640px){thead{display:none}td{display:block;border:0;padding:2px 0}"
        "tr{display:block;padding:10px 0;border-bottom:1px solid #ddd}}\n"
        "</style>\n"
        "</head>\n"
        "<body>\n"
        "<h1>Publiseringshistorikk</h1>\n"
        '<p>Hver publisering er et uforanderlig øyeblikksbilde. Den gjeldende versjonen er merket.</p>\n'
        f"{body}\n"
        + (
            "<p>Uklassifiserte publiseringer ble gjort før publiseringsscope ble registrert. "
            "Deres sesongstatus er ikke fastslått.</p>\n"
            if unclassified
            else ""
        )
        + '<p><a href="../latest/">Gå til gjeldende sesongplan</a></p>\n'
        "</body>\n"
        "</html>\n"
    )
