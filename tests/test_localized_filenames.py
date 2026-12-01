"""Tests for localized filenames in export artifacts."""

from __future__ import annotations

from tournament_scheduler.application.formatters.filenames import (
    get_localized_filename,
    get_all_localized_filenames,
    parse_locale,
    Locale,
)
from tournament_scheduler.application.ports.formats import Format


class TestLocalizedFilenames:
    """Tests for Norwegian and English filename generation."""

    def test_norwegian_bokmal_filenames(self) -> None:
        """Norwegian Bokmål filenames use correct Norwegian terms."""
        filenames = get_all_localized_filenames(Locale.NB_NO)
        assert filenames["xlsx"] == "sesjonplan.xlsx"
        assert filenames["csv"] == "sesjonplan.csv"
        assert filenames["ics"] == "sesjonplan.ics"
        assert filenames["spond"] == "sesjonplan_spond.xlsx"
        assert filenames["html"] == "sesjonplan.html"
        assert filenames["html_report"] == "rapport.html"
        assert filenames["cancelled_html"] == "avlyste_turneringer.html"
        assert filenames["manual_schedule"] == "manuell_oppfolging.html"
        assert filenames["changes_html"] == "endringslogg.html"
        assert filenames["calendars_html"] == "kalendere.html"
        assert filenames["input_html"] == "pameldte_lag.html"
        assert filenames["spond_games"] == "terminliste.xlsx"
        assert filenames["csv_overview"] == "oversikt.csv"

    def test_english_filenames(self) -> None:
        """English filenames use correct English terms."""
        filenames = get_all_localized_filenames(Locale.EN_US)
        assert filenames["xlsx"] == "season_plan.xlsx"
        assert filenames["csv"] == "season_plan.csv"
        assert filenames["ics"] == "season_plan.ics"
        assert filenames["spond"] == "season_plan_spond.xlsx"
        assert filenames["html"] == "season_plan.html"
        assert filenames["html_report"] == "report.html"
        assert filenames["cancelled_html"] == "cancelled_tournaments.html"
        assert filenames["manual_schedule"] == "manual_schedule.html"
        assert filenames["changes_html"] == "changes.html"
        assert filenames["calendars_html"] == "calendars.html"
        assert filenames["input_html"] == "input.html"
        assert filenames["spond_games"] == "schedule_attachment.xlsx"
        assert filenames["csv_overview"] == "overview.csv"

    def test_norwegian_nynorsk_filenames(self) -> None:
        """Norwegian Nynorsk filenames use correct Nynorsk terms."""
        filenames = get_all_localized_filenames(Locale.NN_NO)
        assert filenames["xlsx"] == "sesjonsplan.xlsx"
        assert filenames["html"] == "sesjonsplan.html"
        assert filenames["html_report"] == "rapport.html"
        assert filenames["cancelled_html"] == "avlysde_turneringar.html"
        assert filenames["manual_schedule"] == "manuell_oppgjin.html"

    def test_parse_locale_defaults_to_norwegian(self) -> None:
        """Unknown locale defaults to Norwegian Bokmål."""
        assert parse_locale("unknown") == Locale.NB_NO
        assert parse_locale(None) == Locale.NB_NO
        assert parse_locale("") == Locale.NB_NO

    def test_parse_locale_case_insensitive(self) -> None:
        """Locale parsing is case insensitive."""
        assert parse_locale("NB-NO") == Locale.NB_NO
        assert parse_locale("nb_no") == Locale.NB_NO
        assert parse_locale("EN-US") == Locale.EN_US
        assert parse_locale("en_us") == Locale.EN_US

    def test_get_localized_filename_with_variant(self) -> None:
        """Variants produce correct localized names."""
        assert get_localized_filename(Format.HTML, Locale.NB_NO, "report") == "rapport.html"
        assert get_localized_filename(Format.HTML, Locale.NB_NO, "cancelled") == "avlyste_turneringer.html"
        assert get_localized_filename(Format.CSV, Locale.NB_NO, "overview") == "oversikt.csv"
        assert get_localized_filename(Format.Spond, Locale.NB_NO, "schedule_attachment") == "terminliste.xlsx"