"""Export orchestrator: coordinates formatters and destinations."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any
import uuid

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
            request_id=str(uuid.uuid4()),
            canonical_revision=canonical_revision,
            canonical_season=canonical_season,
            export_fingerprint=export_fingerprint,
            formats=formats,
            privacy_classification=privacy,
            verification_status=VerificationStatus(verification_status) if verification_status in ("verified", "partial", "unverified") else VerificationStatus.UNVERIFIED,
            destinations=((DestinationKind.LOCAL, str(output_dir)),),
            require_authorization=False,
            authorized_by=authorized_by,
            authorization_ref=authorization_ref,
        )
        
        # Run formatters to get artifacts
        formatter_runner = FormatterRunner(self._formatter_configs)
        artifacts = formatter_runner.run(plan, request)
        
        # Build bundle and manifest
        bundle, manifest = build_bundle_and_manifest(artifacts, request, parity_status="pass" if parity_passed else "fail")
        
        # Run destinations
        dest_runner = DestinationRunner({DestinationKind.LOCAL: local_dest})
        destination_results = dest_runner.run(bundle, artifacts, request)
        
        # Build result
        result = ExportResult(request_id=request.request_id, bundle=bundle, manifest=manifest)
        result.destination_results = destination_results
        result.success = all(not delivery.failed_artifacts for delivery in destination_results.values())
        return result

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
        authorized_by: str = "",
        authorization_ref: str = "",
    ) -> dict[str, ExportResult]:
        """Full export to multiple destinations."""
        results = {}
        
        # Build destinations tuple
        destinations = [(DestinationKind.LOCAL, str(local_dir))]
        if github_pages and github_repo:
            destinations.append((DestinationKind.GITHUB_PAGES, str(github_repo)))
        if wordpress:
            destinations.append((DestinationKind.WORDPRESS, "auto"))
        
        request = ExportRequest(
            request_id=str(uuid.uuid4()),
            canonical_revision=canonical_revision,
            canonical_season=canonical_season,
            export_fingerprint=export_fingerprint,
            formats=formats,
            privacy_classification=privacy,
            verification_status=VerificationStatus(verification_status) if verification_status in ("verified", "partial", "unverified") else VerificationStatus.UNVERIFIED,
            destinations=tuple(destinations),
            require_authorization=bool(github_pages or wordpress),
            authorized_by=authorized_by or None,
            authorization_ref=authorization_ref or None,
        )
        
        # Run formatters to get artifacts
        formatter_runner = FormatterRunner(self._formatter_configs)
        artifacts = formatter_runner.run(plan, request)
        
        # Build bundle and manifest
        bundle, manifest = build_bundle_and_manifest(artifacts, request, parity_status="pass" if parity_passed else "fail")
        
        # Run each destination
        for dest_kind, target in destinations:
            adapter = self._destinations.get(dest_kind)
            if not adapter:
                raise RuntimeError(f"No adapter for destination {dest_kind.value}")
            
            dest_runner = DestinationRunner({dest_kind: adapter})
            destination_results = dest_runner.run(bundle, artifacts, request)
            
            result = ExportResult(request_id=request.request_id, bundle=bundle, manifest=manifest)
            result.destination_results = destination_results
            result.success = all(not delivery.failed_artifacts for delivery in destination_results.values())
            results[dest_kind.value] = result
        
        return results