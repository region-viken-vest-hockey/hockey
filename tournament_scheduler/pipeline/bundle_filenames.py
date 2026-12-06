"""One local-bundle filename catalog, shared by delivery, README and docs."""
from __future__ import annotations

from enum import Enum
from tournament_scheduler.application.ports.formats import Format


class Locale(str, Enum):
    NB_NO = "nb-NO"
    NN_NO = "nn-NO"
    EN_US = "en-US"


# (Bokmål, Nynorsk, English); names intentionally ASCII for portable sharing.
VARIANTS = {
    "overview": ("oversikt", "oversikt", "overview"),
    "report": ("rapport", "rapport", "report"),
    "games": ("kamper", "kampar", "games"),
    "schedule_attachment": ("terminliste", "terminliste", "schedule_attachment"),
    "cancelled": ("avlyste_turneringer", "avlysde_turneringar", "cancelled_tournaments"),
    "manual_schedule": ("manuell_oppfolging", "manuell_oppfolging", "manual_schedule"),
    "changes": ("endringslogg", "endringslogg", "changes"),
    "calendars": ("kalendere", "kalendrar", "calendars"),
    "input": ("pameldte_lag", "pamelde_lag", "input"),
    "booking_reconciliation": ("booking_avstemming", "booking_avstemming", "booking_reconciliation"),
    "public_history": ("publiseringshistorikk", "publiseringshistorikk", "public_history"),
    "review_packets": ("klubbenes_vurderingspakker", "klubbane_sine_vurderingspakkar", "review_packets"),
}


def get_localized_filename(fmt: Format, locale: Locale = Locale.NB_NO,
                           variant: str | None = None) -> str:
    index = list(Locale).index(locale)
    base = VARIANTS.get(variant, (variant,) * 3)[index] if variant else (
        "season_plan" if locale == Locale.EN_US else "sesongplan"
    )
    if fmt == Format.Spond and not variant:
        base += "_spond"
    return f"{base}.{'xlsx' if fmt == Format.Spond else fmt.value}"


# Canonical source filename -> (format, localized variant).
CATALOG = {
    "season_plan.html": (Format.HTML, None),
    "season_plan_report.html": (Format.HTML, "report"),
    "cancelled_tournaments.html": (Format.HTML, "cancelled"),
    "season_changes.html": (Format.HTML, "changes"),
    "manual_schedule.html": (Format.HTML, "manual_schedule"),
    "calendars.html": (Format.HTML, "calendars"),
    "input.html": (Format.HTML, "input"),
    "season_plan.ics": (Format.ICS, None),
    "season_plan.xlsx": (Format.XLSX, None),
    "season_plan.csv": (Format.CSV, None),
    "season_plan_overview.csv": (Format.CSV, "overview"),
    "season_plan_spond.xlsx": (Format.Spond, None),
    "season_plan_spond_games.xlsx": (Format.Spond, "schedule_attachment"),
}


def localized_names(locale: Locale) -> dict[str, str]:
    return {source: get_localized_filename(fmt, locale, variant)
            for source, (fmt, variant) in CATALOG.items()}


def get_all_localized_filenames(locale: Locale = Locale.NB_NO) -> dict[str, str]:
    aliases = ("html", "html_report", "cancelled_html", "changes_html", "manual_schedule",
               "calendars_html", "input_html", "ics", "xlsx", "csv", "csv_overview", "spond", "spond_games")
    return dict(zip(aliases, localized_names(locale).values(), strict=True))


def parse_locale(value: str | None) -> Locale:
    """Case-insensitive; ``nb_NO`` is accepted deliberately. Unknown locales are rejected, never defaulted."""
    normalized = (value or "nb-NO").lower().replace("_", "-")
    for loc in Locale:
        if loc.value.lower() == normalized:
            return loc
    raise ValueError(f"unsupported locale {value!r}; choose one of {', '.join(l.value for l in Locale)}")


def bundle_readme(locale: Locale, installed: dict[str, str]) -> str:
    main = installed["season_plan.html"]
    if locale == Locale.EN_US:
        title = "Season plan — local sharing"
        instructions = (
            f"Open `{main}` in a browser after extracting the complete ZIP.\n"
            "Keep the entire folder together. No network or hosting is needed.\n"
            "Private sharing is not public publication. Uploading to WordPress (also in an iframe)\n"
            "is public dissemination: review the exact bundle, privacy report, parity, current\n"
            "canonical revision and semantic audit, and obtain operator publication authorization first.\n"
            "Booking approvals confirm/lock club ice bookings; they do not gate local sharing."
        )
    elif locale == Locale.NN_NO:
        title = "Sesongplan — lokal deling"
        instructions = (
            f"Opne `{main}` i ein nettlesar etter at heile ZIP-fila er pakka ut.\n"
            "Hald heile mappa samla. Nettverk og hosting er ikkje nødvendig.\n"
            "Privat deling er ikkje offentleg publisering. Opplasting til WordPress (også i iframe)\n"
            "er offentleg spreiing: gjennomgå den eksakte pakka, personvernrapporten, paritet,\n"
            "gjeldande kanonisk revisjon og semantisk revisjon; innhent publiseringsløyve frå operatøren.\n"
            "Bookinggodkjenning stadfestar/låser istida til klubben; ho er ikkje eit krav for lokal deling."
        )
    else:
        title = "Sesongplan — lokal deling"
        instructions = (
            f"Åpne `{main}` i en nettleser etter at hele ZIP-filen er pakket ut.\n"
            "Hold hele mappen samlet. Nettverk og hosting er ikke nødvendig.\n"
            "Privat deling er ikke offentlig publisering. Opplasting til WordPress (også i iframe)\n"
            "er offentlig spredning: gjennomgå den eksakte pakken, personvernrapporten, paritet,\n"
            "gjeldende kanonisk revisjon og semantisk revisjon; innhent operatørens publiseringstillatelse.\n"
            "Bookinggodkjenning bekrefter/låser klubbens istid; den er ikke et krav for lokal deling."
        )
    navigation = "\n".join(f"- [{name}]({name})" for name in installed.values())
    return f"# {title}\n\n{instructions}\n\n{navigation}\n"


def filename_table() -> str:
    """Generated documentation fragment; tested against the installed catalog."""
    rows = ["| Source | nb-NO | nn-NO | en-US |", "|---|---|---|---|"]
    for source in CATALOG:
        rows.append("| " + " | ".join([source, *(localized_names(loc)[source] for loc in Locale)]) + " |")
    return "\n".join(rows)
