"""Verified sanitized offline delivery from the authoritative canonical export.

This is local export, not publication. Booking approval is informational; the
readiness latch, strict canonical render, revision, parity and privacy gates
remain mandatory. Destination transport cannot create its own sharing bundle.
"""

from __future__ import annotations

import hashlib
import json
import tempfile
import zipfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

from tournament_scheduler.application.canonical_season.presentation_regeneration import (
    run_presentation_only_regeneration,
)
from tournament_scheduler.application.destinations.bundle_install import (
    MANIFEST_NAME,
    OWNER,
    RecoveryRequired,
    directory_files,
    install_bundle,
    validate_destinations,
)
from tournament_scheduler.pipeline.bundle_filenames import bundle_readme, localized_names, parse_locale
from tournament_scheduler.pipeline.bundle_html import check_offline_links, localize
from tournament_scheduler.pipeline.export_parity import STATUS_PASS
from tournament_scheduler.pipeline.export_parity.local_bundle import verify_local_bundle
from tournament_scheduler.pipeline.pages_bundle import build_public_bundle
from tournament_scheduler.publication.export_lifecycle import read_export_manifest


def _refused(report: dict[str, Any], *reasons: str) -> dict[str, Any]:
    report.update(status="refused", reasons=[*report.get("reasons", []), *reasons], files=[], artifacts_written=[])
    return report


def _privacy_summary(report_path: Path, allow_findings: frozenset[str] | None, *, verdict: str) -> dict[str, Any]:
    """Sanitizer verdict without raw findings: policy identity, counts, acknowledged-finding count."""
    raw = json.loads(report_path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError("sanitizer privacy report is malformed")
    categories: dict[str, int] = {}
    for item in raw.get("redactions", []):
        categories[item.get("category", "unknown")] = categories.get(item.get("category", "unknown"), 0) + item.get(
            "count", 1
        )
    return {
        "policy": raw["policy"],
        "verdict": verdict,
        "included_files": len(raw.get("included_files", [])),
        "excluded_files": len(raw.get("excluded_files", [])),
        "redactions_by_category": categories,
        "rewritten_links": len(raw.get("rewritten_links", [])),
        "acknowledged_findings": raw["acknowledged_findings"],
        "supplied_acknowledgement_patterns": len(allow_findings or ()),
        "acknowledgement_basis": "matched_secret_occurrences",
    }


def build_local_bundle(
    *,
    season: str,
    read_canonical_revision: Callable[[], str],
    export: Callable[[], dict[str, Any]],
    requires_fresh_export: Callable[[], bool],
    canonical_root: str | Path,
    output_dir: str | Path | None = None,
    zip_path: str | Path | None = None,
    locale: str = "nb-NO",
    allow_findings: frozenset[str] | None = None,
) -> dict[str, Any]:
    """Verify both outputs, install independently; partial delivery is explicit."""
    report: dict[str, Any] = {
        "season": season,
        "status": "refused",
        "reasons": [],
        "files": [],
        "artifacts_written": [],
        "publication": {"performed": False, "authorized": False},
    }
    if not output_dir and not zip_path:
        return _refused(report, "no destination: give an output directory and/or a zip path")
    folder = Path(output_dir) if output_dir else None
    archive = Path(zip_path) if zip_path else None
    try:
        loc = parse_locale(locale)
    except ValueError as exc:
        return _refused(report, str(exc))
    try:
        validate_destinations(folder, archive, Path(canonical_root))
        if requires_fresh_export():
            return _refused(report, "stale_export: canonical state requires a fresh export; run `season export` first")
        regen = run_presentation_only_regeneration(
            season=season,
            read_canonical_revision=read_canonical_revision,
            export=export,
        )
        revision = str(regen.get("canonical_revision_before") or "")
        report.update(canonical_revision=revision, regeneration_status=regen["status"])
        if regen["status"] != STATUS_PASS:
            return _refused(
                report,
                *[f"{r['code']}: {r['message']}" for r in regen.get("reasons", [])] or ["export parity did not pass"],
            )
        approvals = regen.get("approval_status") or {}
        if approvals.get("canonical_state_revision") != revision:
            return _refused(report, "approval metadata is not bound to the rendered canonical revision")
        if regen.get("requires_fresh_export") is not False:
            return _refused(report, "stale_export: rendered snapshot requires a fresh export")
        source_manifest = read_export_manifest(regen["export_dir"]) or {}
        with tempfile.TemporaryDirectory(prefix="rvv-local-bundle-") as tmp:
            staged = Path(tmp) / "bundle"
            sanitized = build_public_bundle(regen["export_dir"], str(staged), allow_findings=allow_findings)
            if str(getattr(sanitized.status, "value", sanitized.status)) != "ok":
                return _refused(report, str(sanitized.summary), *sanitized.problems)
            renamed = localize(staged, localized_names(loc))
            problems = check_offline_links(staged)
            if problems:
                return _refused(report, *problems)
            privacy = _privacy_summary(
                Path(tmp) / "pages_privacy_report.json",
                allow_findings,
                verdict=str(getattr(sanitized.status, "value", sanitized.status)),
            )
            parity = verify_local_bundle(staged, renamed, revision=revision, source_manifest=source_manifest)
            report["delivered_parity"] = parity
            if parity["status"] != STATUS_PASS:
                return _refused(report, f"delivered bundle parity: {parity['reasons']}")
            (staged / "README.md").write_text(bundle_readme(loc, renamed), encoding="utf-8")
            files = directory_files(staged)
            (staged / MANIFEST_NAME).write_text(
                json.dumps(
                    {
                        "owner": OWNER,
                        "season": season,
                        "canonical_revision": revision,
                        "export_fingerprint": regen.get("export_fingerprint"),
                        "locale": loc.value,
                        "renamed": renamed,
                        "approvals": approvals["counts"],
                        "privacy_review": privacy,
                        "approval_revision": approvals["canonical_state_revision"],
                        "files": {
                            n: {"sha256": hashlib.sha256(data).hexdigest(), "size": len(data)}
                            for n, data in files.items()
                        },
                        "publication": {"performed": False},
                    },
                    indent=2,
                    ensure_ascii=False,
                    sort_keys=True,
                ),
                encoding="utf-8",
            )

            def final_gate() -> None:
                """Runs at the transaction's prepared boundary: after all staging, before any install."""
                if read_canonical_revision() != revision:
                    raise ValueError("canonical revision changed during staging; nothing delivered")
                if requires_fresh_export():
                    raise ValueError("stale_export: canonical state requires a fresh export; nothing delivered")

            leftovers = install_bundle(
                staged,
                output_dir=folder,
                zip_path=archive,
                canonical_root=Path(canonical_root),
                prepare_gate=final_gate,
            )
            if leftovers:
                report["cleanup_incomplete"] = leftovers
            delivered = {}
            if folder:
                delivered[str(folder)] = json.loads((folder / MANIFEST_NAME).read_text())["canonical_revision"]
            if archive:
                with zipfile.ZipFile(archive) as installed:
                    delivered[str(archive)] = json.loads(installed.read(MANIFEST_NAME))["canonical_revision"]
            report["delivered_revisions"] = delivered
            if any(value != revision for value in delivered.values()):
                raise RecoveryRequired(f"installed destination revisions disagree: {delivered}")
            report["files"] = sorted([*files, MANIFEST_NAME])
        report["artifacts_written"] = [str(p) for p in (folder, archive) if p is not None]
        if folder:
            report["output_dir"] = str(folder)
        if archive:
            report["zip_path"] = str(archive)
        report["status"] = "ok"
        return report
    except RecoveryRequired as exc:
        report.update(
            status="recovery_required", reasons=[str(exc)], delivery_state="per_destination_recovery_required"
        )
        return report
    except (OSError, ValueError) as exc:
        return _refused(report, str(exc))
