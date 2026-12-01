"""Internal export runner: executes formatters and destinations."""

from __future__ import annotations

from typing import Any

from tournament_scheduler.models import SeasonPlan
from tournament_scheduler.application.export.bundle import (
    ExportBundle,
    ExportManifest,
    PrivacyClassification,
    build_export_bundle,
)
from tournament_scheduler.application.ports.formats import Format
from tournament_scheduler.application.ports.destinations import (
    DestinationAdapter,
    DestinationKind,
    WriteArtifact,
)
from tournament_scheduler.application.export.bundle import ExportRequest


class FormatterRunner:
    """Runs formatters to produce artifacts from a SeasonPlan."""

    def __init__(self, formatters: list[Any]) -> None:
        self._formatters = formatters

    def run(
        self,
        plan: SeasonPlan,
        request: ExportRequest,
        formatter_context: dict[str, Any] | None = None,
    ) -> dict[str, tuple[bytes, Format, PrivacyClassification]]:
        """Run all applicable formatters and return artifacts keyed by file_name."""
        ctx = formatter_context or {}
        ctx.update({
            "round_length_for_age_group": ctx.get("round_length_for_age_group"),
            "ice_time_for_age_group": ctx.get("ice_time_for_age_group"),
            "decision_status": ctx.get("decision_status"),
            "season_metadata": {
                "canonical_revision": request.canonical_revision,
                "canonical_season": request.canonical_season,
                "export_fingerprint": request.export_fingerprint,
                "generated_at": ctx.get("generated_at"),
                "age_groups": ctx.get("age_groups"),
                "rules_report": ctx.get("rules_report"),
            } if any([
                request.canonical_revision,
                request.canonical_season,
                request.export_fingerprint,
                ctx.get("generated_at"),
                ctx.get("age_groups"),
                ctx.get("rules_report"),
            ]) else None,
            "club": ctx.get("club"),
            "public_export_context": ctx.get("public_export_context"),
            "pipeline_meta": ctx.get("pipeline_meta"),
            "calendars_path": ctx.get("calendars_path"),
            "input_html_path": ctx.get("input_html_path"),
            "manual_schedule_path": ctx.get("manual_schedule_path"),
            "changes_path": ctx.get("changes_path"),
            "history_url": ctx.get("history_url"),
            "output_files": ctx.get("output_files"),
        })

        artifacts = {}
        for fmt_config in self._formatters:
            if fmt_config.format not in request.formats:
                continue

            try:
                formatter = fmt_config.formatter
                extra = fmt_config.extra_kwargs or {}

                # Special handling for formatters with multiple outputs
                if fmt_config.format == Format.CSV and hasattr(formatter, "format_with_overview"):
                    games_result, overview_result = formatter.format_with_overview(plan, **ctx, **extra)
                    artifacts[games_result.file_name] = (games_result.content, fmt_config.format, fmt_config.privacy)
                    artifacts[overview_result.file_name] = (overview_result.content, fmt_config.format, fmt_config.privacy)
                elif fmt_config.format == Format.Spond and hasattr(formatter, "format_schedule_attachment"):
                    main_result = formatter.format(plan, **ctx, **extra)
                    attach_result = formatter.format_schedule_attachment(plan, **ctx, **extra)
                    artifacts[main_result.file_name] = (main_result.content, fmt_config.format, fmt_config.privacy)
                    artifacts[attach_result.file_name] = (attach_result.content, fmt_config.format, fmt_config.privacy)
                elif fmt_config.format == Format.HTML and hasattr(formatter, "format_with_all_pages"):
                    all_pages = formatter.format_with_all_pages(plan, **ctx, **extra)
                    for name, result in all_pages.items():
                        artifacts[result.file_name] = (result.content, fmt_config.format, fmt_config.privacy)
                else:
                    fmt_result = formatter.format(plan, **ctx, **extra)
                    artifacts[fmt_result.file_name] = (fmt_result.content, fmt_config.format, fmt_config.privacy)

            except Exception as e:
                raise RuntimeError(f"Formatter {fmt_config.format.value} failed: {e}") from e

        return artifacts


class DestinationRunner:
    """Runs destination adapters to deliver artifacts."""

    def __init__(self, destinations: dict[DestinationKind, DestinationAdapter]) -> None:
        self._destinations = destinations

    def run(
        self,
        bundle: ExportBundle,
        artifacts: dict[str, tuple[bytes, Format, PrivacyClassification]],
        request: ExportRequest,
    ) -> dict[str, Any]:
        """Deliver bundle artifacts to all configured destinations."""
        results = {}
        for dest_kind, target in request.destinations:
            adapter = self._destinations.get(dest_kind)
            if not adapter:
                raise RuntimeError(f"No adapter for destination {dest_kind.value}")

            # Convert bundle artifacts to WriteArtifact
            write_artifacts = []
            for artifact in bundle.artifacts:
                content = artifacts.get(artifact.name, (None, None, None))[0]
                if content is not None:
                    write_artifacts.append(WriteArtifact(
                        name=artifact.name,
                        media_type=artifact.media_type,
                        sha256=artifact.sha256,
                        size_bytes=artifact.size_bytes,
                        content=content,
                    ))

            # Determine destination-specific options
            dest_options = self._build_destination_options(dest_kind, request, target)

            dest_result = adapter.write(
                tuple(write_artifacts),
                destination=dest_kind,
                target=target,
                options=dest_options,
            )
            results[f"{dest_kind.value}:{target}"] = dest_result

        return results

    def _build_destination_options(self, kind: DestinationKind, request: ExportRequest, target: str) -> Any:
        """Build destination-specific options from request."""
        from tournament_scheduler.application.destinations.local_destination import LocalWriteOptions
        from tournament_scheduler.application.destinations.github_pages_destination import GitHubPagesOptions
        from tournament_scheduler.application.destinations.wordpress_destination import WordPressOptions
        from tournament_scheduler.application.destinations.zip_destination import ZipWriteOptions

        if kind == DestinationKind.LOCAL_DIRECTORY:
            return LocalWriteOptions(
                dry_run=request.dry_run,
                atomic=True,
                create_parents=True,
                parity_check=True,
            )
        elif kind == DestinationKind.GITHUB_PAGES:
            return GitHubPagesOptions(
                dry_run=request.dry_run,
                repo_path=target if target != "auto" else None,
                stale_export_refusal=True,
                require_authorization=request.require_authorization,
                authorized_by=request.authorized_by,
                authorization_ref=request.authorization_ref,
            )
        elif kind == DestinationKind.WORDPRESS:
            return WordPressOptions(
                dry_run=request.dry_run,
                site_url=target if target != "auto" else None,
                require_authorization=request.require_authorization,
                authorized_by=request.authorized_by,
                authorization_ref=request.authorization_ref,
            )
        elif kind == DestinationKind.ZIP:
            return ZipWriteOptions(
                dry_run=request.dry_run,
                atomic=True,
                create_parents=True,
                parity_check=True,
                include_readme=True,
                locale=request.privacy_classification.value if hasattr(request.privacy_classification, 'value') else "nb-NO",
            )
        return None


def build_bundle_and_manifest(
    artifacts: dict[str, tuple[bytes, Format, PrivacyClassification]],
    request: ExportRequest,
    parity_status: str = "pass",
) -> tuple[ExportBundle, ExportManifest]:
    """Build ExportBundle and ExportManifest from artifacts and request."""
    bundle = build_export_bundle(
        artifacts,
        canonical_revision=request.canonical_revision,
        canonical_season=request.canonical_season,
        export_fingerprint=request.export_fingerprint,
        source_run_id=request.source_run_id,
        schedule_projection=request.schedule_projection,
        verification_status=request.verification_status,
        parity_status=parity_status,
    )

    manifest = ExportManifest.from_bundle(
        bundle,
        destinations=tuple(f"{k.value}:{v}" for k, v in request.destinations),
        publication_ready=False,
    )

    return bundle, manifest