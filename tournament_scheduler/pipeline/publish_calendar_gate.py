"""Stop a season publication that contradicts the club calendars.

A mismatch stops the publication until it is corrected or a person names it with
``--accept-calendar-mismatch``. What the calendars could not answer never stops it, but
is written on every publish result, so a preview never looks more certain than it is.
The full report is saved in the work directory; no conclusion depends on written prose.
"""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable, Collection, Mapping

from tournament_scheduler.booking.calendar_agreement import (
    AWAITING_HOST,
    CALENDAR_INCOMPLETE,
    CALENDAR_OMITS_TOURNAMENTS,
    CALENDAR_UNUSABLE,
    CANCELLATION_UNCHECKED,
    CANCELLED_BUT_BOOKED,
    CANCELLED_SLOT_IN_USE,
    CANCELLED_WAITING_FOR_CLUB,
    DAY_NOT_READ,
    EVENT_NOT_IN_SEASON,
    MISSING_FROM_SEASON,
    NOT_IN_CALENDAR,
    OTHER_SLOT,
    UNCLEAR_EVENT,
)

if TYPE_CHECKING:
    from .capability_result import CapabilityResult

    Decorate = Callable[[CapabilityResult], CapabilityResult]

REPORT_FILENAME = "calendar_agreement.json"
_ROUTINE_PUBLIC_PATHS = (
    "latest/activities.json", "latest/activities/", "latest/registered-teams.json", "latest/registered-teams/",
)
_TEXT = {
    CANCELLED_BUT_BOOKED: "er avlyst i sesongen, men istiden står fortsatt i klubbens kalender",
    CANCELLED_WAITING_FOR_CLUB: "er avlyst. Vi venter på at klubben fjerner den fra kalenderen sin",
    MISSING_FROM_SEASON: "er publisert, men finnes ikke lenger i sesongen",
    EVENT_NOT_IN_SEASON: "står i klubbens kalender, men ikke i sesongen",
    NOT_IN_CALENDAR: "står i sesongen, men ikke i klubbens kalender",
    OTHER_SLOT: "står på et annet tidspunkt i klubbens kalender",
    UNCLEAR_EVENT: "har en kalenderhendelse som ikke entydig er denne turneringen",
    AWAITING_HOST: "er et nytt forslag som verten ikke har booket ennå",
    CALENDAR_OMITS_TOURNAMENTS: "klubbens kalender viser ikke turneringer",
    CALENDAR_UNUSABLE: "klubbens kalender kan ikke brukes som bevis",
    CALENDAR_INCOMPLETE: "klubbens kalender er ikke lest fullstendig",
    DAY_NOT_READ: "klubbens kalender er ikke lest for denne dagen",
    CANCELLED_SLOT_IN_USE: "er nylig avlyst, men en annen hendelse står på istiden i klubbens kalender",
    CANCELLATION_UNCHECKED: "er nylig avlyst, men kalenderen kan ikke vise om istiden er avbestilt",
}


def changes_only_routine_assets(diff: Mapping[str, Collection[str]]) -> bool:
    """True when a /latest/ diff touches only non-season pages, so no season gate applies."""

    return all(
        any(path.startswith(item) if item.endswith("/") else path == item for item in _ROUTINE_PUBLIC_PATHS)
        for kind in ("add", "update", "remove")
        for path in diff.get(kind, [])
    )


def apply_publish_calendar_gate(
    *,
    work_dir: str,
    repo_dir: str,
    manifest: dict[str, Any] | None,
    accepted: Collection[str],
    bundle_result: "CapabilityResult",
    decorate: "Decorate",
) -> "tuple[CapabilityResult | None, Decorate]":
    """Return the blocking result, if any, and *decorate* extended with the calendar evidence."""

    from .capability_result import CapabilityResult
    from .export_parity.gate import is_canonical_season_manifest

    if manifest is None or not is_canonical_season_manifest(manifest):
        return None, decorate
    season = str(manifest.get("canonical_season") or "")
    try:
        report = _agreement(season, repo_dir, accepted)
        report_path = Path(work_dir) / REPORT_FILENAME
        report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
    except Exception as exc:  # noqa: BLE001 - an unread comparison must stop, never pass as agreement.
        return decorate(CapabilityResult.blocked(
            "Publisering blokkert: sesongen kunne ikke sammenlignes med klubbenes kalendere.",
            capability="pages_publish",
            problems=[f"{type(exc).__name__}: {exc}"],
            evidence=["calendar_agreement_status=error"],
            suggested_actions=[f"Kjør 'rvv-miniputt season calendar-agreement --season {season}' og rett feilen."],
            artifacts=list(bundle_result.artifacts),
        )), decorate

    evidence, notes = [*_evidence(report), f"calendar_agreement_report={report_path}"], _notes(report)

    def with_calendar_evidence(result: "CapabilityResult") -> "CapabilityResult":
        result = decorate(result)
        result.summary = f"{result.summary} {_summary(report)}"
        result.evidence = [*result.evidence, *evidence]
        result.problems = [*result.problems, *notes]
        return result

    if not report["mismatches"]:
        return None, with_calendar_evidence
    return with_calendar_evidence(CapabilityResult.blocked(
        f"Publisering stoppet: sesongen og klubbenes kalendere er uenige på {len(report['mismatches'])} punkt(er).",
        capability="pages_publish",
        problems=[_line(row) for row in report["mismatches"]],
        suggested_actions=[
            "Les kalenderne på nytt med 'season refresh-calendars', og rett turneringen eller bookingen som er feil.",
            "Kan en kalenderhendelse likevel være turneringen, vurder den med 'season judge-calendar-events'.",
            "Gjelder kalenderhendelsen ikke RVV, registrer det med 'season review-calendar-event'.",
            "Skal avviket likevel publiseres, navngi det med '--accept-calendar-mismatch <id>'.",
        ],
        artifacts=list(bundle_result.artifacts),
    )), with_calendar_evidence


def _agreement(season: str, repo_dir: str, accepted: Collection[str]) -> dict[str, Any]:
    from tournament_scheduler.application.canonical_season.calendars.agreement import season_calendar_agreement
    from tournament_scheduler.application.canonical_season_service import CanonicalSeasonService

    # The season that this publication seals; see publication_lifecycle.
    service = CanonicalSeasonService(root=Path(repo_dir) / "season")
    return season_calendar_agreement(service, season=season, as_of=date.today(), accepted=accepted)


def _summary(report: Mapping[str, Any]) -> str:
    return (
        f"Kalendersjekk: {report['in_calendar_count']} av {report['upcoming_tournament_count']} kommende turneringer "
        f"funnet i klubbens kalender, {len(report['unverified'])} ikke bekreftet, {len(report['mismatches'])} avvik."
    )


def _line(row: Mapping[str, Any]) -> str:
    event = row["event"]
    what = " ".join(part for part in (row["id"], row["age_group"], row["club"], row["date"], row["start"]) if part)
    seen = f" (kalender: {event['date']} {event['start']}-{event['end']} \"{event['title']}\")" if event else ""
    return f"{what}: {_TEXT[row['code']]}{seen}"


def _evidence(report: Mapping[str, Any]) -> list[str]:
    return [
        f"calendar_agreement_status={report['status']}",
        f"calendar_tournaments_found={report['in_calendar_count']}/{report['upcoming_tournament_count']}",
        f"calendar_mismatches={','.join(row['id'] for row in report['mismatches'])}",
        f"calendar_mismatches_accepted={','.join(row['id'] for row in report['accepted_mismatches'])}",
        f"calendar_unverified={','.join(row['id'] for row in report['unverified'])}",
    ]


def _notes(report: Mapping[str, Any]) -> list[str]:
    """What a person must know even when nothing contradicts the season."""

    notes = [f"Godkjent avvik: {_line(row)}" for row in report["accepted_mismatches"]]
    if report["clubs_not_fresh"]:
        oldest = min(str(report["calendars_read"].get(club) or "ukjent")[:16] for club in report["clubs_not_fresh"])
        notes.append(
            f"Kalenderne er ikke lest nylig (eldste lesing {oldest}): {', '.join(report['clubs_not_fresh'])}. "
            "Endringer etter det er ikke sjekket."
        )
    notes += [
        f"Liten tidsforskjell: {row['id']} {row['club']} {row['date']} er planlagt {row['planned_time']['start']}-"
        f"{row['planned_time']['end']}, kalenderen viser {row['event']['start']}-{row['event']['end']}"
        for row in report["in_calendar"] if row["time_differs"]
    ]
    notes += [f"Ikke bekreftet av kalender: {_line(row)}" for row in report["unverified"]]
    return notes


__all__ = ["REPORT_FILENAME", "apply_publish_calendar_gate", "changes_only_routine_assets"]
