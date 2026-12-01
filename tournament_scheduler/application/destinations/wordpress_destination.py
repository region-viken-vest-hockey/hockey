"""WordPress destination adapter (embed-only, no mutable writes)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from tournament_scheduler.application.ports.destinations import (
    DestinationAdapter,
    DestinationKind,
    WriteArtifact,
    WriteResult,
    WORDPRESS_FEATURES,
    wordpress_capabilities,
)
from tournament_scheduler.application.ports.common import PortCapabilities, PortError, PortErrorCode


@dataclass(frozen=True)
class WordPressOptions:
    """Options for WordPress destination (embed/link only)."""
    dry_run: bool = False
    site_url: str | None = None
    api_endpoint: str | None = None
    require_authorization: bool = True
    authorized_by: str | None = None
    authorization_ref: str | None = None


class WordPressDestination:
    """Destination adapter for WordPress (embed/link only, no mutable writes).

    Per the issue requirements, WordPress remains an external link/embed target,
    not another mutable schedule database. This adapter only generates embed
    codes and links; it never performs actual writes to WordPress.
    """

    def __init__(self, site_url: str | None = None) -> None:
        self._site_url = site_url
        self._adapter_id = "wordpress-destination"

    def capabilities(self) -> PortCapabilities:
        return wordpress_capabilities(self._adapter_id)

    def _verify_authorization(self, options: WordPressOptions) -> None:
        """Verify that the operation is authorized."""
        if options.require_authorization:
            if not options.authorized_by or not options.authorization_ref:
                raise PortError(
                    PortErrorCode.AUTHORIZATION_REQUIRED,
                    "WordPress embed/link generation requires explicit operator authorization"
                )

    def write(
        self,
        artifacts: tuple[WriteArtifact, ...],
        *,
        destination: DestinationKind,
        target: str,
        options: WordPressOptions | None = None,
    ) -> WriteResult:
        """Generate embed codes and links for WordPress (no actual write)."""
        if destination != DestinationKind.WORDPRESS:
            raise ValueError(f"WordPressDestination only supports {DestinationKind.WORDPRESS}")

        opts = options or WordPressOptions()
        self._verify_authorization(opts)

        if opts.dry_run:
            return WriteResult(
                destination=destination,
                target=target or self._site_url or "wordpress",
                artifacts_written=tuple(a.name for a in artifacts),
                failed_artifacts=(),
            )

        # Generate embed codes for HTML artifacts
        embed_codes = []
        links = []

        for artifact in artifacts:
            if artifact.media_type == "text/html":
                # Generate iframe embed code
                embed_code = self._generate_iframe_embed(artifact, target)
                embed_codes.append(embed_code)

                # Generate direct link
                link = self._generate_direct_link(artifact, target)
                links.append(link)

        # Return the generated embed codes as "written" artifacts
        # In reality, these would be given to the operator to paste into WordPress
        written = [f"embed_{a.name}" for a in artifacts if a.media_type == "text/html"]
        written += [f"link_{a.name}" for a in artifacts if a.media_type == "text/html"]

        return WriteResult(
            destination=destination,
            target=target or self._site_url or "wordpress",
            artifacts_written=tuple(written),
            failed_artifacts=(),
        )

    def _generate_iframe_embed(self, artifact: WriteArtifact, target: str) -> str:
        """Generate an iframe embed code for an HTML artifact."""
        # In a real implementation, this would upload the HTML to a hosting location
        # and return an iframe pointing to it. For now, return a placeholder.
        base_url = target or self._site_url or "https://example.com"
        return f'<iframe src="{base_url}/exports/{artifact.name}" width="100%" height="600" frameborder="0"></iframe>'

    def _generate_direct_link(self, artifact: WriteArtifact, target: str) -> str:
        """Generate a direct link to an artifact."""
        base_url = target or self._site_url or "https://example.com"
        return f'<a href="{base_url}/exports/{artifact.name}" target="_blank">{artifact.name}</a>'

    def generate_embed_bundle(self, artifacts: tuple[WriteArtifact, ...]) -> dict[str, str]:
        """Generate a bundle of embed codes and links for all HTML artifacts."""
        result = {}
        for artifact in artifacts:
            if artifact.media_type == "text/html":
                result[f"{artifact.name}_iframe"] = self._generate_iframe_embed(artifact, "")
                result[f"{artifact.name}_link"] = self._generate_direct_link(artifact, "")
        return result