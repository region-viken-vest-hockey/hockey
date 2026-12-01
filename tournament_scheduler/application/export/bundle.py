"""Export bundle and manifest types."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any

from tournament_scheduler.application.ports.formats import Format
from tournament_scheduler.application.ports.destinations import DestinationKind


class PrivacyClassification(str, Enum):
    """Privacy classification for export artifacts."""
    PUBLIC = "public"
    CLUB_PRIVATE = "club_private"
    INTERNAL = "internal"


class VerificationStatus(str, Enum):
    """Verification status of the export."""
    VERIFIED = "verified"
    PARTIAL = "partial"
    UNVERIFIED = "unverified"


@dataclass(frozen=True)
class ExportArtifact:
    """One artifact within an export bundle."""
    name: str
    format: Format
    media_type: str
    sha256: str
    size_bytes: int
    privacy_classification: PrivacyClassification = PrivacyClassification.PUBLIC

    def __post_init__(self) -> None:
        if not self.name or len(self.sha256) != 64 or self.size_bytes < 0:
            raise ValueError("artifact needs a name, a hex sha256 and a non-negative size")


@dataclass(frozen=True)
class ExportBundle:
    """Artifacts generated from exactly one canonical revision."""
    canonical_revision: str
    canonical_season: str
    format_version: int
    generated_at: str
    export_fingerprint: str
    artifacts: tuple[ExportArtifact, ...]
    verification_status: VerificationStatus = VerificationStatus.VERIFIED
    parity_status: str = "pass"
    source_run_id: str | None = None
    schedule_projection: dict[str, Any] | None = None

    def __post_init__(self) -> None:
        if not self.canonical_revision or not self.artifacts:
            raise ValueError("bundle needs a revision and artifacts")
        names = [a.name for a in self.artifacts]
        if len(set(names)) != len(names):
            raise ValueError("artifact names must be unique")

    def fingerprint(self) -> str:
        """Order-independent identity of the bundle content."""
        parts = [
            self.canonical_revision,
            self.canonical_season,
            str(self.format_version),
            self.generated_at,
            self.export_fingerprint,
        ]
        parts += sorted(f"{a.name}:{a.sha256}" for a in self.artifacts)
        return hashlib.sha256("\n".join(parts).encode("utf-8")).hexdigest()

    def get_artifacts_by_format(self, fmt: Format) -> list[ExportArtifact]:
        """Return all artifacts of a specific format."""
        return [a for a in self.artifacts if a.format == fmt]

    def get_public_artifacts(self) -> list[ExportArtifact]:
        """Return only public-classified artifacts."""
        return [a for a in self.artifacts if a.privacy_classification == PrivacyClassification.PUBLIC]


@dataclass(frozen=True)
class ExportManifest:
    """Manifest of an export bundle for tracking and verification."""
    bundle_fingerprint: str
    canonical_revision: str
    canonical_season: str
    generated_at: str
    export_fingerprint: str
    artifacts: tuple[ExportArtifact, ...]
    verification_status: VerificationStatus
    parity_status: str
    source_run_id: str | None
    destinations: tuple[str, ...] = ()
    publication_ready: bool = False

    @classmethod
    def from_bundle(cls, bundle: ExportBundle, destinations: tuple[str, ...] = (), publication_ready: bool = False) -> "ExportManifest":
        return cls(
            bundle_fingerprint=bundle.fingerprint(),
            canonical_revision=bundle.canonical_revision,
            canonical_season=bundle.canonical_season,
            generated_at=bundle.generated_at,
            export_fingerprint=bundle.export_fingerprint,
            artifacts=bundle.artifacts,
            verification_status=bundle.verification_status,
            parity_status=bundle.parity_status,
            source_run_id=bundle.source_run_id,
            destinations=destinations,
            publication_ready=publication_ready,
        )


@dataclass
class ExportRequest:
    """Request to export a bundle from a canonical projection."""
    request_id: str
    canonical_revision: str
    canonical_season: str
    export_fingerprint: str
    formats: tuple[Format, ...]
    privacy_classification: PrivacyClassification = PrivacyClassification.PUBLIC
    verification_status: VerificationStatus = VerificationStatus.VERIFIED
    schedule_projection: dict[str, Any] | None = None
    source_run_id: str | None = None
    # Destination configuration
    destinations: tuple[tuple[DestinationKind, str], ...] = ()  # (kind, target)
    dry_run: bool = False
    require_authorization: bool = True
    authorized_by: str | None = None
    authorization_ref: str | None = None


@dataclass
class ExportResult:
    """Result of an export operation."""
    request_id: str
    bundle: ExportBundle | None = None
    manifest: ExportManifest | None = None
    destination_results: dict[str, Any] = field(default_factory=dict)
    errors: list[str] = field(default_factory=list)
    success: bool = False

    def add_destination_result(self, destination_key: str, result: Any) -> None:
        self.destination_results[destination_key] = result

    def add_error(self, error: str) -> None:
        self.errors.append(error)
        self.success = False


def build_export_bundle(
    artifacts: dict[str, tuple[bytes, Format, PrivacyClassification]],
    *,
    canonical_revision: str,
    canonical_season: str,
    export_fingerprint: str,
    source_run_id: str | None = None,
    schedule_projection: dict[str, Any] | None = None,
    verification_status: VerificationStatus = VerificationStatus.VERIFIED,
    parity_status: str = "pass",
    format_version: int = 1,
) -> ExportBundle:
    """Build an ExportBundle from raw artifact data."""
    export_artifacts = []
    for name, (content, fmt, privacy) in artifacts.items():
        sha256 = hashlib.sha256(content).hexdigest()
        ext = fmt.value
        mime_map = {
            "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            "csv": "text/csv",
            "ics": "text/calendar",
            "spond": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            "html": "text/html",
        }
        media_type = mime_map.get(ext, "application/octet-stream")
        export_artifacts.append(ExportArtifact(
            name=name,
            format=fmt,
            media_type=media_type,
            sha256=sha256,
            size_bytes=len(content),
            privacy_classification=privacy,
        ))

    return ExportBundle(
        canonical_revision=canonical_revision,
        canonical_season=canonical_season,
        format_version=format_version,
        generated_at=datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        export_fingerprint=export_fingerprint,
        artifacts=tuple(export_artifacts),
        verification_status=verification_status,
        parity_status=parity_status,
        source_run_id=source_run_id,
        schedule_projection=schedule_projection,
    )