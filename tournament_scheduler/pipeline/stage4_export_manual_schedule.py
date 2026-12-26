"""Renders manual_schedule.html -- the "Må planlegges manuelt" view."""

from __future__ import annotations

import html as _html
from typing import Any

from ..models import SeasonPlan
from ..html.data_computation import (
    ICON_BAR_CHART,
    ICON_CALENDAR,
    ICON_CLIPBOARD,
    ICON_USERS,
    ICON_WARNING,
    season_label,
)
from ..html.templates import MANUAL_SCHEDULE, STYLES_CSS
from .manual_schedule_sections import _participation_section_html, _waiver_section_html
from .manual_work_items import (
    CATEGORY_LABELS,
    build_work_items,
    format_date_label,
    render_candidate_weekends_html,
    render_findings_html,
)

MANUAL_SCHEDULE_FILENAME = "manual_schedule.html"

# Only these structured categories represent genuine manual ice-time/booking
# work and belong in the booking table (`$ROWS$`). Participation-target
# deviations (over or under) are team-level planning-quality signals, not
# ice-booking tasks -- they render in their own section instead (see
# `_participation_section_html`), never mixed into this table even if a
# caller passes one in via `manual_entries`.
MANUAL_SCHEDULE_CATEGORIES = frozenset(
    {
        "arena_collision",
        "manual_calendar_verification",
        "manual_hosting_obligation",
        "manual_external_conflict",
        "manual_tournament_placement",
    }
)


def _manual_schedule_html(
    plan: SeasonPlan,
    *,
    manual_entries: list[dict[str, str]] | None = None,
    candidate_weekends_by_tournament: dict[str, dict] | None = None,
    participation_entries: list[dict[str, str]] | None = None,
    waiver_entries: list[dict[str, Any]] | None = None,
    completed_entry_count: int = 0,
    generated_at: str = "",
    input_path: str = "",
    date_range: str = "",
    source_count: int = 0,
    event_count: int = 0,
    blocked: list[str] | None = None,
    scrape_age: str = "",
    calendars_href: str = "",
    season_plan_href: str = "",
    report_href: str = "",
    input_href: str = "",
) -> str:
    """Render the dedicated “Må planlegges manuelt” page.

    Lists everything that cannot be treated as auto-confirmed hall time:

    - tournaments that ended up with a same-arena/sequence overflow collision
      during host/time assignment (the auto-planner already tried to shift
      them; hall time must be booked by hand or the plan re-run), and
    - tournaments hosted by clubs whose calendar source could not be scraped
      (they still receive their share of home tournaments, but the assigned
      start time is provisional — the istid must be booked/verified manually).

    Each entry carries a ``type`` (Grunn) so the arena scheduler can see why
    it must act.

    ``participation_entries`` (issue #321) renders as a separate section
    below the booking table -- team-level participation-target shortfalls
    that `publication_readiness` counts as an operator-facing finding, but
    that are not themselves an ice-time/booking task.
    """
    from ..html.data_computation import (
        build_nav_status,
        canonical_rvv_club_name,
        compute_team_game_counts,
    )

    # Filter on the structured category, not the rendered reason text -- a
    # participation-target deviation must never inflate this page's count
    # even if a caller forgets to filter it out first. Grouping then collapses
    # several findings for one underlying tournament/obligation into a single
    # operator work item so the headline is a work count, not an evidence-row
    # count.
    filtered = [e for e in (manual_entries or []) if e.get("category") in MANUAL_SCHEDULE_CATEGORIES]
    work_items = build_work_items(filtered, candidate_weekends_by_tournament)
    rows: list[str] = []
    for idx, item in enumerate(work_items, start=1):
        arena = str(item.get("arena", "") or "")
        raw_host = str(item.get("host_club", "") or "")
        host = canonical_rvv_club_name(raw_host) if raw_host else ""
        if not host or host == "-":
            host = raw_host or arena or "?"
        tournament_id = str(item.get("tournament_id", "") or "")
        age_group = str(item.get("age_group", "") or "")
        date_val = str(item.get("date", "") or "")
        interval = str(item.get("interval", "") or "")
        if not interval and date_val:
            interval = format_date_label(date_val) or date_val
        if item.get("unconfirmed"):
            # A placement that was never verified must not read as an
            # established hall/time booking; the arena/time are proposals.
            if arena:
                arena_cell = f"Ikke bekreftet (foreslått: {arena})"
            else:
                arena_cell = "Ikke bekreftet"
            interval_cell = "Ikke bekreftet"
        else:
            arena_cell = arena
            interval_cell = interval
        categories = item.get("categories") or []
        category_cell = " · ".join(str(CATEGORY_LABELS.get(name, name)) for name in categories) or "-"
        conflict_cell = ", ".join(item.get("conflicting") or []) or "-"
        detail = render_findings_html(item.get("findings") or [])
        detail += render_candidate_weekends_html(item.get("candidate_weekends"))
        rows.append(
            "<tr>"
            f"<td class=\"numeric-cell\">{idx}</td>"
            f"<td>{_html.escape(tournament_id or '-')}</td>"
            f"<td>{_html.escape(date_val or '-')}</td>"
            f"<td><strong>{_html.escape(age_group)}</strong></td>"
            f"<td>{_html.escape(host)}</td>"
            f"<td>{_html.escape(arena_cell)}</td>"
            f"<td>{_html.escape(interval_cell)}</td>"
            f"<td>{_html.escape(category_cell)}</td>"
            f"<td>{_html.escape(conflict_cell)}</td>"
            f"<td>{detail}</td>"
            "</tr>"
        )
    if not rows:
        rows.append('<tr><td colspan=\"10\" class=\"empty-cell\">Ingen turneringer trenger manuell planlegging.</td></tr>')

    rows_html = "".join(rows)

    def _nav_link(href: str, label: str, icon: str, active: bool = False) -> str:
        cls = "active" if active else ""
        return f'<a href="{_html.escape(href)}" class="{cls}"><span class="nav-icon">{icon}</span> {_html.escape(label)}</a>'

    calendar_nav = _nav_link(calendars_href, "Skrapede kalendere", ICON_CALENDAR) if calendars_href else ""
    season_plan_nav = (
        _nav_link(season_plan_href, "Sesongplan", ICON_CLIPBOARD) if season_plan_href else ""
    )
    report_nav = _nav_link(report_href, "Regler", ICON_BAR_CHART) if report_href else ""
    manual_nav = _nav_link(MANUAL_SCHEDULE_FILENAME, "Må planlegges manuelt", ICON_WARNING, active=True)
    input_nav = _nav_link(input_href, "Påmeldte lag", ICON_USERS) if input_href else ""

    scrape_meta = build_nav_status(
        tournament_count=len(plan.tournaments),
        game_count=sum(len(t.games) for t in plan.tournaments),
        # Same team-identity count as the season-plan navbar
        # (``compute_team_game_counts`` keys on club+age_group+label, so two
        # age groups reusing a label are two teams, not one).
        team_count=len(compute_team_game_counts(plan)),
        source_count=source_count,
        event_count=event_count,
        timestamp=f"Data: {scrape_age}" if scrape_age else "",
    )
    if scrape_meta:
        scrape_meta = f'<span class="meta-nav">{scrape_meta}</span>'

    subtitle = "RVV Hockey &mdash; manuelt behov"
    if season_label(plan):
        subtitle = f"{_html.escape(season_label(plan))} &mdash; manuelt behov"

    extra_note = ""
    if blocked:
        names = ", ".join(str(item) for item in blocked)
        extra_note = (
            '<div class="report-action report-action--warn"><strong>Datagrunnlag</strong>'
            f"<p>{_html.escape(names)} var utilgjengelig under skraping; husk å følge opp manuelt.</p></div>"
        )

    if completed_entry_count:
        extra_note += (
            '<div class="report-action"><strong>Gjennomførte turneringer</strong>'
            f"<p>{completed_entry_count} funn gjelder turneringer som allerede er spilt og "
            "krever ingen oppfølging; de er utelatt fra denne listen.</p></div>"
        )

    hidden_parts: list[str] = []
    if date_range:
        hidden_parts.append(f"Periode: {date_range}")
    if generated_at:
        hidden_parts.append(f"Generert: {generated_at}")
    if input_path:
        hidden_parts.append(f"Input: {input_path}")

    participation_section = _participation_section_html(list(participation_entries or []))
    waiver_section = _waiver_section_html(list(waiver_entries or []))
    # issue #321: the hero count/copy above is specifically about ice-time
    # booking work (see the module docstring's `MANUAL_SCHEDULE_CATEGORIES`
    # note), so it stays scoped to the booking work items -- participation
    # findings get their own count in `_participation_section_html`'s section
    # note, which must equal
    # `publication_readiness.reasons[participation_shortfalls]` independently
    # rather than being folded into this unrelated headline. The headline
    # count is distinct work items, and the finding count is shown separately
    # so several findings for one intervention never inflate it.
    entry_count = str(len(work_items))
    finding_count = str(sum(len(item.get("findings") or []) for item in work_items))
    parts = {
        "$STYLES$": STYLES_CSS,
        "$CALENDAR_NAV$": calendar_nav,
        "$SEASON_PLAN_NAV$": season_plan_nav,
        "$REPORT_NAV$": report_nav,
        "$MANUAL_NAV$": manual_nav,
        "$INPUT_NAV$": input_nav,
        "$SCRAPE_META$": scrape_meta,
        "$ICON_WARNING$": ICON_WARNING,
        "$SUBTITLE$": subtitle,
        "$ENTRY_COUNT$": entry_count,
        "$FINDING_COUNT$": finding_count,
        "$EXTRA_NOTE$": extra_note,
        "$ROWS$": rows_html,
        "$PARTICIPATION_SECTION$": participation_section,
        "$WAIVER_SECTION$": waiver_section,
        "$HIDDEN_CONTEXT$": _html.escape(" · ".join(hidden_parts)),
    }
    html = MANUAL_SCHEDULE
    for token, value in parts.items():
        html = html.replace(token, value)
    return html
