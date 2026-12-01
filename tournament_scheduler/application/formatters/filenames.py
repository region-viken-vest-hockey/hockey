"""Filename localization for export artifacts."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Any

from tournament_scheduler.application.ports.formats import Format


class Locale(str, Enum):
    """Supported locales for filename generation."""
    NB_NO = "nb-NO"  # Norwegian Bokmål
    NN_NO = "nn-NO"  # Norwegian Nynorsk
    EN_US = "en-US"  # English (fallback)


# Base filename mappings (without extension)
FILENAME_MAP: dict[Format, dict[Locale, str]] = {
    Format.XLSX: {
        Locale.NB_NO: "sesjonplan",
        Locale.NN_NO: "sesjonsplan",
        Locale.EN_US: "season_plan",
    },
    Format.CSV: {
        Locale.NB_NO: "sesjonplan",
        Locale.NN_NO: "sesjonsplan",
        Locale.EN_US: "season_plan",
    },
    Format.ICS: {
        Locale.NB_NO: "sesjonplan",
        Locale.NN_NO: "sesjonsplan",
        Locale.EN_US: "season_plan",
    },
    Format.Spond: {
        Locale.NB_NO: "sesjonplan_spond",
        Locale.NN_NO: "sesjonsplan_spond",
        Locale.EN_US: "season_plan_spond",
    },
    Format.HTML: {
        Locale.NB_NO: "sesjonplan",
        Locale.NN_NO: "sesjonsplan",
        Locale.EN_US: "season_plan",
    },
}

# Special filename variants (overview, report, etc.)
VARIANT_MAP: dict[str, dict[Locale, str]] = {
    "overview": {
        Locale.NB_NO: "oversikt",
        Locale.NN_NO: "oversikt",
        Locale.EN_US: "overview",
    },
    "report": {
        Locale.NB_NO: "rapport",
        Locale.NN_NO: "rapport",
        Locale.EN_US: "report",
    },
    "games": {
        Locale.NB_NO: "kamper",
        Locale.NN_NO: "kampar",
        Locale.EN_US: "games",
    },
    "schedule_attachment": {
        Locale.NB_NO: "terminliste",
        Locale.NN_NO: "terminliste",
        Locale.EN_US: "schedule_attachment",
    },
    "cancelled": {
        Locale.NB_NO: "avlyste_turneringer",
        Locale.NN_NO: "avlysde_turneringar",
        Locale.EN_US: "cancelled_tournaments",
    },
    "manual_schedule": {
        Locale.NB_NO: "manuell_oppfolging",
        Locale.NN_NO: "manuell_oppgjin",
        Locale.EN_US: "manual_schedule",
    },
    "changes": {
        Locale.NB_NO: "endringslogg",
        Locale.NN_NO: "endringslogg",
        Locale.EN_US: "changes",
    },
    "calendars": {
        Locale.NB_NO: "kalendere",
        Locale.NN_NO: "kalendarer",
        Locale.EN_US: "calendars",
    },
    "input": {
        Locale.NB_NO: "pameldte_lag",
        Locale.NN_NO: "pameldte_lag",
        Locale.EN_US: "input",
    },
    "booking_reconciliation": {
        Locale.NB_NO: "booking_avstemming",
        Locale.NN_NO: "booking_avstemming",
        Locale.EN_US: "booking_reconciliation",
    },
    "public_history": {
        Locale.NB_NO: "publiseringshistorikk",
        Locale.NN_NO: "publiseringshistorikk",
        Locale.EN_US: "public_history",
    },
    "review_packets": {
        Locale.NB_NO: "klubbreview_pakker",
        Locale.NN_NO: "klubbreview_pakkar",
        Locale.EN_US: "review_packets",
    },
}


def get_localized_filename(
    fmt: Format,
    locale: Locale = Locale.NB_NO,
    variant: str | None = None,
) -> str:
    """Get localized filename for a format, optionally with a variant suffix."""
    ext = fmt.value
    if ext == "spond":
        ext = "xlsx"  # Spond exports are XLSX files

    if variant:
        base = VARIANT_MAP.get(variant, {}).get(locale, VARIANT_MAP.get(variant, {}).get(Locale.EN_US, variant))
    else:
        base = FILENAME_MAP.get(fmt, {}).get(locale, FILENAME_MAP.get(fmt, {}).get(Locale.EN_US, fmt.value))

    return f"{base}.{ext}"


def get_all_localized_filenames(locale: Locale = Locale.NB_NO) -> dict[str, str]:
    """Get all standard export filenames for a locale."""
    return {
        "xlsx": get_localized_filename(Format.XLSX, locale),
        "csv": get_localized_filename(Format.CSV, locale),
        "ics": get_localized_filename(Format.ICS, locale),
        "spond": get_localized_filename(Format.Spond, locale),
        "html": get_localized_filename(Format.HTML, locale),
        "html_report": get_localized_filename(Format.HTML, locale, "report"),
        "cancelled_html": get_localized_filename(Format.HTML, locale, "cancelled"),
        "manual_schedule": get_localized_filename(Format.HTML, locale, "manual_schedule"),
        "changes_html": get_localized_filename(Format.HTML, locale, "changes"),
        "calendars_html": get_localized_filename(Format.HTML, locale, "calendars"),
        "input_html": get_localized_filename(Format.HTML, locale, "input"),
        "spond_games": get_localized_filename(Format.Spond, locale, "schedule_attachment"),
        "csv_overview": get_localized_filename(Format.CSV, locale, "overview"),
    }


def parse_locale(locale_str: str | None) -> Locale:
    """Parse a locale string to Locale enum, defaulting to Norwegian Bokmål."""
    if not locale_str:
        return Locale.NB_NO
    locale_lower = locale_str.lower().replace("_", "-")
    for locale in Locale:
        if locale.value.lower() == locale_lower:
            return locale
    # Default to Norwegian Bokmål for any unrecognized locale
    return Locale.NB_NO