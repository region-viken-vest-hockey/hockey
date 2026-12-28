"""HTML templates used by the season exporter and public viewers.

Each template is a standalone file loaded at import time.
"""

import json
from pathlib import Path

from tournament_scheduler.clubs.region import configured_region_clubs

_TEMPLATE_DIR = Path(__file__).parent
_BUILT_IN_CLUB_NAMES = [
    "Jar", "Frisk Asker", "Sandefjord", "Jutul", "Holmen", "Skien", "Ringerike", "Kongsberg", "Tonsberg", "Tønsberg",
]


def _load(name: str) -> str:
    """Load a template fragment from the templates directory."""
    return (_TEMPLATE_DIR / name).read_text(encoding="utf-8")


def _load_script(name: str) -> str:
    """Load a script with the club names that a team name can start with, the longest first."""
    region = configured_region_clubs()
    names = _BUILT_IN_CLUB_NAMES
    if region is not None:
        names = sorted({name for club in region for name in (club.club, *club.aliases)}, key=lambda n: (-len(n), n))
    names_json = json.dumps(names, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
    return _load(name).replace("$CLUB_NAMES_JSON$", names_json)


# The menu's own rules, also used by the viewers that carry their own stylesheet
MENU_CSS = _load("menu.css")

# Shared CSS for dark theme
STYLES_CSS = _load("styles.css") + MENU_CSS

# Navbar fragment (shared across pages)
NAVBAR = _load("navbar.html")

# Season plan specific sections
HEADER = _load("header.html")
SCORES = _load("scores.html")
METRICS = _load("metrics.html")
FILTERS = _load("filters.html")
COUNT_BAR = _load("count_bar.html")

# Team detail sections
TEAM_STATS = _load("team_stats.html")
TRAVEL_STATS = _load("travel_stats.html")
HEATMAP = _load("heatmap.html")
CLUB_DASHBOARD = _load("club_dashboard.html")
REVIEW_SUMMARY = _load("review_summary.html")
REPORT_OVERVIEW = _load("report_overview.html")

# Full page templates
PAGE_TEMPLATE = _load("page_template.html")
NOT_STARTED = _load("not_started.html")
ACTIVITY_VIEWER = _load("activity_viewer.html")
CALENDAR_VIEWER = _load("calendar_viewer.html")
INPUT_VIEWER = _load("input_viewer.html")
REGISTERED_TEAMS = _load("registered_teams.html")
PAGES_ROOT_INDEX = _load("pages_root_index.html")
PAGES_EMPTY_INDEX = _load("pages_empty_index.html")
MANUAL_SCHEDULE = _load("manual_schedule.html")
SEASON_CHANGES = _load("season_changes.html")
PUBLICATION_CHANGES = _load("publication_changes.html")

# JavaScript for interactivity
JAVASCRIPT = _load_script("script.js")
SHARED_JAVASCRIPT = _load_script("script_shared.js")
CANCELLED_JAVASCRIPT = _load("script_cancelled.js")
SCHEDULE_JAVASCRIPT = _load("script_schedule.js")
