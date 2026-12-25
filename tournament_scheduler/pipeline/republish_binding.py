"""Bind a publish request to one semantic audit and to an unchanged public season.

A presentation-only republish replaces the published pages without changing what they
say. The caller names the audit that was reviewed and asks for an empty public delta;
this module proves both before the publish action reads or writes anything. It only
adds refusals: every ordinary publication gate still runs afterwards.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Mapping

from tournament_scheduler.infrastructure.canonical_season_store import load_decisions
from tournament_scheduler.publication.baseline import active_baseline, projection_fingerprint
from tournament_scheduler.publication.export_diff import ExportDiffError, build_export_diff, fail_on_triggered
from tournament_scheduler.publication.export_diff.compare import BOOKING_ARTIFACT
from tournament_scheduler.publication.export_lifecycle import (
    export_content_sha256,
    publication_history_root,
    read_export_manifest,
)
from tournament_scheduler.publication.scope import STATUS_ELIGIBLE

from .audit_result import audit_is_fresh
from .export_binding import export_binding_refusal
from .state import PipelineState, StageName

_PREFIX = "Publisering avbrutt: "


def publish_expectation_refusal(
    *,
    work_dir: str,
    repo_dir: str,
    export_dir: str | None,
    expected_export_content_sha256: str | None,
    expected_canonical_revision: str | None,
    expected_audit_id: str | None = None,
    require_empty_public_delta: bool = False,
) -> str | None:
    """Return why the request does not hold for the current state, or ``None``."""

    refusal = export_binding_refusal(
        export_dir=export_dir,
        expected_export_content_sha256=expected_export_content_sha256,
        expected_canonical_revision=expected_canonical_revision,
    )
    if refusal is not None or not (expected_audit_id or require_empty_public_delta):
        return refusal
    if not (export_dir and expected_export_content_sha256):
        return f"{_PREFIX}forventet revisjon av innholdet krever eksportmappe, innhold og kanonisk revisjon."
    if not expected_audit_id:
        return f"{_PREFIX}krav om uendret offentlig innhold krever også forventet revisjons-id."
    reason = _audit_problem(work_dir, export_dir, expected_audit_id)
    if reason is None and require_empty_public_delta:
        reason = _public_delta_problem(work_dir, repo_dir, export_dir)
    return None if reason is None else f"{_PREFIX}{reason}"


def current_audit_id(work_dir: str) -> str | None:
    """The id of the semantic audit that is valid for the current export, if any."""

    fresh, audit = audit_is_fresh(work_dir)
    return str((audit or {}).get("audit_id") or "") or None if fresh else None


def binding_evidence(work_dir: str, export_dir: str) -> list[str]:
    """What a reviewer of this preview passes back to publish exactly the same export."""

    manifest = read_export_manifest(export_dir)
    if manifest is None:
        return []
    return [
        f"export_dir={export_dir}",
        f"canonical_revision={manifest.get('canonical_revision')}",
        f"export_content_sha256={export_content_sha256(export_dir)}",
        f"audit_id={current_audit_id(work_dir)}",
    ]


def _audit_problem(work_dir: str, export_dir: str, expected_audit_id: str) -> str | None:
    """The audit is read for the current Stage 4 export, so that must be the requested one."""

    checkpoint = PipelineState(work_dir).read_stage(StageName.EXPORT) or {}
    outputs = checkpoint.get("output_files") or {}
    current = {Path(str(path)).resolve().parent for path in outputs.values() if path}
    if current != {Path(export_dir).resolve()}:
        return f"gjeldende Stage 4-eksport er ikke {export_dir}, så revisjonen gjelder en annen eksport."
    manifest = read_export_manifest(export_dir) or {}
    if manifest.get("export_fingerprint") != checkpoint.get("export_fingerprint"):
        return "eksportens fingeravtrykk er ikke det som ble revidert."
    audit_id = current_audit_id(work_dir)
    if audit_id != expected_audit_id:
        return f"gyldig revisjon for eksporten er {audit_id!r}, forventet {expected_audit_id!r}."
    return None


def _public_delta_problem(work_dir: str, repo_dir: str, export_dir: str) -> str | None:
    from .operator_action_audit import _resolve_publication_scope

    season = str((read_export_manifest(export_dir) or {}).get("canonical_season") or "")
    season_root = Path(repo_dir) / "season"
    try:
        baseline = active_baseline(load_decisions(season, root=season_root))
    except Exception as exc:  # noqa: BLE001 - an unreadable baseline proves nothing.
        return f"den publiserte sesongen kan ikke leses: {exc}"
    if baseline is None:
        return "sesongen har ingen registrert publisering å sammenligne med."
    try:
        report = _diff_against_published(season, season_root, export_dir, baseline)
    except ExportDiffError as exc:
        return f"den publiserte eksporten kan ikke sammenlignes: {exc}"
    if fail_on_triggered(report, "tournament-data"):
        data = report["tournament_data"]
        return f"turneringsdata er ikke bevist uendret siden sist ({data.get('reason') or data.get('summary')})."
    if fail_on_triggered(report, "booking-evidence"):
        return "bookingstatus er endret siden forrige publisering."
    status = (_resolve_publication_scope(work_dir=work_dir, repo_dir=repo_dir) or {}).get("status")
    if status != STATUS_ELIGIBLE:
        return f"publiseringsomfanget er {status or 'ukjent'}, ikke {STATUS_ELIGIBLE}."
    return None


def _diff_against_published(
    season: str, season_root: Path, export_dir: str, baseline: Mapping[str, Any]
) -> dict[str, Any]:
    """Compare with the export that the published baseline names, after proving it is that export."""

    published_id = str(baseline.get("publication_id") or "")
    published_root = publication_history_root(season_root)
    published = read_export_manifest(published_root / published_id) if published_id else None
    projection = (published or {}).get("schedule_projection") or {}
    if not projection or projection_fingerprint(projection) != baseline.get("projection_fingerprint"):
        raise ExportDiffError(f"eksporten {published_id!r} mangler eller er ikke den som ble publisert")
    requested = Path(export_dir).resolve()
    if requested.parent != published_root.resolve():
        raise ExportDiffError(f"{export_dir} ligger ikke i {published_root}")
    if not all((folder / BOOKING_ARTIFACT).is_file() for folder in (published_root / published_id, requested)):
        raise ExportDiffError(f"{BOOKING_ARTIFACT} mangler, så bookingstatus kan ikke sammenlignes")
    return build_export_diff(
        season=season, from_ref=published_id, to_ref=requested.name, export_root=published_root
    )


__all__ = ["binding_evidence", "current_audit_id", "publish_expectation_refusal"]
