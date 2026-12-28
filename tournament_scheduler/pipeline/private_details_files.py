"""Remove private names and addresses from exports and site pages that are already written.

A finished export is history and is not generated again, so this applies the current rules for
public titles and identities to the files that can hold a calendar title or an address. It
changes nothing else in them, and cleaning a clean directory changes no file. The page and
bundle identities recorded at publication are kept: they say which publication this is.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Mapping
from html import escape, unescape
from pathlib import Path
from typing import Any

from tournament_scheduler.booking.public_titles import public_title
from tournament_scheduler.publication.export_lifecycle import (
    export_content_sha256,
    manifest_path,
    read_export_manifest,
)
from tournament_scheduler.season.operator_identity import without_addresses

_EVENT_START = '<div class="event" '
_EVENT = re.compile(
    re.escape(_EVENT_START)
    + r'data-source="(?P<source>[^"]*)" style="(?P<style>[^"]*)" title="(?P<title>[^"]*)">'
    r'(?P<time><span class="ev-time">[^<]*</span> )?<span class="ev-name">(?P<name>[^<]*)</span>'
)


def _public_event(match: re.Match[str]) -> str:
    source, name = match["source"], match["name"]
    prefix = f"{source} — {name}"
    if not match["title"].startswith(prefix):
        raise ValueError("Calendar page has an event whose tooltip does not name it")
    location = match["title"][len(prefix):].removeprefix(" — ")
    texts = [escape(public_title(unescape(text)), quote=True).replace("&#x27;", "'") for text in (name, location) if text]
    title = " — ".join([source, *texts])
    return (
        f'{_EVENT_START}data-source="{source}" style="{match["style"]}" title="{title}">'
        f'{match["time"] or ""}<span class="ev-name">{texts[0] if name else ""}</span>'
    )


def public_calendar_page(page: str) -> str:
    """Return a written calendar page with the event titles a new page would show."""

    result, count = _EVENT.subn(_public_event, page)
    if count != page.count(_EVENT_START):
        raise ValueError("Calendar page has an event in an unknown form; refusing to clean only a part of it")
    return result


def _public_value(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {
            key: public_title(item) if key == "title" and isinstance(item, str) else _public_value(item)
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [_public_value(item) for item in value]
    return without_addresses(value) if isinstance(value, str) else value


def _public_json(text: str) -> str:
    data = json.loads(text)
    cleaned = _public_value(data)
    if cleaned == data:
        return text
    return json.dumps(cleaned, ensure_ascii=False, indent=2) + ("\n" if text.endswith("\n") else "")


_CLEANERS: dict[str, Callable[[str], str]] = {
    "audit_context.json": _public_json,
    "booking_reconciliation.json": _public_json,
    "calendars.html": public_calendar_page,
}


def remove_private_details_from_files(root: str | Path, *, dry_run: bool = False) -> list[str]:
    """Clean every export or site page below *root*; return the changed files, relative to it."""

    root = Path(root)
    changed: list[str] = []
    for directory in sorted({path.parent for name in _CLEANERS for path in root.rglob(name)}):
        cleaned: dict[Path, bytes] = {}
        for name, clean in _CLEANERS.items():
            path = directory / name
            if path.is_file():
                before = path.read_bytes()
                after = clean(before.decode("utf-8")).encode("utf-8")
                if after != before:
                    cleaned[path] = after
        changed.extend(path.relative_to(root).as_posix() for path in cleaned)
        if cleaned and not dry_run:
            _write(directory, cleaned)
    return changed


def _write(directory: Path, files: Mapping[Path, bytes]) -> None:
    """Write the cleaned files and let a valid content hash in the manifest follow them."""

    manifest = read_export_manifest(directory)
    recorded = (manifest or {}).get("export_content_sha256")
    follows = bool(recorded) and recorded == export_content_sha256(directory)
    for path, data in files.items():
        path.write_bytes(data)
    if manifest and follows:
        manifest["export_content_sha256"] = export_content_sha256(directory)
        manifest_path(directory).write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8")


__all__ = ["public_calendar_page", "remove_private_details_from_files"]
