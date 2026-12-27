"""Read one exported workbook as ``location -> text``.

A row that carries a tournament id is located by that id and the column heading, so
inserting or sorting rows does not make every following row look changed. Other rows
have no stable identity and keep their position. Formatting is not read.
"""

from __future__ import annotations

import hashlib
import re
from collections import Counter
from pathlib import Path
from typing import Any, Iterable

METADATA_SHEET = "Eksportmetadata"
_ID_HEADINGS = frozenset({"Turnerings-ID", "RVV-ID"})
# Several rows can belong to one tournament, one for each team.
_TEAM_ID_HEADING = "Lag-ID"
_WHITESPACE = re.compile(r"\s+")


def cell_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    return _WHITESPACE.sub(" ", str(value)).strip()


def _headings(row: list[str]) -> list[str]:
    seen = Counter(text for text in row if text)
    return [text if text and seen[text] == 1 else f"C{column}" for column, text in enumerate(row, start=1)]


def _sheet_cells(name: str, rows: Iterable[list[str]]) -> dict[str, str]:
    cells: dict[str, str] = {}
    headings: list[str] = []
    id_column = team_column = -1
    used: Counter[str] = Counter()
    for number, row in enumerate(rows, start=1):
        found = next((index for index, text in enumerate(row) if text in _ID_HEADINGS), None)
        if found is not None:
            headings, id_column = _headings(row), found
            team_column = row.index(_TEAM_ID_HEADING) if _TEAM_ID_HEADING in row else -1
        elif 0 <= id_column < len(row) and row[id_column]:
            key = row[id_column]
            if 0 <= team_column < len(row) and row[team_column]:
                key = f"{key} / {row[team_column]}"
            used[key] += 1
            if used[key] > 1:
                key = f"{key} #{used[key]}"
            for column, text in enumerate(row):
                if text:
                    heading = headings[column] if column < len(headings) else f"C{column + 1}"
                    cells[f"{name}![{key}] {heading}"] = text
            continue
        for column, text in enumerate(row, start=1):
            if text:
                cells[f"{name}!R{number}C{column}"] = text
    return cells


def read_workbook(path: Path) -> tuple[dict[str, str], str]:
    """Return ``(cells, digest of the metadata sheet)``."""

    from openpyxl import load_workbook

    workbook = load_workbook(path, read_only=True, data_only=True)
    try:
        cells: dict[str, str] = {}
        metadata = hashlib.sha256()
        for name in workbook.sheetnames:
            rows = ([cell_text(value) for value in row] for row in workbook[name].iter_rows(values_only=True))
            if name == METADATA_SHEET:
                for key, text in _sheet_cells(name, rows).items():
                    metadata.update(f"{key}:{text}\n".encode())
            else:
                cells.update(_sheet_cells(name, rows))
                cells.setdefault(f"{name}!", "")
    finally:
        workbook.close()
    return cells, metadata.hexdigest()


__all__ = ["METADATA_SHEET", "cell_text", "read_workbook"]
