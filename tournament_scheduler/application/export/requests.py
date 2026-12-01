"""Export request construction."""

from __future__ import annotations

import uuid

from tournament_scheduler.application.export.bundle import ExportRequest, PrivacyClassification, VerificationStatus
from tournament_scheduler.application.ports.destinations import DestinationKind
from tournament_scheduler.application.ports.formats import Format


def make_request(
    canonical_revision: str,
    canonical_season: str,
    export_fingerprint: str,
    formats: tuple[Format, ...],
    privacy: PrivacyClassification,
    verification_status: str,
    authorized_by: str | None,
    authorization_ref: str | None,
    destinations: tuple[tuple[DestinationKind, str], ...] = (),
) -> ExportRequest:
    """Create an ExportRequest with common parameters."""
    return ExportRequest(
        request_id=str(uuid.uuid4()),
        canonical_revision=canonical_revision,
        canonical_season=canonical_season,
        export_fingerprint=export_fingerprint,
        formats=formats,
        privacy_classification=privacy,
        verification_status=VerificationStatus.VERIFIED if verification_status == "verified" else VerificationStatus.UNVERIFIED,
        authorized_by=authorized_by,
        authorization_ref=authorization_ref,
        destinations=destinations,
    )
