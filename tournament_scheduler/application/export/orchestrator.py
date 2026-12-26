"""Export orchestrator: coordinates formatters and destinations."""

from __future__ import annotations

from dataclasses import dataclass, replace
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
from tournament_scheduler.application.ports.common import PortError, PortErrorCode
from tournament_scheduler.application.ports.formats import Format
from tournament_scheduler.application.ports.destinations import DestinationKind
from tournament_scheduler.application.export.internal.runner import (
    FormatterRunner,
    DestinationRunner,
    build_bundle_and_manifest,
)


PUBLISHING_DESTINATIONS = frozenset({DestinationKind.GITHUB_PAGES, DestinationKind.WORDPRESS})


def require_publishable(request: ExportRequest, *, parity_passed: bool) -> None:
    """Refuse a public delivery that is unauthorized, unverified, unequal or not public.

    A local export is never a publication and is not subject to these conditions.
    """

    if not any(kind in PUBLISHING_DESTINATIONS for kind, _target in request.destinations):
        return
    if not request.authorized_by or not request.authorization_ref:
        raise PortError(
            PortErrorCode.AUTHORIZATION_REQUIRED,
            "Publishing requires explicit operator authorization (authorized_by and authorization_ref)",
        )
    if request.privacy_classification != PrivacyClassification.PUBLIC:
        raise PortError(PortErrorCode.UNAVAILABLE, "Only an export classified as public can be published")
    if request.verification_status != VerificationStatus.VERIFIED:
        raise PortError(PortErrorCode.UNAVAILABLE, "Only a verified export can be published")
    if not parity_passed:
        raise PortError(PortErrorCode.UNAVAILABLE, "The export files have not been shown to agree with each other")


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
        """Export locally, then deliver the same artifacts to each requested public destination.

        Every condition for a public delivery is checked before any file is written, and
        nothing is published when the local delivery failed.
        """
        if github_pages and not github_repo:
            raise ValueError("github_repo is required to publish to GitHub Pages")
        destinations = [(DestinationKind.LOCAL, str(local_dir))]
        if github_pages:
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
        require_publishable(request, parity_passed=parity_passed)
        adapters = {DestinationKind.LOCAL: LocalDestination(base_dir=local_dir), **self._destinations}
        missing = [kind.value for kind, _target in destinations if kind not in adapters]
        if missing:
            raise PortError(PortErrorCode.NOT_FOUND, f"No adapter for destination {', '.join(missing)}")
        
        # Run formatters to get artifacts
        formatter_runner = FormatterRunner(self._formatter_configs)
        artifacts = formatter_runner.run(plan, request)
        
        # Build bundle and manifest
        bundle, manifest = build_bundle_and_manifest(artifacts, request, parity_status="pass" if parity_passed else "fail")
        
        results: dict[str, ExportResult] = {}
        for kind, target in destinations:
            result = ExportResult(request_id=request.request_id, bundle=bundle, manifest=manifest)
            results[kind.value] = result
            if kind in PUBLISHING_DESTINATIONS and not results[DestinationKind.LOCAL.value].success:
                result.add_error("Not attempted: the local export failed")
                continue
            delivered = _public_only(artifacts) if kind in PUBLISHING_DESTINATIONS else artifacts
            try:
                result.destination_results = DestinationRunner({kind: adapters[kind]}).run(
                    bundle, delivered, replace(request, destinations=((kind, target),))
                )
            except PortError as exc:
                result.add_error(exc.message)
                continue
            result.success = all(not delivery.failed_artifacts for delivery in result.destination_results.values())
        return results


def _public_only(artifacts: dict[str, Any]) -> dict[str, Any]:
    return {name: item for name, item in artifacts.items() if item[2] == PrivacyClassification.PUBLIC}
