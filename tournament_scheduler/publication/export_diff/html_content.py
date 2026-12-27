"""Split one exported HTML page into visible text, embedded data and appearance.

The season pages keep their tournaments in ``const NAME = <JSON>;`` statements,
so a changed start time never shows up in the static text. That data is content.
Styling, markup and the remaining script code only decide how the content looks
and behaves; they are reduced to one digest, so a caller can say that they differ
without listing how.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from html.parser import HTMLParser
from typing import Any, Mapping

# Long forms ("3 days ago", "3 dager siden") and the abbreviated forms the
# exported pages print ("94d siden", "5m siden", "2t siden", "30s siden").
_AGE_COUNTER = re.compile(
    r"\b\d+(?:\s+(?:days?|dager?|dag)|\s*[smtd])\s+(?:ago|siden)\b", re.IGNORECASE
)
# Volatile, non-content text in exported HTML: the generation stamp
# ("2026-12-20 17:06 CET"), scrape totals/per-source counts ("9 kilder · 8797
# hendelser", "(1280 hendelser, <age>)", reported precisely by the booking
# evidence comparison instead), age-derived freshness badges and the note that a
# listing predates the latest scrape. Schedule dates and every other visible
# text still count as content.
_GENERATED_STAMP = re.compile(r"\b\d{4}-\d{2}-\d{2} \d{2}:\d{2}(?::\d{2})? [A-Z]{3,5}\b")
_SCRAPE_TOTALS = re.compile(r"\b\d+ kilder(?: ·|,) \d+ hendelser\b|^\d+ hendelser$")
_SOURCE_COUNT = re.compile(r"\(\d+ hendelser, <age>\)")
_VOLATILE_PART = re.compile(r"^(?:Fersk|Utdatert|\(hendelsesliste fra <age>\))$")
_WHITESPACE = re.compile(r"\s+")
_DATA_STATEMENT = re.compile(r"\b(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=\s*(?=[\[{])")
_ROW_IDS = ("id", "tournament_id")


@dataclass
class HtmlContent:
    lines: tuple[str, ...] = ()
    data: dict[str, str] = field(default_factory=dict)
    appearance_digest: str = ""


def _stable_text(data: str) -> str:
    text = _AGE_COUNTER.sub("<age>", _WHITESPACE.sub(" ", data)).strip()
    text = _GENERATED_STAMP.sub("<timestamp>", text)
    text = _SCRAPE_TOTALS.sub("<scrape totals>", text)
    return _SOURCE_COUNT.sub("(<N> hendelser, <age>)", text)


def _row_key(item: Any, index: int) -> str:
    if isinstance(item, Mapping):
        for name in _ROW_IDS:
            if isinstance(item.get(name), str) and item[name]:
                return item[name]
    return str(index)


def _flatten(value: Any, prefix: str, out: dict[str, str]) -> None:
    """Flatten to ``NAME[row].field``; a row with an id is keyed by it, not by position."""

    if isinstance(value, Mapping) and value:
        for key, item in value.items():
            _flatten(item, f"{prefix}.{key}", out)
    elif isinstance(value, list) and value:
        keys = [_row_key(item, index) for index, item in enumerate(value)]
        if len(set(keys)) != len(keys):
            keys = [str(index) for index in range(len(value))]
        for key, item in zip(keys, value):
            _flatten(item, f"{prefix}[{key}]", out)
    else:
        out[prefix] = json.dumps(value, ensure_ascii=False, sort_keys=True)


def _take_data(script: str, out: dict[str, str], values: dict[str, Any]) -> str:
    """Move every JSON-valued declaration of *script* into *out* and *values*; return the code that is left."""

    decoder = json.JSONDecoder()
    code: list[str] = []
    position = 0
    while (match := _DATA_STATEMENT.search(script, position)) is not None:
        try:
            value, end = decoder.raw_decode(script, match.end())
        except ValueError:
            # A JavaScript literal or expression, not data.
            code.append(script[position : match.end()])
            position = match.end()
            continue
        name = match.group(1)
        # The same name may be declared in several functions of one page.
        unique, number = name, 2
        while unique in values:
            unique, number = f"{name}#{number}", number + 1
        values[unique] = value
        _flatten(value, unique, out)
        code.append(script[position : match.end()])
        position = end
    code.append(script[position:])
    return "".join(code)


class _Reader(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.data: dict[str, str] = {}
        self.values: dict[str, Any] = {}
        self.appearance = hashlib.sha256()
        self._skip: str | None = None
        self._script: list[str] = []

    def _look(self, text: str) -> None:
        self.appearance.update(f"{_stable_text(text)}\n".encode())

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in ("script", "style"):
            self._skip = tag
        if tag == "meta" and ("name", "season-revision") in attrs:
            return
        self._look(f"<{tag} {sorted((name, value or '') for name, value in attrs)}>")

    def handle_endtag(self, tag: str) -> None:
        if tag == self._skip:
            if tag == "script":
                self._look(_take_data("".join(self._script), self.data, self.values))
                self._script = []
            self._skip = None

    def handle_data(self, data: str) -> None:
        if self._skip == "script":
            self._script.append(data)
        elif self._skip == "style":
            self._look(data)
        else:
            text = _stable_text(data)
            if text and not _VOLATILE_PART.match(text):
                self.parts.append(text)


def _read(text: str) -> _Reader:
    reader = _Reader()
    reader.feed(text)
    reader.close()
    return reader


def embedded_data(text: str) -> dict[str, Any]:
    """The JSON values that the scripts of a page declare, by variable name."""

    return _read(text).values


def read_html(text: str) -> HtmlContent:
    reader = _read(text)
    return HtmlContent(tuple(reader.parts), reader.data, reader.appearance.hexdigest())


__all__ = ["HtmlContent", "embedded_data", "read_html"]
