"""Shared access to the active sheet of an openpyxl workbook."""

from __future__ import annotations

from typing import cast

from openpyxl.workbook.workbook import Workbook
from openpyxl.worksheet.worksheet import Worksheet


def active_worksheet(workbook: Workbook) -> Worksheet:
    """Return the active sheet, or raise when the workbook has no sheet at all."""
    sheet = workbook.active
    if sheet is None:
        raise ValueError("Arbeidsboken har ingen aktivt ark")
    return cast(Worksheet, sheet)


def new_workbook(title: str) -> tuple[Workbook, Worksheet]:
    """Return a new workbook and its first sheet, named *title*."""
    workbook = Workbook()
    sheet = active_worksheet(workbook)
    sheet.title = title
    return workbook, sheet
