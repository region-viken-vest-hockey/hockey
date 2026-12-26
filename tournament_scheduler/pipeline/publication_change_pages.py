"""Write the per-publication change pages under ``history/changes/`` on the Pages branch.

Each page belongs to one publication event, identified by its publication time in
the Pages log. Run ids cannot identify it, because older runs were published more
than once under the same id.

Evidence is retained only after the push, since it names the pushed commit. The
publication being made therefore gets its page from a pending record: the delta
that the evidence owner computes for the same canonical revision before the push
(:func:`tournament_scheduler.pipeline.publication_lifecycle.pending_change_record`).
Earlier publications are rendered from their retained records. Both kinds have the
same shape and go through the same projection and renderer, so the next publish
rewrites the page from the retained record without a visible difference.

A page is only written when it can be written correctly. Otherwise an existing
page is left alone, and ``/history/`` shows that no details are stored.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from .club_messages import club_messages, expire_section, render_section
from .publication_changes_view import render_html

CHANGES_DIRECTORY = "changes"

logger = logging.getLogger(__name__)


def change_page_slug(published_at: str) -> str:
    """Directory name for the publication made at *published_at* (ISO-8601 UTC)."""

    return re.sub(r"[^0-9T]", "", published_at.removesuffix("+00:00")) + "Z"


def entries_by_id(entries: Any) -> dict[str, Mapping[str, Any]]:
    return {
        str(entry.get("tournament_id") or entry.get("id") or ""): entry
        for entry in entries or []
        if isinstance(entry, Mapping)
    }


def retained_change_records(season_root: Path) -> dict[str, dict[str, Any]]:
    """Change records from intact retained evidence, keyed by the published Pages commit."""

    from ..application.canonical_season.evidence_gap import retained_record_is_intact
    from ..application.canonical_season.store_facade import load_decisions
    from ..publication.baseline import publication_history
    from ..publication.evidence import list_publication_evidence

    records: dict[str, dict[str, Any]] = {}
    for season_dir in sorted(path for path in season_root.glob("*") if path.is_dir()):
        retained = list_publication_evidence(season_root, season_dir.name)
        if not retained:
            continue
        try:
            decisions = load_decisions(season_dir.name, root=season_root)
        except Exception as exc:  # noqa: BLE001 - change pages are derived; existing pages are kept.
            logger.warning("Endringssider for %s hoppet over: %s", season_dir.name, exc)
            continue
        published = {
            str(entry.get("publication_id") or ""): entries_by_id(entry.get("tournaments"))
            for entry in publication_history(decisions)
        }
        for record in retained:
            evidence, previous = record.get("publication_evidence"), record.get("previous_publication")
            if not isinstance(evidence, Mapping) or not retained_record_is_intact(record):
                logger.warning("Publiseringsevidens %s er ikke intakt; ingen endringsside", record.get("publication_id"))
                continue
            previous = previous if isinstance(previous, Mapping) else {}
            snapshot = evidence.get("decision_snapshot")
            records[str(evidence.get("pages_commit") or "")] = {
                "previous_publication": previous,
                "republish_delta": record.get("republish_delta"),
                "decision_changes": record.get("decision_changes"),
                "before": published.get(str(previous.get("publication_id") or ""), {}),
                "after": published.get(str(record.get("publication_id") or ""), {}),
                "protections": decisions.get("change_protections") or [],
                "playing_time_findings": (
                    snapshot.get("playing_time_findings") or [] if isinstance(snapshot, Mapping) else []
                ),
            }
    records.pop("", None)
    return records


def _render(record: Mapping[str, Any], published_at: str) -> str | None:
    from ..publication.club_changes import changes_by_club
    from ..publication.public_changes import public_publication_changes
    from .activity_publication import public_text_findings

    changes = public_publication_changes(
        record,
        before=record["before"],
        after=record["after"],
        protections=record["protections"],
        playing_time_findings=record["playing_time_findings"],
    )
    if changes is None:
        return None
    clubs = changes_by_club(changes, before=record["before"], after=record["after"])
    section = render_section(club_messages(clubs, published_at=published_at))
    page = render_html(changes, published_at=published_at, club_section=section)
    if findings := public_text_findings(page):
        logger.warning("Endringsside for %s hoppet over: ikke-offentlig innhold (%s)", published_at, ", ".join(findings))
        return None
    return page


def write_change_pages(
    history_dir: Path,
    *,
    season_root: Path | None,
    commit_times: Callable[[], Mapping[str, str]],
    pending: Mapping[str, Any] | None = None,
    pending_time: str = "",
    current_time: str = "",
) -> None:
    """Write every change page that can be rendered.

    *commit_times* maps Pages commits to publication times. It is only called when
    retained evidence exists. *pending* is the publication being made now, at
    *pending_time*. The pages are derived, so a page that fails to render is
    skipped and never stops a publication.

    Only the page of the publication made at *current_time*, the published season,
    keeps its messages to clubs. Every other page on the branch loses them, also
    one that could not be rendered again.
    """

    records: list[tuple[str, Mapping[str, Any]]] = []
    retained = retained_change_records(season_root) if season_root is not None and season_root.is_dir() else {}
    if retained:
        times = commit_times()
        records = [(times[commit], record) for commit, record in retained.items() if commit in times]
    if pending is not None:
        records.append((pending_time, pending))
    for published_at, record in records:
        try:
            page = _render(record, published_at)
        except Exception as exc:  # noqa: BLE001
            logger.warning("Endringsside for %s hoppet over: %s", published_at, exc)
            continue
        if page is None:
            continue
        target = history_dir / CHANGES_DIRECTORY / change_page_slug(published_at) / "index.html"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(page, encoding="utf-8")
    current = change_page_slug(current_time) if current_time else ""
    for path in (history_dir / CHANGES_DIRECTORY).glob("*/index.html"):
        if path.parent.name != current:
            page = path.read_text(encoding="utf-8")
            if (expired := expire_section(page)) != page:
                path.write_text(expired, encoding="utf-8")


def change_page_href(history_dir: Path, published_at: str) -> str:
    """Link from ``/history/`` to an existing change page, or ``""`` when there is none."""

    slug = change_page_slug(published_at)
    return f"{CHANGES_DIRECTORY}/{slug}/" if (history_dir / CHANGES_DIRECTORY / slug / "index.html").is_file() else ""


__all__ = [
    "CHANGES_DIRECTORY",
    "change_page_href",
    "change_page_slug",
    "entries_by_id",
    "retained_change_records",
    "write_change_pages",
]
