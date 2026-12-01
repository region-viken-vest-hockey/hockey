"""Formatter capability helpers."""

from __future__ import annotations

from frozenset import frozenset
from tournament_scheduler.application.ports.common import PortCapabilities

XLSX_FEATURES = frozenset({"xlsx_export", "dry_run", "parity_check"})
CSV_FEATURES = frozenset({"csv_export", "dry_run", "parity_check"})
ICS_FEATURES = frozenset({"ics_export", "dry_run", "parity_check"})
SPOND_FEATURES = frozenset({"spond_export", "dry_run", "parity_check"})
HTML_FEATURES = frozenset({"html_export", "dry_run", "parity_check"})


def xlsx_capabilities(adapter_id: str) -> PortCapabilities:
    return PortCapabilities(adapter_id=adapter_id, features=XLSX_FEATURES)


def csv_capabilities(adapter_id: str) -> PortCapabilities:
    return PortCapabilities(adapter_id=adapter_id, features=CSV_FEATURES)


def ics_capabilities(adapter_id: str) -> PortCapabilities:
    return PortCapabilities(adapter_id=adapter_id, features=ICS_FEATURES)


def spond_capabilities(adapter_id: str) -> PortCapabilities:
    return PortCapabilities(adapter_id=adapter_id, features=SPOND_FEATURES)


def html_capabilities(adapter_id: str) -> PortCapabilities:
    return PortCapabilities(adapter_id=adapter_id, features=HTML_FEATURES)


def formatter_capabilities(adapter_id: str) -> PortCapabilities:
    """Generic formatter capabilities - uses all features."""
    return PortCapabilities(
        adapter_id=adapter_id,
        features=XLSX_FEATURES | CSV_FEATURES | ICS_FEATURES | SPOND_FEATURES | HTML_FEATURES,
    )
