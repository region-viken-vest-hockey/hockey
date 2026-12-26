"""Participation and operator-waiver sections of manual_schedule.html.

Split out of :mod:`stage4_export_manual_schedule`, which re-exports both
renderers for existing callers.
"""

from __future__ import annotations

import html as _html
from typing import Any


def _participation_section_html(entries: list[dict[str, str]]) -> str:
    """Render the "Deltakelsesavvik" section listing participation shortfalls.

    issue #321: the final verifier's `manual_participation_placements` are
    counted in `publication_readiness`, so they must be visible to the
    operator on this same page instead of only in
    `plan.unresolved_participation_shortfalls` / the rules report -- an
    operator reviewing only this page would otherwise never see them. Kept
    as its own section/table (not merged into the booking table above)
    since these are team-level participation-count mismatches, not
    tournaments that need an arena/time slot.

    Multi-team clubs are grouped/annotated at club-pool level from the
    deterministic verifier classification: a genuine club/player-pool
    shortfall stays in the actionable table, while an aggregate-complete but
    uneven split (``intra_club_distribution``) is rendered as informational
    evidence rather than unresolved manual work.
    """
    if not entries:
        return ""

    def _sort_key(item: dict[str, str]) -> tuple:
        return (
            str(item.get("age_group", "")),
            str(item.get("club", "")),
            str(item.get("label", "")),
            str(item.get("half", "") or item.get("period", "")),
        )

    def _pool_cell(item: dict[str, str]) -> str:
        pool = item.get("club_pool")
        if not isinstance(pool, dict):
            return ""
        if int(pool.get("registered_team_count") or 0) < 2:
            return ""
        return f'{pool.get("club_pool_actual", "?")}/{pool.get("club_pool_target", "?")}'

    def _render_row(idx: int, item: dict[str, str]) -> str:
        club = str(item.get("club", "") or "")
        label = str(item.get("label", "") or "")
        age_group = str(item.get("age_group", "") or "")
        half = str(item.get("half", "") or item.get("period", "") or "")
        half_display = {
            "before_christmas": "Før jul",
            "after_christmas": "Etter jul",
        }.get(half, half or "Hele sesongen")
        actual = str(item.get("actual", "") or "")
        target = str(item.get("target", "") or "")
        category = str(item.get("category", "") or "")
        reason = str(item.get("reason", "") or "actual participation count does not match target")
        pool_note = ""
        pool = item.get("club_pool")
        if isinstance(pool, dict) and int(pool.get("registered_team_count") or 0) >= 2:
            pool_note = (
                f'Klubb-pool {pool.get("club_pool_actual", "?")}/{pool.get("club_pool_target", "?")} '
                f'({pool.get("registered_team_count")} lag): {pool.get("classification", "")}.'
            )
        evidence = item.get("same_date_capacity_evidence") or []
        if category == "participation_under_target_same_date_capacity" and evidence:
            evidence_bits = []
            for ev in evidence:
                if not isinstance(ev, dict):
                    continue
                ev_category = ev.get("category")
                if ev_category == "same_date_uniqueness_limit":
                    evidence_bits.append(
                        f"{ev.get('date', '')}: {ev.get('requested_slots', '?')} parallelle turneringer "
                        f"ønsket, {ev.get('feasible_slots', '?')} mulig med {ev.get('distinct_team_count', '?')} lag"
                    )
                elif ev_category == "same_date_participant_pool_capacity":
                    evidence_bits.append(
                        f"{ev.get('unplaced_participations', '?')} deltakelse(r) uten plass på "
                        f"{', '.join(str(d) for d in (ev.get('limiting_dates') or []))}"
                    )
            if evidence_bits:
                reason = f"{reason} ({'; '.join(evidence_bits)})"
        if pool_note:
            reason = f"{reason} {pool_note}"
        return (
            "<tr>"
            f"<td class=\"numeric-cell\">{idx}</td>"
            f"<td><strong>{_html.escape(age_group)}</strong></td>"
            f"<td>{_html.escape(club)}</td>"
            f"<td>{_html.escape(label)}</td>"
            f"<td>{_html.escape(half_display)}</td>"
            f"<td class=\"numeric-cell\">{_html.escape(actual)}/{_html.escape(target)}</td>"
            f"<td>{_html.escape(_pool_cell(item)) or '-'}</td>"
            f"<td>{_html.escape(reason)}</td>"
            "</tr>"
        )

    actionable = [item for item in entries if item.get("counts_as_unresolved_shortfall", True)]
    informational = [item for item in entries if not item.get("counts_as_unresolved_shortfall", True)]

    def _table(rows: list[str]) -> str:
        return (
            '<div class="table-wrap"><table class="report-table"><thead><tr>'
            "<th>#</th><th>Aldersgruppe</th><th>Klubb</th><th>Lag</th><th>Halvdel</th>"
            "<th>Faktisk/Mål</th><th>Klubb-pool</th><th>Årsak</th>"
            f"</tr></thead><tbody>{''.join(rows)}</tbody></table></div>"
        )

    actionable_rows = [
        _render_row(idx, item) for idx, item in enumerate(sorted(actionable, key=_sort_key), start=1)
    ]
    if not actionable_rows:
        actionable_rows.append(
            '<tr><td colspan="8" class="empty-cell">Ingen ubekreftede deltakelsesavvik.</td></tr>'
        )

    section = (
        '<section class="report-section" id="participationShortfalls">'
        '<div class="section-head"><div><p class="eyebrow">Deltakelse</p>'
        "<h2>Deltakelsesavvik som ikke fikk plass automatisk</h2></div>"
        f'<p class="section-note">{len(actionable)} lag deltar ikke det konfigurerte antallet ganger. '
        "Dette er ikke en ledig-istid-oppgave, men et planleggingsavvik som må vurderes før publisering.</p>"
        "</div>"
        f"{_table(actionable_rows)}"
    )

    if informational:
        info_rows = [
            _render_row(idx, item)
            for idx, item in enumerate(sorted(informational, key=_sort_key), start=1)
        ]
        section += (
            '<div class="section-head" style="margin-top:1.5rem"><div><p class="eyebrow">Informasjon</p>'
            "<h3>Fordeling mellom lag i samme klubb</h3></div>"
            f'<p class="section-note">{len(informational)} lag har en annen fordeling enn målet, '
            "men klubben har samlet sett fått sine deltakelsesplasser i aldersgruppen. "
            "Dette er en intern fordeling mellom lagene, ikke et manglende deltakelsesavvik.</p>"
            "</div>"
            f"{_table(info_rows)}"
        )
    section += "</section>"
    return section


def _waiver_section_html(entries: list[dict[str, Any]]) -> str:
    """Render the "Operator-godkjente unntak" section.

    A plan that only passes verification because an authorized operator
    explicitly waived a hard planning rule must not look identical to a plan
    that passed with no exception at all -- this section keeps the rule,
    exact scope, configured-vs-accepted value, reason and actor visible on
    the operator page.
    """
    entries = [item for item in entries or [] if isinstance(item, dict)]
    if not entries:
        return ""

    rule_labels = {
        "participation_hard_max_exceeded": "Deltakelsestak (hard maks) overskredet",
        "participation_target_exceeded": "Deltakelsestak overskredet",
    }
    half_labels = {
        "before_christmas": "Før jul",
        "after_christmas": "Etter jul",
    }

    rows: list[str] = []
    for idx, item in enumerate(entries, start=1):
        rule = str(item.get("rule", "") or "")
        team = item.get("team") or {}
        club = str(team.get("club", "") or "")
        label = str(team.get("label", "") or "")
        age_group = str(team.get("age_group", "") or "")
        half = half_labels.get(str(item.get("half", "") or ""), str(item.get("half", "") or "Hele sesongen"))
        configured = str(item.get("configured_value", "") or "")
        allowed = str(item.get("allowed_value", "") or "")
        tournament_id = str(item.get("tournament_id", "") or "-")
        reason = str(item.get("reason", "") or "")
        created_by = str(item.get("created_by", "") or "")
        created_at = str(item.get("created_at", "") or "")
        rows.append(
            "<tr>"
            f'<td class="numeric-cell">{idx}</td>'
            f"<td><strong>{_html.escape(age_group)}</strong></td>"
            f"<td>{_html.escape(club)}</td>"
            f"<td>{_html.escape(label)}</td>"
            f"<td>{_html.escape(half)}</td>"
            f'<td class="numeric-cell">{_html.escape(allowed)}/{_html.escape(configured)}</td>'
            f"<td>{_html.escape(tournament_id)}</td>"
            f"<td>{_html.escape(rule_labels.get(rule, rule))}</td>"
            f"<td>{_html.escape(reason)}</td>"
            f"<td>{_html.escape(created_by)}{(' &middot; ' + _html.escape(created_at)) if created_at else ''}</td>"
            "</tr>"
        )

    return (
        '<section class="report-section" id="operatorWaivers">'
        '<div class="section-head"><div><p class="eyebrow">Operatorunntak</p>'
        "<h2>Eksplisitt godkjente unntak fra harde planleggingsregler</h2></div>"
        f'<p class="section-note">{len(entries)} unntak er godkjent av operatør. '
        "Planen ville ellers blitt stoppet av verifiseringen. Unntaket gjelder kun nøyaktig "
        "det viste laget, halvdelen, turneringen og verdien.</p>"
        "</div>"
        '<div class="table-wrap"><table class="report-table"><thead><tr>'
        "<th>#</th><th>Aldersgruppe</th><th>Klubb</th><th>Lag</th><th>Halvdel</th>"
        "<th>Godkjent/Konfigurert</th><th>Turnering</th><th>Regel</th><th>Begrunnelse</th><th>Godkjent av</th>"
        f"</tr></thead><tbody>{''.join(rows)}</tbody></table></div>"
        "</section>"
    )
