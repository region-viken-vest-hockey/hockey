"""Backend-neutral canonical aggregate persistence contracts.

The service owns semantic revisions and verification; stores own atomic persistence.
Legacy stores retain native errors. Explicit backend adapters translate failures to
PortError and must preserve committed/uncertain durability failures distinctly.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping, Protocol, runtime_checkable

from .store_config import LocalStoreConfig as LocalStoreConfig


@runtime_checkable
class CanonicalStorePort(Protocol):
    """The structural persistence boundary shared with the existing legacy store.

    Snapshots contain schedule, decisions and export context together. A revision
    conflict must reject before installation, and require_absent must not overwrite
    any existing state. Extra evidence is installed atomically with its references.
    Backend-specific projections, backup and migration are separate capabilities,
    not requirements imposed on the established persistence interface.
    """

    def has_state(self, season: str) -> bool: ...

    def load(self, season: str) -> Any: ...

    def write(
        self,
        snapshot: Any,
        *,
        require_absent: bool = False,
        expected_revision: str | None = None,
        extra_evidence: Mapping[str, bytes] | None = None,
    ) -> None: ...


@runtime_checkable
class WriterAvailabilityPort(Protocol):
    """Instantaneous store-owned observation, never a retained writer lease.

    False includes unsupported/unverifiable locking. Callers must still perform
    independent mutation-time revision, evidence and policy checks.
    """

    def writer_available(self, season: str) -> bool: ...


@dataclass(frozen=True)
class ReadinessReport:
    """Observed store readiness; unknown checks are false, never assumed ready."""

    store_type: str
    schema_version: int
    store_revision: str
    store_fingerprint: str
    schema_ok: bool
    version_ok: bool
    lock_ok: bool
    sources_fresh: bool
    evidence_fresh: bool
    approvals_ok: bool
    publish_state_ok: bool
    operator_permissions_ok: bool
    overall: str
    details: dict[str, Any]
