"""Export orchestrator: coordinates formatters and destinations."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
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
)
from tournament_scheduler.application.export.bundle import (
    ExportBundle,
    ExportManifest,
    ExportRequest,
    ExportResult,
    PrivacyClassification,
    VerificationStatus,
)
from tournament_scheduler.application.ports.formats import Format
from tournament_scheduler.application.ports.destinations import DestinationKind
from tournament_scheduler.application.export.internal.runner import (
    FormatterRunner,
    DestinationRunner,
    build_bundle_and_manifest,
)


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
    ) -> None:
        # Default formatters
        self._formatter_configs = formatters or [
            FormatterConfig(XlsxFormatter(), Format.XLSX),
            FormatterConfig(CsvFormatter(), Format.CSV),
            FormatterConfig(IcsFormatter(), Format.ICS),
            FormatterConfig(SpondFormatter(), Format.Spond),
            FormatterConfig(HtmlFormatter(), Format.HTML),
        ]

        # Default destinations
        default_destinations: dict[DestinationKind, Any] = {
            DestinationKind.WORDPRESS: WordPressDestination(),
        }
        if local_base_dir is not None:
            default_destinations[DestinationKind.LOCAL_DIRECTORY] = LocalDestination(local_base_dir)
        if github_pages_repo is not None:
            default_destinations[DestinationKind.GITHUB_PAGES] = GitHubPagesDestination(github_pages_repo)

        self._destinations = destinations or default_destinations

        self._formatter_runner = FormatterRunner(self._formatter_configs)
        self._destination_runner = DestinationRunner(self._destinations)

    def register_formatter(self, config: FormatterConfig) -> None:
        """Register or replace a formatter."""
        self._formatter_configs = [f for f in self._formatter_configs if f.format != config.format]
        self._formatter_configs.append(config)
        self._formatter_runner = FormatterRunner(self._formatter_configs)

    def register_destination(self, kind: DestinationKind, adapter: Any) -> None:
        """Register or replace a destination adapter."""
        self._destinations[kind] = adapter
        self._destination_runner = DestinationRunner(self._destinations)

    def export(
        self,
        plan: SeasonPlan,
        request: ExportRequest,
        *,
        formatter_context: dict[str, Any] | None = None,
    ) -> ExportResult:
        """Execute full export pipeline: format -> bundle -> deliver."""
        result = ExportResult(request_id=request.request_id)

        try:
            # Step 1: Run formatters
            artifacts = self._formatter_runner.run(plan, request, formatter_context)

            # Step 2: Build export bundle and manifest
            bundle, manifest = build_bundle_and_manifest(
                artifacts,
                request,
                parity_status=formatter_context.get("parity_status", "pass") if formatter_context else "pass",
            )
            result.bundle = bundle
            result.manifest = manifest

            # Step 3: Deliver to destinations
            if not request.dry_run:
                destination_results = self._destination_runner.run(bundle, artifacts, request)
                for k, v in destination_results.items():
                    result.add_destination_result(k, v)

        except Exception as e:
            result.add_error(str(e))

        result.success = len(result.errors) == 0
        return result

    def export_to_local(
        self,
        plan: SeasonPlan,
        output_dir: str | Path,
        *,
        formats: tuple[Format, ...] = (Format.XLSX, Format.CSV, Format.ICS, Format.Spond, Format.HTML),
        canonical_revision: str = "",
        canonical_season: str = "",
        export_fingerprint: str = "",
        formatter_context: dict[str, Any] | None = None,
    ) -> ExportResult:
        """Convenience method for local-only export."""
        request = ExportRequest(
            request_id=str(uuid.uuid4())[:8],
            canonical_revision=canonical_revision,
            canonical_season=canonical_season,
            export_fingerprint=export_fingerprint,
            formats=formats,
            destinations=((DestinationKind.LOCAL_DIRECTORY, str(output_dir)),),
            dry_run=False,
            require_authorization=False,
        )
        return self.export(plan, request, formatter_context=formatter_context)

    def export_for_publication(
        self,
        plan: SeasonPlan,
        *,
        canonical_revision: str,
        canonical_season: str,
        export_fingerprint: str,
        local_dir: str | Path,
        github_pages: bool = False,
        github_repo: str | Path | None = None,
        authorized_by: str,
        authorization_ref: str,
        formatter_context: dict[str, Any] | None = None,
    ) -> ExportResult:
        """Export for publication: local + optional GitHub Pages."""
        destinations = [(DestinationKind.LOCAL_DIRECTORY, str(local_dir))]
        if github_pages:
            destinations.append((DestinationKind.GITHUB_PAGES, str(github_repo) if github_repo else "auto"))

        request = ExportRequest(
            request_id=str(uuid.uuid4())[:8],
            canonical_revision=canonical_revision,
            canonical_season=canonical_season,
            export_fingerprint=export_fingerprint,
            formats=(Format.XLSX, Format.CSV, Format.ICS, Format.Spond, Format.HTML),
            privacy_classification=PrivacyClassification.PUBLIC,
            destinations=tuple(destinations),
            dry_run=False,
            require_authorization=True,
            authorized_by=authorized_by,
            authorization_ref=authorization_ref,
        )
        return self.export(plan, request, formatter_context=formatter_context)