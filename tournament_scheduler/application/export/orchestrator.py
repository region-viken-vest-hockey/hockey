"""Export orchestrator: coordinates formatters and destinations."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from tournament_scheduler.models import SeasonPlan
from tournament_scheduler.application.formatters import (
    XlsxFormatter,
    CsvFormatter,
    IcsFormatter,
    SpondFormatter,
    HtmlFormatter,
)
from tournament_scheduler.application.destinations import (
    LocalDestination,
    GitHubPagesDestination,
    WordPressDestination,
    ZipDestination,
)
from tournament_scheduler.application.export.bundle import (
    ExportRequest,
    ExportResult,
    PrivacyClassification,
)
from tournament_scheduler.application.ports.formats import Format
from tournament_scheduler.application.ports.destinations import DestinationKind
from tournament_scheduler.application.export.internal.runner import (
    FormatterRunner,
    DestinationRunner,
    build_bundle_and_manifest,
)
from tournament_scheduler.application.formatters.filenames import parse_locale, Locale
from tournament_scheduler.application.export.requests import make_request


@dataclass
class FormatterConfig:
    """Configuration for a single formatter."""
    formatter: Any
    format: Format
    privacy: PrivacyClassification = PrivacyClassification.PUBLIC
    extra_kwargs: dict[str, Any] | None = None


class ExportOrchestrator:
    """Orchestrates export from canonical projection through formatters to destinations."""

    def __init__(
        self,
        *,
        formatters: list[FormatterConfig] | None = None,
        destinations: dict[DestinationKind, Any] | None = None,
        local_base_dir: str | Path | None = None,
        github_pages_repo: str | Path | None = None,
        locale: str = "nb-NO",
    ) -> None:
        self._locale = parse_locale(locale)
        # Default formatters with locale
        self._formatter_configs = formatters or [
            FormatterConfig(XlsxFormatter(locale=self._locale.value), Format.XLSX),
            FormatterConfig(CsvFormatter(locale=self._locale.value), Format.CSV),
            FormatterConfig(IcsFormatter(locale=self._locale.value), Format.ICS),
            FormatterConfig(SpondFormatter(locale=self._locale.value), Format.Spond),
            FormatterConfig(HtmlFormatter(locale=self._locale.value), Format.HTML),
        ]
        # Default destinations
        self._destinations = destinations or {}
        if local_base_dir:
            self._destinations[DestinationKind.LOCAL_DIRECTORY] = LocalDestination(base_dir=local_base_dir)
        if github_pages_repo:
            self._destinations[DestinationKind.GITHUB_PAGES] = GitHubPagesDestination(repo_path=github_pages_repo)
        # WordPress destination doesn't need configuration
        self._destinations.setdefault(DestinationKind.WORDPRESS, WordPressDestination())
        # ZIP destination
        self._destinations.setdefault(DestinationKind.ZIP, ZipDestination(base_dir=local_base_dir))

    def _run_formatters(self, plan: SeasonPlan, request: ExportRequest) -> dict[str, tuple[bytes, Format, PrivacyClassification]]:
        """Run all formatters and return artifacts."""
        from datetime import datetime, timezone
        formatter_runner = FormatterRunner(self._formatter_configs)
        formatter_context = {
            "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        }
        return formatter_runner.run(plan, request, formatter_context)

    def _run_destinations(
        self,
        bundle,
        artifacts: dict[str, tuple[bytes, Format, PrivacyClassification]],
        request: ExportRequest,
    ) -> ExportResult:
        """Run all destinations and return combined result."""
        dest_runner = DestinationRunner(self._destinations)
        dest_results = dest_runner.run(bundle, artifacts, request)

        result = ExportResult(request_id=request.request_id)
        result.bundle = bundle
        result.destination_results = dest_results
        result.success = all(
            len(r.failed_artifacts) == 0
            for r in dest_results.values()
            if hasattr(r, 'failed_artifacts')
        )
        return result

    def export_to_local(
        self,
        plan: SeasonPlan,
        output_dir: str | Path,
        *,
        formats: tuple[Format, ...] = (Format.XLSX, Format.CSV, Format.ICS, Format.Spond, Format.HTML),
        canonical_revision: str,
        canonical_season: str,
        export_fingerprint: str,
        privacy: PrivacyClassification = PrivacyClassification.PUBLIC,
        verification_status: str = "unknown",
        parity_passed: bool = False,
        publication_ready: bool = False,
        authorized_by: str | None = None,
        authorization_ref: str | None = None,
    ) -> ExportResult:
        """Export to local directory only."""
        local_dest = LocalDestination(base_dir=output_dir)
        original_destinations = self._destinations
        self._destinations = {DestinationKind.LOCAL_DIRECTORY: local_dest}

        request = make_request(
            canonical_revision=canonical_revision,
            canonical_season=canonical_season,
            export_fingerprint=export_fingerprint,
            formats=formats,
            privacy=privacy,
            verification_status=verification_status,
            authorized_by=authorized_by,
            authorization_ref=authorization_ref,
            destinations=((DestinationKind.LOCAL_DIRECTORY, str(output_dir)),),
        )

        try:
            artifacts = self._run_formatters(plan, request)
            bundle, manifest = build_bundle_and_manifest(artifacts, request)
            result = self._run_destinations(bundle, artifacts, request)
            result.manifest = manifest
            return result
        finally:
            self._destinations = original_destinations

    def export_to_zip(
        self,
        plan: SeasonPlan,
        output_path: str | Path,
        *,
        formats: tuple[Format, ...] = (Format.XLSX, Format.CSV, Format.ICS, Format.Spond, Format.HTML),
        canonical_revision: str,
        canonical_season: str,
        export_fingerprint: str,
        privacy: PrivacyClassification = PrivacyClassification.PUBLIC,
        verification_status: str = "unknown",
        parity_passed: bool = False,
        publication_ready: bool = False,
        authorized_by: str | None = None,
        authorization_ref: str | None = None,
        include_readme: bool = True,
    ) -> ExportResult:
        """Export to a self-contained ZIP bundle for manual sharing."""
        zip_dest = ZipDestination()
        original_destinations = self._destinations
        self._destinations = {DestinationKind.ZIP: zip_dest}

        request = make_request(
            canonical_revision=canonical_revision,
            canonical_season=canonical_season,
            export_fingerprint=export_fingerprint,
            formats=formats,
            privacy=privacy,
            verification_status=verification_status,
            authorized_by=authorized_by,
            authorization_ref=authorization_ref,
            destinations=((DestinationKind.ZIP, str(output_path)),),
        )

        try:
            artifacts = self._run_formatters(plan, request)
            bundle, manifest = build_bundle_and_manifest(artifacts, request)
            result = self._run_destinations(bundle, artifacts, request)
            result.manifest = manifest
            return result
        finally:
            self._destinations = original_destinations

    def export(
        self,
        plan: SeasonPlan,
        local_dir: str | Path,
        github_pages: bool = False,
        github_repo: str | Path | None = None,
        wordpress: bool = False,
        zip_output: str | Path | None = None,
        *,
        formats: tuple[Format, ...] = (Format.XLSX, Format.CSV, Format.ICS, Format.Spond, Format.HTML),
        canonical_revision: str,
        canonical_season: str,
        export_fingerprint: str,
        privacy: PrivacyClassification = PrivacyClassification.PUBLIC,
        verification_status: str = "unknown",
        parity_passed: bool = False,
        publication_ready: bool = False,
        authorized_by: str,
        authorization_ref: str,
    ) -> dict[str, ExportResult]:
        """Full export to multiple destinations."""
        results = {}

        request = make_request(
            canonical_revision=canonical_revision,
            canonical_season=canonical_season,
            export_fingerprint=export_fingerprint,
            formats=formats,
            privacy=privacy,
            verification_status=verification_status,
            authorized_by=authorized_by,
            authorization_ref=authorization_ref,
        )

        # Run formatters once
        artifacts = self._run_formatters(plan, request)
        bundle, manifest = build_bundle_and_manifest(artifacts, request)

        # Local destination always runs
        local_dest = LocalDestination(base_dir=local_dir)
        dest_runner = DestinationRunner({DestinationKind.LOCAL_DIRECTORY: local_dest})
        local_result = dest_runner.run(bundle, artifacts, request)
        results[DestinationKind.LOCAL_DIRECTORY] = ExportResult(
            request_id=request.request_id,
            bundle=bundle,
            manifest=manifest,
            destination_results={f"{DestinationKind.LOCAL_DIRECTORY.value}:{local_dir}": local_result},
            success=len(local_result.failed_artifacts) == 0,
        )

        # GitHub Pages if requested
        if github_pages and github_repo:
            gh_pages = GitHubPagesDestination(repo_path=github_repo)
            dest_runner = DestinationRunner({DestinationKind.GITHUB_PAGES: gh_pages})
            gh_result = dest_runner.run(bundle, artifacts, request)
            results[DestinationKind.GITHUB_PAGES] = ExportResult(
                request_id=request.request_id,
                bundle=bundle,
                manifest=manifest,
                destination_results={f"{DestinationKind.GITHUB_PAGES.value}:{github_repo}": gh_result},
                success=len(gh_result.failed_artifacts) == 0,
            )

        # WordPress if requested
        if wordpress:
            wp = WordPressDestination()
            dest_runner = DestinationRunner({DestinationKind.WORDPRESS: wp})
            wp_result = dest_runner.run(bundle, artifacts, request)
            results[DestinationKind.WORDPRESS] = ExportResult(
                request_id=request.request_id,
                bundle=bundle,
                manifest=manifest,
                destination_results={f"{DestinationKind.WORDPRESS.value}:wordpress": wp_result},
                success=len(wp_result.failed_artifacts) == 0,
            )

        # ZIP if requested
        if zip_output:
            zip_dest = ZipDestination()
            zip_request = make_request(
                canonical_revision=canonical_revision,
                canonical_season=canonical_season,
                export_fingerprint=export_fingerprint,
                formats=formats,
                privacy=privacy,
                verification_status=verification_status,
                authorized_by=authorized_by,
                authorization_ref=authorization_ref,
                destinations=((DestinationKind.ZIP, str(zip_output)),),
            )
            dest_runner = DestinationRunner({DestinationKind.ZIP: zip_dest})
            zip_result = dest_runner.run(bundle, artifacts, zip_request)
            results[DestinationKind.ZIP] = ExportResult(
                request_id=request.request_id,
                bundle=bundle,
                manifest=manifest,
                destination_results={f"{DestinationKind.ZIP.value}:{zip_output}": zip_result},
                success=len(zip_result.failed_artifacts) == 0,
            )

        return results