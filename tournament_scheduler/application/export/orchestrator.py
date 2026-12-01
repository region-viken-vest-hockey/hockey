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
)
from tournament_scheduler.application.export.bundle import (
    ExportRequest,
    ExportResult,
    PrivacyClassification,
)
from tournament_scheduler.application.ports.formats import Format
from tournament_scheduler.application.ports.destinations import DestinationKind
from tournament_scheduler.application.export.internal.runner import (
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
            FormatterConfig(SpondFormatter(), Format.SPOND),
            FormatterConfig(HtmlFormatter(), Format.HTML),
        ]
        # Default destinations
        self._destinations = destinations or {}
        if local_base_dir:
            self._destinations[DestinationKind.LOCAL] = LocalDestination(base_dir=local_base_dir)
        if github_pages_repo:
            self._destinations[DestinationKind.GITHUB_PAGES] = GitHubPagesDestination(repo_path=github_pages_repo)
        # WordPress destination doesn't need configuration
        self._destinations.setdefault(DestinationKind.WORDPRESS, WordPressDestination())

    def export_to_local(
        self,
        plan: SeasonPlan,
        output_dir: str | Path,
        *,
        formats: tuple[Format, ...] = (Format.XLSX, Format.CSV, Format.ICS, Format.SPOND, Format.HTML),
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
        request = ExportRequest(
            plan=plan,
            canonical_revision=canonical_revision,
            canonical_season=canonical_season,
            export_fingerprint=export_fingerprint,
            formats=formats,
            privacy=privacy,
            verification_status=verification_status,
            parity_passed=parity_passed,
            publication_ready=publication_ready,
            authorized_by=authorized_by,
            authorization_ref=authorization_ref,
        )
        bundle, manifest = build_bundle_and_manifest(request)
        runner = DestinationRunner({DestinationKind.LOCAL: local_dest})
        return runner.run(bundle, manifest)

    def export(
        self,
        plan: SeasonPlan,
        local_dir: str | Path,
        github_pages: bool = False,
        github_repo: str | Path | None = None,
        wordpress: bool = False,
        *,
        formats: tuple[Format, ...] = (Format.XLSX, Format.CSV, Format.ICS, Format.SPOND, Format.HTML),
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
        
        # Build bundle and manifest once
        request = ExportRequest(
            plan=plan,
            canonical_revision=canonical_revision,
            canonical_season=canonical_season,
            export_fingerprint=export_fingerprint,
            formats=formats,
            privacy=privacy,
            verification_status=verification_status,
            parity_passed=parity_passed,
            publication_ready=publication_ready,
            authorized_by=authorized_by,
            authorization_ref=authorization_ref,
        )
        bundle, manifest = build_bundle_and_manifest(request)
        
        # Local destination always runs
        local_dest = LocalDestination(base_dir=local_dir)
        runner = DestinationRunner({DestinationKind.LOCAL: local_dest})
        results[DestinationKind.LOCAL] = runner.run(bundle, manifest)
        
        # GitHub Pages if requested
        if github_pages and github_repo:
            gh_pages = GitHubPagesDestination(repo_path=github_repo)
            runner = DestinationRunner({DestinationKind.GITHUB_PAGES: gh_pages})
            results[DestinationKind.GITHUB_PAGES] = runner.run(bundle, manifest)
        
        # WordPress if requested
        if wordpress:
            wp = WordPressDestination()
            runner = DestinationRunner({DestinationKind.WORDPRESS: wp})
            results[DestinationKind.WORDPRESS] = runner.run(bundle, manifest)
        
        return results
