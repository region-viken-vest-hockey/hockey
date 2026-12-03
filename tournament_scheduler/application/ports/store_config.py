"""Configuration for the local canonical season store.

This is separate from the port definitions to avoid circular imports.
"""

from __future__ import annotations

import os
from dataclasses import dataclass


@dataclass(frozen=True)
class LocalStoreConfig:
    """Configuration for the local canonical season store."""

    data_root: str | os.PathLike[str]
    enable_revision_history: bool = True
    enable_evidence_archive: bool = True
    enable_recoverable_backups: bool = True
    enable_single_writer_lock: bool = True
    max_concurrent_readers: int = 10
    default_privacy_classification: str = "public"
    layout: str = "partitioned"
    schema_version: int = 1
    lock_timeout: float = 30.0
    max_history_entries: int = 0

    def __post_init__(self) -> None:
        if self.layout not in {"monolithic", "partitioned"}:
            raise ValueError("Unsupported canonical layout")
        if self.schema_version != 1:
            raise ValueError("Unsupported local store schema version")
        if self.lock_timeout < 0 or self.max_history_entries < 0:
            raise ValueError("Lock timeout and history limit must be nonnegative")