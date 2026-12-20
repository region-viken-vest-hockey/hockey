"""Content-aware normalization of one export artifact.

Each normalizer returns an :class:`Artifact` holding only *content* that is
meaningful to an operator. Zip entry timestamps, the ``Eksportmetadata``
workbook sheet, ICS stamps and relative-age counters are removed so two
exports of the same canonical revision compare as identical. Normalizers are
pure and never touch the network or any canonical state.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import re
from dataclasses import dataclass, field
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

METADATA_SHEET = "Eksportmetadata"
_VOLATILE_ICS = ("DTSTAMP", "CREATED", "LAST-MODIFIED")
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
SAMPLE_LIMIT = 5


@dataclass(frozen=True)
class Artifact:
    """Normalized artifact content.

    ``cells`` maps a stable location key to a value (workbook cells, JSON leaf
    paths); ``lines`` is an ordered text/row listing compared as a multiset;
    ``digest`` is used for opaque binary files. ``metadata_digest`` carries
    metadata-only content (e.g. the workbook metadata sheet) kept apart from
    the compared content. ``normalization_note`` is non-empty when the
    normalizer raised and bytes comparison was used as a fallback.
    """

    kind: str
    cells: dict[str, str] = field(default_factory=dict)
    lines: tuple[str, ...] = ()
    digest: str = ""
    metadata_digest: str = ""
    json_value: Any = None
    normalization_note: str = ""


def _cell_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    return _WHITESPACE.sub(" ", str(value)).strip()


def _xlsx(path: Path) -> Artifact:
    from openpyxl import load_workbook

    workbook = load_workbook(path, read_only=True, data_only=True)
    try:
        cells: dict[str, str] = {}
        metadata = hashlib.sha256()
        for name in workbook.sheetnames:
            sheet = workbook[name]
            for row_number, row in enumerate(sheet.iter_rows(values_only=True), start=1):
                for column, value in enumerate(row, start=1):
                    text = _cell_text(value)
                    if not text:
                        continue
                    if name == METADATA_SHEET:
                        metadata.update(f"{row_number}:{column}:{text}\n".encode())
                    else:
                        cells[f"{name}!R{row_number}C{column}"] = text
            if name != METADATA_SHEET:
                cells.setdefault(f"{name}!", "")
    finally:
        workbook.close()
    return Artifact("xlsx", cells=cells, metadata_digest=metadata.hexdigest())


def _csv(path: Path) -> Artifact:
    text = path.read_text(encoding="utf-8-sig", errors="replace")
    rows = ["\t".join(_cell_text(c) for c in row) for row in csv.reader(io.StringIO(text))]
    return Artifact("csv", lines=tuple(rows))


def _ics(path: Path) -> Artifact:
    """Compare ICS content per-component (VEVENT/VTODO/etc.) to detect property swaps.

    Each component is canonicalized by sorting its non-volatile interior lines so
    that two exports differ only when a component's meaningful content changes.
    The multiset comparison in :func:`_diff_lines` then correctly detects swaps
    between events that a flat line comparison would miss.
    """
    text = path.read_text(encoding="utf-8", errors="replace")
    unfolded = re.sub(r"\r?\n[ \t]", "", text)

    components: list[str] = []
    vcal_lines: list[str] = []
    current_block: list[str] | None = None

    for raw in unfolded.splitlines():
        line = raw.strip()
        if not line:
            continue
        upper = line.upper()
        if upper in ("BEGIN:VCALENDAR", "END:VCALENDAR"):
            continue
        if upper.startswith("BEGIN:"):
            current_block = [line]
        elif upper.startswith("END:") and current_block is not None:
            current_block.append(line)
            begin = current_block[0]
            end = current_block[-1]
            interior = sorted(l for l in current_block[1:-1] if not l.upper().startswith(_VOLATILE_ICS))
            components.append("\n".join([begin, *interior, end]))
            current_block = None
        elif current_block is not None:
            current_block.append(line)
        elif not upper.startswith(_VOLATILE_ICS):
            vcal_lines.append(line)

    return Artifact("ics", lines=tuple(sorted(vcal_lines) + sorted(components)))


class _TextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._skip = 0

    def handle_starttag(self, tag: str, attrs: Any) -> None:
        if tag in ("script", "style"):
            self._skip += 1

    def handle_endtag(self, tag: str) -> None:
        if tag in ("script", "style") and self._skip:
            self._skip -= 1

    def handle_data(self, data: str) -> None:
        if not self._skip:
            text = _AGE_COUNTER.sub("<age>", _WHITESPACE.sub(" ", data)).strip()
            text = _GENERATED_STAMP.sub("<timestamp>", text)
            text = _SCRAPE_TOTALS.sub("<scrape totals>", text)
            text = _SOURCE_COUNT.sub("(<N> hendelser, <age>)", text)
            if text and not _VOLATILE_PART.match(text):
                self.parts.append(text)


def _html(path: Path) -> Artifact:
    parser = _TextExtractor()
    parser.feed(path.read_text(encoding="utf-8", errors="replace"))
    return Artifact("html", lines=tuple(parser.parts))


def _escape_json_key(key: str) -> str:
    """Escape ``\\``, ``.``, ``[`` and ``]`` in a JSON path key.

    This ensures ``{"a[0]": "v"}`` and ``{"a": ["v"]}`` produce distinct paths,
    and that ``{"a.b": "v"}`` and ``{"a": {"b": "v"}}`` produce distinct paths.
    """
    return key.replace("\\", "\\\\").replace(".", "\\.").replace("[", "\\[").replace("]", "\\]")


def flatten_json(value: Any, prefix: str = "$") -> dict[str, str]:
    """Flatten a JSON value to ``path -> canonical leaf`` (sorted-key paths).

    Keys that contain a literal ``.`` are escaped as ``\\.`` so that
    ``{"a.b": "v"}`` and ``{"a": {"b": "v"}}`` produce distinct paths.
    """

    if isinstance(value, dict):
        out: dict[str, str] = {}
        for key in sorted(value):
            out.update(flatten_json(value[key], f"{prefix}.{_escape_json_key(key)}"))
        return out or {prefix: "{}"}
    if isinstance(value, list):
        out = {}
        for index, item in enumerate(value):
            out.update(flatten_json(item, f"{prefix}[{index}]"))
        return out or {prefix: "[]"}
    return {prefix: json.dumps(value, ensure_ascii=False, sort_keys=True)}


def _json(path: Path) -> Artifact:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return _opaque(path)
    return Artifact("json", cells=flatten_json(value), json_value=value)


def _opaque(path: Path) -> Artifact:
    return Artifact("binary", digest=hashlib.sha256(path.read_bytes()).hexdigest())


_NORMALIZERS = {
    ".xlsx": _xlsx,
    ".csv": _csv,
    ".ics": _ics,
    ".html": _html,
    ".htm": _html,
    ".json": _json,
}


def normalize_artifact(path: Path) -> Artifact:
    """Normalize *path* by its artifact type; unknown types compare by bytes.

    If the normalizer raises, the artifact falls back to binary comparison and
    a ``normalization_note`` is recorded in the returned :class:`Artifact` so
    the caller can surface the failure in the report.
    """

    normalizer = _NORMALIZERS.get(path.suffix.lower(), _opaque)
    try:
        return normalizer(path)
    except Exception as exc:  # noqa: BLE001
        binary = _opaque(path)
        note = f"normalization failed ({type(exc).__name__}: {exc}); fell back to byte comparison"
        return Artifact(binary.kind, digest=binary.digest, normalization_note=note)
