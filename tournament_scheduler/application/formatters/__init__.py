"""Formatter adapters package.

Each formatter wraps an existing exporter and implements the
FormatterAdapter protocol from tournament_scheduler.application.ports.formats.
"""

from .xlsx_formatter import XlsxFormatter
from .csv_formatter import CsvFormatter
from .ics_formatter import IcsFormatter
from .spond_formatter import SpondFormatter
from .html_formatter import HtmlFormatter

__all__ = [
    "XlsxFormatter",
    "CsvFormatter",
    "IcsFormatter",
    "SpondFormatter",
    "HtmlFormatter",
]