"""Excel tournament reader for extracting tournament and team information."""

from datetime import date
from typing import Set, List, Optional
import logging
import openpyxl
from openpyxl.worksheet.worksheet import Worksheet
from tournament_scheduler.models import TournamentInfo
from tournament_scheduler.utils.date_parser import DateParser
from tournament_scheduler.utils.worksheets import active_worksheet

logger = logging.getLogger(__name__)


class ExcelTournamentError(RuntimeError):
    """Raised when the Excel source cannot be read or has no tournament for a date.

    Library code raises this instead of terminating the process; the caller
    decides how to report it and what exit status to use.
    """


class ExcelTournamentReader:
    """Reads tournament and team data from Excel files."""

    def __init__(self, file_path: str, date_parser: DateParser):
        """Initialize Excel reader.

        Args:
            file_path: Path to Excel file
            date_parser: DateParser instance for consistent date parsing
        """
        self.file_path = file_path
        self.date_parser = date_parser
        self.worksheet: Optional[Worksheet] = None

    def _load_workbook(self) -> Worksheet:
        """Load the workbook if not already loaded and return its active sheet."""
        if self.worksheet is None:
            try:
                workbook = openpyxl.load_workbook(self.file_path, data_only=True)
                self.worksheet = active_worksheet(workbook)
            except FileNotFoundError as e:
                raise ExcelTournamentError(f"Feil: Excel-fil ikke funnet: {self.file_path}") from e
            except Exception as e:
                raise ExcelTournamentError(f"Feil: Kunne ikke åpne Excel-fil: {e}") from e
        return self.worksheet

    def get_all_tournament_dates(self) -> Set[date]:
        """Get all tournament dates from Excel file.

        Returns:
            Set of dates containing tournaments
        """
        worksheet = self._load_workbook()
        dates = set()

        for row in worksheet.iter_rows(min_row=1, values_only=True):
            for cell in row:
                parsed = self.date_parser.parse_datetime_cell(cell)
                if parsed:
                    dates.add(parsed.date())

        return dates

    def get_tournament_info(self, tournament_date: date) -> TournamentInfo:
        """Get tournament information for a specific date.

        Args:
            tournament_date: Date to find tournament for

        Returns:
            TournamentInfo with teams and details

        Raises:
            ExcelTournamentError: If no tournament found on the specified date
        """
        teams = self.extract_teams_for_date(tournament_date)
        location = self._extract_location_for_date(tournament_date)

        if not teams:
            available_dates = sorted(self.get_all_tournament_dates())
            message = f"Feil: Ingen turnering funnet på {tournament_date.strftime('%Y-%m-%d')} i Excel-fil"
            if available_dates:
                listed = "\n".join(f"  - {d.strftime('%Y-%m-%d')}" for d in available_dates[:10])
                message += f"\nTilgjengelige turneringsdatoer i filen:\n{listed}"
                if len(available_dates) > 10:
                    message += f"\n  ... og {len(available_dates) - 10} flere datoer"
            raise ExcelTournamentError(message)

        # Library code must not write to stdout: this runs beneath --json commands.
        logger.debug(
            "Turneringsdetaljer for %s: lokasjon=%s, lag=%d (%s)",
            tournament_date.strftime("%Y-%m-%d"),
            location or "-",
            len(teams),
            ", ".join(teams),
        )

        return TournamentInfo(
            date=tournament_date,
            name=f"Tournament on {tournament_date.strftime('%Y-%m-%d')}",
            teams=teams,
            location=location
        )

    def extract_teams_for_date(self, tournament_date: date) -> List[str]:
        """Extract all teams participating in tournament on specified date.

        Args:
            tournament_date: Date to extract teams for

        Returns:
            List of team names
        """
        worksheet = self._load_workbook()
        teams = []
        found_date_row = None

        # Find the row containing the tournament date
        for row_idx, row in enumerate(worksheet.iter_rows(min_row=1, values_only=True), start=1):
            for cell in row:
                parsed = self.date_parser.parse_datetime_cell(cell)
                if parsed and parsed.date() == tournament_date:
                    found_date_row = row_idx
                    break
            if found_date_row:
                break

        if not found_date_row:
            return teams

        # Look for "Deltagende lag:" or team names in subsequent rows
        # Team names typically appear after the date row
        max_rows_to_check = 30
        for row_idx in range(found_date_row, min(found_date_row + max_rows_to_check, worksheet.max_row + 1)):
            row = list(worksheet.iter_rows(min_row=row_idx, max_row=row_idx, values_only=True))[0]

            # Stop if we hit another date (next tournament)
            for cell in row:
                parsed = self.date_parser.parse_datetime_cell(cell)
                if parsed and parsed.date() != tournament_date:
                    return teams

            # Check for start of next tournament section
            for cell in row:
                if cell and isinstance(cell, str):
                    cell_lower = cell.lower()
                    # Stop if we hit headers for next tournament
                    if 'turnering nr' in cell_lower or cell_lower == 'arrangør':
                        return teams

            # Extract team names
            for cell in row:
                if cell and isinstance(cell, str):
                    cell_str = str(cell).strip()

                    # Skip header rows and common non-team entries
                    skip_patterns = [
                        'deltagende lag', 'runde nr', 'kampstart', 'kamp nr',
                        'bane nr', 'hjemmelag', 'bortelag', 'dato', 'kl',
                        'dommerkommisjon', 'lederstevne', 'møtetid', 'kamp',
                        'turnering', 'serie', 'arrangør'
                    ]

                    if any(pattern in cell_str.lower() for pattern in skip_patterns):
                        continue

                    # Skip entries that look like "Team - Venue" format
                    # (e.g., "Frisk Asker - Askerhallen")
                    if ' - ' in cell_str:
                        parts = cell_str.split(' - ')
                        if len(parts) == 2 and any(keyword in parts[1].lower() for keyword in ['hall', 'arena', 'forum']):
                            continue

                    # Skip empty strings and numbers
                    if not cell_str or cell_str.isdigit():
                        continue

                    # Skip single characters or very short strings
                    if len(cell_str) < 3:
                        continue

                    # Skip time patterns (HH:MM)
                    if ':' in cell_str and len(cell_str) <= 5:
                        continue

                    # Check if this looks like a team name
                    # Team names often contain letters and may have numbers
                    if any(c.isalpha() for c in cell_str):
                        # Check if it's not already in the list
                        if cell_str not in teams:
                            teams.append(cell_str)

        return teams

    def _extract_location_for_date(self, tournament_date: date) -> Optional[str]:
        """Extract location information for a tournament on specified date.

        Args:
            tournament_date: Date to extract location for

        Returns:
            Location string if found, None otherwise
        """
        worksheet = self._load_workbook()
        found_date_row = None

        # Find the row containing the tournament date
        for row_idx, row in enumerate(worksheet.iter_rows(min_row=1, values_only=True), start=1):
            for cell in row:
                parsed = self.date_parser.parse_datetime_cell(cell)
                if parsed and parsed.date() == tournament_date:
                    found_date_row = row_idx
                    break
            if found_date_row:
                break

        if not found_date_row:
            return None

        # Look in nearby rows for location keywords
        for row_idx in range(max(1, found_date_row - 5), min(found_date_row + 10, worksheet.max_row + 1)):
            row = list(worksheet.iter_rows(min_row=row_idx, max_row=row_idx, values_only=True))[0]
            for cell in row:
                if cell and isinstance(cell, str):
                    cell_lower = cell.lower()
                    # Common location keywords
                    if any(keyword in cell_lower for keyword in ['hall', 'arena', 'forum', 'isforum', 'ishall']):
                        return cell.strip()

        return None
